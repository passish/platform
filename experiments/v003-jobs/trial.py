"""Bounded #49 cluster trial: V003 native Jobs, Kueue admission and V007 provisioning.

Run from the repository root, only with explicit authorization:

    PASSISH_TEST_ADMIN_URL=postgresql://...@127.0.0.1:PORT/postgres \\
        uv run --frozen python experiments/v003-jobs/trial.py --evidence OUT.json

It creates one owned network and kind cluster (see ``ownership.py``), exercises the
product ``KubernetesJobEngine``, ``KubectlApi`` and ``KubectlInventory`` against it,
drives ``EnvironmentService`` with the real admission service on a fresh database of an
explicitly configured loopback PostgreSQL server, and always tears down. A guard thread
samples host free space and stops staging when free space falls near the floor, when
growth exceeds the bound or when the time limit passes. The workload image is chosen
from images already inside the node, by digest, so native runs pull nothing. Only the
Kueue step fetches anything: the official pinned release manifest, verified against
the published asset digest, and the controller image it names.
"""

import argparse
import hashlib
import json
import sys
import time
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from bounds import GIB, Bounds, Guard, Stop, run  # noqa: E402
from ownership import OwnedCluster  # noqa: E402
from passish_api.adapters.environment_postgres import PostgresEnvironmentStore  # noqa: E402
from passish_api.adapters.kubernetes_jobs import (  # noqa: E402
    LABEL_LEASE,
    LABEL_RUN,
    MANAGED_BY,
    EngineUnavailable,
    JobProfile,
    KubectlApi,
    KubectlInventory,
    KubernetesJobEngine,
)
from passish_api.application.environment import (  # noqa: E402
    EnvironmentService,
    EnvironmentSettings,
    Probe,
    ProvisioningFailed,
    ResourceIdentity,
    WriteTicket,
)
from passish_api.application.runtime import EngineStatus  # noqa: E402
from passish_api.domain.environment import EnvironmentLease, LeaseState, ReleaseCause  # noqa: E402
from passish_api.domain.mission import MissionScope  # noqa: E402

BOUNDS = Bounds()
KUEUE_READY_S = 300
KUEUE = "v0.21.1"
KUEUE_URL = f"https://github.com/kubernetes-sigs/kueue/releases/download/{KUEUE}/manifests.yaml"
KUEUE_SHA256 = "e09217311e42e5c1f4383ceb9216992fc670d7f15e14f0ac80755c35c5d6e51e"
WORKLOAD = "docker.io/library/alpine:3.25.0"
DONE = "printf '{\"done\":1}' > /dev/termination-log"


class Trial:
    def __init__(self, cluster: OwnedCluster, guard: Guard) -> None:
        self.cluster = cluster
        self.guard = guard
        self.results: list[dict[str, Any]] = []
        self.image = ""
        self.focus = "all"

    # -- tools ------------------------------------------------------------------------------

    def kubectl(self, *args: str, stdin: str | None = None, timeout: int = 60) -> str:
        base = [
            "kubectl",
            "--kubeconfig",
            str(self.cluster.kubeconfig),
            "--context",
            self.cluster.context,
        ]
        return run(
            [*base, *args],
            self.cluster.env,
            timeout,
            stdin,
            interrupt=self.guard.tripped,
            action=f"kubectl {args[0]}",
        )

    def apply(self, manifest: dict[str, Any]) -> None:
        self.kubectl("apply", "-f", "-", stdin=json.dumps(manifest))

    def api(self, namespace: str) -> KubectlApi:
        return KubectlApi("kubectl", self.cluster.kubeconfig, self.cluster.context, namespace)

    def namespace(self, name: str, quota: dict[str, str] | None = None) -> None:
        labels = {"app.kubernetes.io/managed-by": MANAGED_BY, LABEL_RUN: self.run_label}
        self.apply(
            {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": name, "labels": labels}}
        )
        if quota:
            self.apply(
                {
                    "apiVersion": "v1",
                    "kind": "ResourceQuota",
                    "metadata": {"name": "trial", "namespace": name, "labels": labels},
                    "spec": {"hard": quota},
                }
            )

    @property
    def run_label(self) -> str:
        return f"run-{self.cluster.run_id}"

    def profile(
        self,
        namespace: str,
        script: str,
        run_id: str | None = None,
        cpu: str = "100m",
        ttl_after_finished_s: int = 600,
        queue_name: str | None = None,
    ) -> JobProfile:
        return JobProfile(
            namespace,
            run_id or self.run_label,
            self.image,
            ("/bin/sh", "-c", script),
            cpu=cpu,
            ttl_after_finished_s=ttl_after_finished_s,
            queue_name=queue_name,
            pull_policy="Never",
        )

    def engine(self, profile: JobProfile) -> KubernetesJobEngine:
        return KubernetesJobEngine(self.api(profile.namespace), profile, lambda: datetime.now(UTC))

    @staticmethod
    def attempt(seconds: int = 300) -> dict[str, Any]:
        deadline = datetime.now(UTC) + timedelta(seconds=seconds)
        return {"schema_version": 1, "deadline": deadline.isoformat().replace("+00:00", "Z")}

    def wait(self, check: Callable[[], bool], timeout: float = 120, every: float = 2) -> bool:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            self.guard.check()
            if check():
                return True
            self.guard.pause(every)
        return False

    def kueue_available(self) -> bool:
        text = self.kubectl(
            "get", "deployment", "kueue-controller-manager", "-n", "kueue-system", "-o", "json"
        )
        conditions = json.loads(text).get("status", {}).get("conditions") or []
        return any(c["type"] == "Available" and c["status"] == "True" for c in conditions)

    def status(self, engine: KubernetesJobEngine, name: str) -> EngineStatus | None:
        state = engine.state(name)
        return None if state is None else state.status

    def record(self, name: str, passed: bool, **observed: object) -> None:
        self.results.append({"scenario": name, "passed": passed, **observed})
        print(f"{'PASS' if passed else 'FAIL'} {name}", flush=True)

    def scenario(self, name: str, body: Callable[[], None]) -> None:
        self.guard.check()
        try:
            body()
        except Stop:
            raise
        except Exception as error:  # noqa: BLE001 - recorded as a failed scenario.
            self.record(name, False, error=f"{type(error).__name__}: {error}"[:200])

    def pods(self, namespace: str, selector: str) -> list[dict[str, Any]]:
        text = self.kubectl("get", "pods", "-n", namespace, "-l", selector, "-o", "json")
        return json.loads(text)["items"]

    # -- setup ------------------------------------------------------------------------------

    def choose_image(self) -> dict[str, str]:
        """Load a small local shell image into the node and reference it by digest.

        ``kind load`` copies it from the local image store; nothing is pulled. Pods use
        ``imagePullPolicy: Never``, so a digest the node cannot resolve fails visibly.
        """

        expected = run(
            [self.cluster.podman, "image", "inspect", "--format", "{{.Digest}}", WORKLOAD],
            self.cluster.env,
        ).strip()
        archive = self.cluster.directory / "workload.tar"
        run(
            [
                self.cluster.podman,
                "save",
                "--format",
                "docker-archive",
                "-o",
                str(archive),
                WORKLOAD,
            ],
            self.cluster.env,
            timeout=120,
            interrupt=self.guard.tripped,
        )
        run(
            ["kind", "load", "image-archive", str(archive), "--name", self.cluster.name],
            self.cluster.env,
            timeout=300,
            interrupt=self.guard.tripped,
        )
        archive.unlink()
        # An imported archive has no registry digest the CRI can resolve, so pods use
        # the content-addressed image ID (config digest) of the loaded image.
        images = json.loads(self.cluster.node_exec("crictl", "images", "-o", "json"))["images"]
        ids = [i["id"] for i in images if WORKLOAD in (i.get("repoTags") or [])]
        if len(ids) != 1:
            raise RuntimeError("loaded workload image not found in the node")
        self.image = ids[0]
        digests = [ids[0]]
        return {
            "workload": WORKLOAD,
            "local_store_digest": expected,
            "node_image_id": digests[0],
            "referenced_as": self.image,
        }

    # -- V003 native Jobs -------------------------------------------------------------------

    def v003(self) -> None:
        self.namespace("v003-a")
        self.namespace("v003-b")
        self.namespace("v003-q", {"requests.cpu": "150m", "limits.cpu": "150m"})
        self.scenario("v003.healthy_job_reports_result", self._healthy)
        if not self.results[-1]["passed"]:
            raise RuntimeError("healthy Job failed; workload unusable, stopping early")
        self.scenario("v003.duplicate_start_one_job_one_pod", self._duplicate)
        self.scenario("v003.quota_exhaustion_then_pending_cancellation", self._quota_cancel)
        self.scenario("v003.pod_loss_fails_without_retry", self._pod_loss)
        self.scenario("v003.deadline_exceeded_is_failed", self._deadline)
        self.scenario("v003.ttl_removes_finished_job", self._ttl)
        self.scenario("v003.isolation_by_namespace_and_run", self._isolation)
        self.scenario("v003.fresh_adapter_observes_same_state", self._restart)

    def _healthy(self) -> None:
        engine = self.engine(self.profile("v003-a", DONE))
        name = "passish-healthy-" + self.cluster.run_id
        began = time.monotonic()
        engine.start(name, self.attempt())
        done = self.wait(lambda: self.status(engine, name) is EngineStatus.COMPLETED, 60)
        state = engine.state(name)
        reasons = [
            next(iter(status.get("state", {}).values()), {}).get("reason")
            for pod in self.pods("v003-a", f"job-name={name}")
            for status in pod["status"].get("containerStatuses") or []
        ]
        self.record(
            "v003.healthy_job_reports_result",
            done and state is not None and state.output == {"done": 1},
            container_reasons=reasons,
            output=None if state is None else state.output,
            seconds_to_complete=round(time.monotonic() - began, 1),
            image=self.image,
        )

    def _duplicate(self) -> None:
        engine = self.engine(self.profile("v003-a", DONE))
        name = "passish-dup-" + self.cluster.run_id
        for _ in range(3):
            engine.start(name, self.attempt())
        self.wait(lambda: self.status(engine, name) is EngineStatus.COMPLETED)
        jobs = json.loads(
            self.kubectl(
                "get", "jobs", "-n", "v003-a", "-l", f"passish.io/instance={name}", "-o", "json"
            )
        )["items"]
        pods = self.pods("v003-a", f"job-name={name}")
        self.record(
            "v003.duplicate_start_one_job_one_pod",
            len(jobs) == 1 and len(pods) == 1,
            starts=3,
            jobs=len(jobs),
            pods=len(pods),
        )

    def _quota_cancel(self) -> None:
        sleeper = self.engine(self.profile("v003-q", "sleep 300", cpu="100m"))
        first, second = (f"passish-q{i}-{self.cluster.run_id}" for i in (1, 2))
        sleeper.start(first, self.attempt())
        running = self.wait(lambda: self.status(sleeper, first) is EngineStatus.RUNNING)
        sleeper.start(second, self.attempt())
        self.guard.pause(15)
        pending = self.status(sleeper, second)
        second_pods = self.pods("v003-q", f"job-name={second}")
        events = self.kubectl(
            "get",
            "events",
            "-n",
            "v003-q",
            "--field-selector",
            f"involvedObject.name={second}",
            "-o",
            "json",
        )
        quota_events = sum(
            1 for e in json.loads(events)["items"] if "exceeded quota" in (e.get("message") or "")
        )
        sleeper.request_stop(second)  # Never started: deleted by UID.
        sleeper.request_stop(first)  # Running: advisory only.
        gone = self.wait(lambda: self.status(sleeper, second) is None, 30)
        still = self.status(sleeper, first)
        self.record(
            "v003.quota_exhaustion_then_pending_cancellation",
            running
            and pending is EngineStatus.PENDING
            and not second_pods
            and gone
            and still is EngineStatus.RUNNING,
            pending_status=str(pending),
            pods_of_cancelled=len(second_pods),
            quota_events=quota_events,
            running_job_after_advisory_stop=str(still),
        )

    def _pod_loss(self) -> None:
        engine = self.engine(self.profile("v003-a", "sleep 300"))
        name = "passish-loss-" + self.cluster.run_id
        engine.start(name, self.attempt())
        self.wait(lambda: self.status(engine, name) is EngineStatus.RUNNING)
        (pod,) = self.pods("v003-a", f"job-name={name}")
        body = json.dumps(
            {
                "kind": "DeleteOptions",
                "apiVersion": "v1",
                "preconditions": {"uid": pod["metadata"]["uid"]},
            }
        )
        self.kubectl(
            "delete",
            "--raw",
            f"/api/v1/namespaces/v003-a/pods/{pod['metadata']['name']}",
            "-f",
            "-",
            stdin=body,
        )
        failed = self.wait(lambda: self.status(engine, name) is EngineStatus.FAILED, 90)
        self.guard.pause(5)
        pods = self.pods("v003-a", f"job-name={name}")
        job = json.loads(self.kubectl("get", "job", name, "-n", "v003-a", "-o", "json"))
        reasons = [c.get("reason") for c in job["status"].get("conditions") or []]
        self.record(
            "v003.pod_loss_fails_without_retry",
            failed and not [p for p in pods if p["metadata"]["uid"] != pod["metadata"]["uid"]],
            replacement_pods=len(
                [p for p in pods if p["metadata"]["uid"] != pod["metadata"]["uid"]]
            ),
            conditions=reasons,
        )

    def _deadline(self) -> None:
        engine = self.engine(self.profile("v003-a", "sleep 300"))
        name = "passish-deadline-" + self.cluster.run_id
        engine.start(name, self.attempt(seconds=8))
        failed = self.wait(lambda: self.status(engine, name) is EngineStatus.FAILED, 90)
        job = json.loads(self.kubectl("get", "job", name, "-n", "v003-a", "-o", "json"))
        reasons = [c.get("reason") for c in job["status"].get("conditions") or []]
        self.record(
            "v003.deadline_exceeded_is_failed",
            failed and "DeadlineExceeded" in reasons,
            conditions=reasons,
        )

    def _ttl(self) -> None:
        engine = self.engine(self.profile("v003-a", DONE, ttl_after_finished_s=5))
        name = "passish-ttl-" + self.cluster.run_id
        engine.start(name, self.attempt())
        completed = self.wait(lambda: self.status(engine, name) is EngineStatus.COMPLETED, 60, 0.5)
        removed = self.wait(lambda: self.status(engine, name) is None, 60)
        self.record(
            "v003.ttl_removes_finished_job",
            completed and removed,
            finding="the relay must observe a result before ttlSecondsAfterFinished; "
            "afterwards the engine reports no instance and reconciliation decides",
        )

    def _isolation(self) -> None:
        name = "passish-iso-" + self.cluster.run_id
        mine = self.engine(self.profile("v003-a", DONE))
        theirs_ns = self.engine(self.profile("v003-b", DONE, run_id="run-other"))
        foreign = self.engine(self.profile("v003-a", DONE, run_id="run-other"))
        mine.start(name, self.attempt())
        theirs_ns.start(name, self.attempt())  # Same name, other namespace: separate Job.
        refused = False
        try:
            foreign.start(name, self.attempt())  # Same name and namespace, other run.
        except EngineUnavailable:
            refused = True
        adopted = True
        try:
            foreign.state(name)
        except EngineUnavailable:
            adopted = False
        both = self.wait(
            lambda: (
                self.status(mine, name) is EngineStatus.COMPLETED
                and self.status(theirs_ns, name) is EngineStatus.COMPLETED
            )
        )
        self.record(
            "v003.isolation_by_namespace_and_run",
            both and refused and not adopted,
            network_policy="not exercised: default kind networking does not enforce NetworkPolicy",
        )

    def _restart(self) -> None:
        name = "passish-healthy-" + self.cluster.run_id
        before = self.status(self.engine(self.profile("v003-a", DONE)), name)
        fresh = KubernetesJobEngine(
            self.api("v003-a"), self.profile("v003-a", DONE), lambda: datetime.now(UTC)
        )
        self.record(
            "v003.fresh_adapter_observes_same_state",
            before is not None
            and fresh.state(name) is not None
            and self.status(fresh, name) == before,
            scope="adapter objects recreated; API server and node restart not exercised",
        )

    # -- Kueue admission comparison ---------------------------------------------------------

    def kueue(self, staging: Path) -> dict[str, Any]:
        manifest = staging / "kueue.yaml"
        with urllib.request.urlopen(KUEUE_URL, timeout=60) as response:  # noqa: S310 - pinned URL
            manifest.write_bytes(response.read())
        digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
        if digest != KUEUE_SHA256:
            raise RuntimeError("Kueue manifest digest does not match the published asset")
        self.kubectl("apply", "--server-side", "-f", str(manifest), timeout=180)
        if not self.wait(self.kueue_available, KUEUE_READY_S, 5):
            raise RuntimeError(f"controller not Available within {KUEUE_READY_S} s, undiagnosed")
        self.guard.pause(10)  # The webhook certificate becomes ready after the deployment.
        pods = self.pods("kueue-system", "control-plane=controller-manager")
        image_ids = sorted(
            {s.get("imageID") for p in pods for s in p["status"].get("containerStatuses") or []}
        )
        self.namespace("v003-k")
        self.apply(
            {
                "apiVersion": "kueue.x-k8s.io/v1beta2",
                "kind": "ResourceFlavor",
                "metadata": {"name": "trial"},
            }
        )
        self.apply(
            {
                "apiVersion": "kueue.x-k8s.io/v1beta2",
                "kind": "ClusterQueue",
                "metadata": {"name": "trial"},
                "spec": {
                    "namespaceSelector": {},
                    "resourceGroups": [
                        {
                            "coveredResources": ["cpu", "memory"],
                            "flavors": [
                                {
                                    "name": "trial",
                                    "resources": [
                                        {"name": "cpu", "nominalQuota": "200m"},
                                        {"name": "memory", "nominalQuota": "256Mi"},
                                    ],
                                }
                            ],
                        }
                    ],
                },
            }
        )
        self.apply(
            {
                "apiVersion": "kueue.x-k8s.io/v1beta2",
                "kind": "LocalQueue",
                "metadata": {"name": "trial", "namespace": "v003-k"},
                "spec": {"clusterQueue": "trial"},
            }
        )
        engine = self.engine(self.profile("v003-k", "sleep 300", queue_name="trial"))
        names = [f"passish-k{i}-{self.cluster.run_id}" for i in range(3)]
        began = time.monotonic()
        for name in names:
            engine.start(name, self.attempt())
        admitted = self.wait(
            lambda: [self.status(engine, n) for n in names].count(EngineStatus.RUNNING) == 2, 120
        )
        seconds = round(time.monotonic() - began, 1)
        states = [str(self.status(engine, n)) for n in names]
        waiting = next(n for n in names if self.status(engine, n) is EngineStatus.SUSPENDED)
        waiting_pods = self.pods("v003-k", f"job-name={waiting}")
        admission = {}
        for item in json.loads(self.kubectl("get", "workloads", "-n", "v003-k", "-o", "json"))[
            "items"
        ]:
            owner = (item["metadata"].get("ownerReferences") or [{}])[0].get("name", "")
            conditions = {
                c["type"]: c["status"] for c in item.get("status", {}).get("conditions") or []
            }
            admission[owner.rsplit("-", 1)[0][-3:] if owner else "?"] = {
                "job": "waiting" if owner == waiting else "admitted-candidate",
                "QuotaReserved": conditions.get("QuotaReserved"),
                "Admitted": conditions.get("Admitted"),
            }
        engine.request_stop(waiting)  # Suspended, never started: deleted by UID.
        cancelled = self.wait(lambda: self.status(engine, waiting) is None, 30)
        workloads = json.loads(self.kubectl("get", "workloads", "-n", "v003-k", "-o", "json"))[
            "items"
        ]
        self.record(
            "kueue.admission_holds_excess_jobs_suspended",
            admitted and not waiting_pods and cancelled,
            states_after_submit=states,
            seconds_to_admit_two=seconds,
            pods_of_waiting_job=len(waiting_pods),
            workloads_after_cancel=len(workloads),
            workloads_before_cancel=admission,
        )
        return {"version": KUEUE, "manifest_sha256": digest, "controller_image_ids": image_ids}

    # -- V007 provisioning ------------------------------------------------------------------

    def v007(self, admin_url: str) -> None:
        from tests.postgres_support import provision_database
        from tests.test_admission_postgres import World, m, res

        with provision_database(admin_url) as database:
            world = World(database)
            targets = Targets(self)

            def clock() -> datetime:
                world.clock.now = datetime.now(UTC)
                return world.clock.now

            settings = EnvironmentSettings(
                readiness_timeout=timedelta(seconds=90), orphan_retry=timedelta(seconds=5)
            )
            service = EnvironmentService(
                PostgresEnvironmentStore(database.runtime_url),
                targets,
                KubectlInventory(self.api("default"), self.run_label),
                world.make_service(),
                settings,
                clock,
            )
            clock()
            products = {"shop": world.shop, "booking": world.booking}
            missions = {
                key: UUID(
                    m(
                        world.admit(product, f"v007-{key}", world.work(product), fresh=True)
                    ).ref.mission_id
                )
                for key, product in products.items()
            }

            def acquire(key: str, op: str) -> EnvironmentLease:
                product = products[key]
                targets.kind[str(world.env[product])] = key
                return service.acquire(
                    world.org,
                    product,
                    missions[key],
                    world.env[product],
                    op,
                    "trial",
                    timedelta(minutes=10),
                    res(worker_slots=1),
                )

            def until_ready(key: str, lease: EnvironmentLease) -> EnvironmentLease:
                product = products[key]
                current = service.provision(world.org, product, lease.lease_id)
                while current.state is LeaseState.PROVISIONING:
                    self.guard.pause(3)
                    current = service.check_readiness(world.org, product, lease.lease_id)
                return current

            def finish(
                key: str, lease: EnvironmentLease, cause: ReleaseCause = ReleaseCause.RELEASED
            ) -> EnvironmentLease:
                product = products[key]
                current = service.release(
                    world.org, product, lease.lease_id, lease.generation, "trial", cause
                )
                deadline = time.monotonic() + 120
                while current.state is LeaseState.ORPHANED and time.monotonic() < deadline:
                    self.guard.pause(5)
                    swept = [x for x in service.sweep() if x.lease_id == lease.lease_id]
                    current = swept[0] if swept else current
                return current

            def two_targets() -> None:
                observed = {}
                for key in ("shop", "booking"):
                    digests = []
                    for op in ("first", "second"):
                        began = time.monotonic()
                        ready = until_ready(key, acquire(key, f"{key}-{op}"))
                        seconds = round(time.monotonic() - began, 1)
                        assert ready.state is LeaseState.READY and ready.fingerprint is not None
                        digests.append(ready.fingerprint.digest)
                        fingerprint = ready.fingerprint.as_dict()
                        released = finish(key, ready)
                        observed[f"{key}-{op}"] = {
                            "seconds_to_ready": seconds,
                            "fingerprint": fingerprint,
                            "final_state": released.state.value,
                        }
                    observed[f"{key}-repeatable"] = digests[0] == digests[1]
                passed = all(observed[f"{k}-repeatable"] for k in products) and all(
                    v["final_state"] == "released" for v in observed.values() if isinstance(v, dict)
                )
                self.record("v007.two_targets_reproducible_and_released", passed, **observed)

            def reset() -> None:
                ready = until_ready("shop", acquire("shop", "reset"))
                targets.dirty(ready)
                dirty = targets.rows(ready)
                again = service.reset(
                    world.org, world.shop, ready.lease_id, ready.generation, "trial"
                )
                while again.state is LeaseState.PROVISIONING:
                    self.guard.pause(3)
                    again = service.check_readiness(world.org, world.shop, ready.lease_id)
                restored = targets.rows(again)
                same = again.fingerprint == ready.fingerprint
                targets.drop_seed(again)
                failed = service.reset(
                    world.org, world.shop, ready.lease_id, ready.generation, "trial"
                )
                final = (
                    failed if failed.state is not LeaseState.ORPHANED else finish("shop", failed)
                )
                self.record(
                    "v007.reset_restores_seed_and_failed_reset_cleans_up",
                    dirty != restored
                    and same
                    and failed.cause is ReleaseCause.RESET_FAILED
                    and final.state in (LeaseState.RELEASED, LeaseState.ORPHANED),
                    rows_dirty=dirty,
                    rows_after_reset=restored,
                    failed_reset_state=final.state.value,
                )

            def readiness_timeout() -> None:
                targets.broken = True
                lease = acquire("booking", "never-ready")
                current = until_ready("booking", lease)
                targets.broken = False
                if current.state is LeaseState.ORPHANED:
                    current = finish("booking", current)
                self.record(
                    "v007.readiness_timeout_cleans_up",
                    current.cause is ReleaseCause.READINESS_FAILED
                    and current.state is LeaseState.RELEASED,
                    final_state=current.state.value,
                )

            def provisioning_failure() -> None:
                targets.fail_migration = True
                lease = acquire("booking", "bad-migration")
                current = service.provision(world.org, world.booking, lease.lease_id)
                targets.fail_migration = False
                if current.state is LeaseState.ORPHANED:
                    current = finish("booking", current)
                self.record(
                    "v007.migration_failure_cleans_up",
                    current.cause is ReleaseCause.PROVISIONING_FAILED
                    and current.state is LeaseState.RELEASED,
                    final_state=current.state.value,
                )

            def cancellation() -> None:
                lease = acquire("shop", "cancel")
                targets.provision(service.identity(targets.scope(world.org, world.shop), lease))
                current = finish("shop", lease, ReleaseCause.CANCELLED)
                self.record(
                    "v007.cancellation_during_provisioning_cleans_up",
                    current.state is LeaseState.RELEASED
                    and current.cause is ReleaseCause.CANCELLED,
                    final_state=current.state.value,
                )

            def orphan() -> None:
                ready = until_ready("booking", acquire("booking", "orphan"))
                targets.hold(ready)
                released = service.release(
                    world.org, world.booking, ready.lease_id, ready.generation, "trial"
                )
                reports = service.orphans(world.org, world.booking)
                targets.unhold(ready)
                final = (
                    finish("booking", released)
                    if released.state is LeaseState.ORPHANED
                    else released
                )
                report = reports[0] if reports else None
                self.record(
                    "v007.stuck_resource_is_an_actionable_orphan_until_removed",
                    released.state is LeaseState.ORPHANED
                    and report is not None
                    and final.state is LeaseState.RELEASED,
                    remaining=list(report.remaining) if report else [],
                    owner=report.owner if report else None,
                    final_state=final.state.value,
                )

            for name, body in (
                ("v007.two_targets_reproducible_and_released", two_targets),
                ("v007.reset_restores_seed_and_failed_reset_cleans_up", reset),
                ("v007.readiness_timeout_cleans_up", readiness_timeout),
                ("v007.migration_failure_cleans_up", provisioning_failure),
                ("v007.cancellation_during_provisioning_cleans_up", cancellation),
                ("v007.stuck_resource_is_an_actionable_orphan_until_removed", orphan),
            ):
                if self.focus == "all" or name.endswith("until_removed"):
                    self.scenario(name, body)
            holds = world.count(
                "reservations",
                "document->>'purpose' = 'cleanup' AND document->>'status' = 'active'",
            )
            self.record("v007.cleanup_holds_all_returned", holds == 0, active_cleanup_holds=holds)


SOURCE = """#!/bin/sh
# Synthetic target: copy the seed, apply its migration, then serve a readiness file.
set -eu
mkdir -p /work/data
cp /seed/rows /seed/revision /work/data/
grep -q '^migration-ok$' /seed/migration
echo ready > /work/ready
exec sleep 3600
"""


class Targets:
    """Harness provisioner: one namespace per lease holding a synthetic target.

    The ``source`` ConfigMap is an isolated, immutable source input that the target
    runs. It demonstrates isolated inputs and their fingerprint, not a source build:
    nothing is compiled or packaged.
    """

    def __init__(self, trial: Trial) -> None:
        self.trial = trial
        self.kind: dict[str, str] = {}
        self.broken = False
        self.fail_migration = False

    @staticmethod
    def scope(organization: UUID, product: UUID) -> MissionScope:
        return MissionScope(str(organization), str(product))

    def ns(self, identity: ResourceIdentity) -> str:
        return f"t-{identity.lease_id[:8]}-{identity.generation}"

    def labels(self, identity: ResourceIdentity) -> dict[str, str]:
        return {
            "app.kubernetes.io/managed-by": MANAGED_BY,
            LABEL_RUN: self.trial.run_label,
            LABEL_LEASE: identity.lease_id,
        }

    def provision(self, identity: ResourceIdentity, ticket: WriteTicket) -> None:
        # Experimental: each kubectl call has its own timeout, but this provisioner does
        # not check the ticket deadline and offers no writer fence. Not a product adapter.
        kind = self.kind[identity.environment_id]
        ns, labels = self.ns(identity), self.labels(identity)
        rows = (
            "order-1,paid\norder-2,shipped\n"
            if kind == "shop"
            else "slot-09:00,free\nslot-10:00,held\n"
        )
        t = self.trial
        t.apply(
            {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": ns, "labels": labels}}
        )
        for name, data in (
            (
                "source",
                {
                    "run.sh": SOURCE.replace("exec sleep", "exit 1; exec sleep")
                    if self.broken
                    else SOURCE
                },
            ),
            (
                "seed",
                {
                    "rows": rows,
                    "revision": f"{kind}-dataset-1",
                    "migration": "migration-ok" if not self.fail_migration else "bad",
                },
            ),
        ):
            t.apply(
                {
                    "apiVersion": "v1",
                    "kind": "ConfigMap",
                    "metadata": {"name": name, "namespace": ns, "labels": labels},
                    "data": data,
                }
            )
        if self.fail_migration:
            raise ProvisioningFailed("synthetic migration rejected before rollout")
        t.apply(
            {
                "apiVersion": "apps/v1",
                "kind": "Deployment",
                "metadata": {"name": "target", "namespace": ns, "labels": labels},
                "spec": {
                    "replicas": 1,
                    "selector": {"matchLabels": {"app": "target"}},
                    "template": {
                        "metadata": {"labels": {**labels, "app": "target"}},
                        "spec": {
                            "automountServiceAccountToken": False,
                            "securityContext": {"runAsNonRoot": True, "runAsUser": 65532},
                            "containers": [
                                {
                                    "name": "target",
                                    "image": t.image,
                                    "imagePullPolicy": "Never",
                                    "command": ["/bin/sh", "/source/run.sh"],
                                    "readinessProbe": {
                                        "exec": {"command": ["cat", "/work/ready"]},
                                        "periodSeconds": 2,
                                    },
                                    "securityContext": {
                                        "allowPrivilegeEscalation": False,
                                        "readOnlyRootFilesystem": True,
                                    },
                                    "resources": {"limits": {"cpu": "50m", "memory": "32Mi"}},
                                    "volumeMounts": [
                                        {
                                            "name": "source",
                                            "mountPath": "/source",
                                            "readOnly": True,
                                        },
                                        {"name": "seed", "mountPath": "/seed", "readOnly": True},
                                        {"name": "work", "mountPath": "/work"},
                                    ],
                                }
                            ],
                            "volumes": [
                                {"name": "source", "configMap": {"name": "source"}},
                                {"name": "seed", "configMap": {"name": "seed"}},
                                {"name": "work", "emptyDir": {"sizeLimit": "1Mi"}},
                            ],
                        },
                    },
                },
            }
        )

    def _pod(self, identity: ResourceIdentity) -> dict[str, Any] | None:
        items = self.trial.pods(self.ns(identity), "app=target")
        live = [p for p in items if not p["metadata"].get("deletionTimestamp")]
        return live[0] if len(live) == 1 else None

    def exec(self, identity: ResourceIdentity, *command: str) -> str:
        pod = self._pod(identity)
        assert pod is not None
        return self.trial.kubectl(
            "exec", "-n", self.ns(identity), pod["metadata"]["name"], "--", *command
        )

    def probe(self, identity: ResourceIdentity) -> Probe:
        pod = self._pod(identity)
        statuses = (pod or {}).get("status", {}).get("containerStatuses") or []
        if not pod or not statuses or not statuses[0].get("ready"):
            return Probe(False, {}, "target not ready")
        ns = self.ns(identity)
        source = json.loads(
            self.trial.kubectl("get", "configmap", "source", "-n", ns, "-o", "json")
        )["data"]
        image_id = statuses[0].get("imageID", "")
        return Probe(
            True,
            {
                "target_revision": "r7",
                "artifact_digest": "sha256:" + image_id.rsplit("sha256:", 1)[-1],
                "source_revision": "sha256-"
                + hashlib.sha256(json.dumps(source, sort_keys=True).encode()).hexdigest()[:32],
                "dataset_revision": self.exec(identity, "cat", "/work/data/revision").strip(),
                "migration_revision": "migration-ok",
            },
        )

    def rows(self, lease: EnvironmentLease) -> str:
        return self.exec(self._identity(lease), "cat", "/work/data/rows")

    def _identity(self, lease: EnvironmentLease) -> ResourceIdentity:
        return ResourceIdentity(
            self.scope(UUID(int=0), UUID(int=0)),
            lease.environment_id,
            lease.lease_id,
            lease.generation,
        )

    def dirty(self, lease: EnvironmentLease) -> None:
        self.exec(self._identity(lease), "sh", "-c", "echo tampered,row >> /work/data/rows")

    def drop_seed(self, lease: EnvironmentLease) -> None:
        identity = self._identity(lease)
        self.trial.kubectl("delete", "configmap", "seed", "-n", self.ns(identity))

    def reset(self, identity: ResourceIdentity, ticket: WriteTicket) -> None:
        ns = self.ns(identity)
        try:
            self.trial.kubectl("get", "configmap", "seed", "-n", ns)
        except RuntimeError:
            raise ProvisioningFailed("seed data missing; cannot restore") from None
        pod = self._pod(identity)
        if pod is not None:
            body = json.dumps(
                {
                    "kind": "DeleteOptions",
                    "apiVersion": "v1",
                    "preconditions": {"uid": pod["metadata"]["uid"]},
                }
            )
            self.trial.kubectl(
                "delete",
                "--raw",
                f"/api/v1/namespaces/{ns}/pods/{pod['metadata']['name']}",
                "-f",
                "-",
                stdin=body,
            )
        self.guard.pause(3)

    def destroy(self, identity: ResourceIdentity) -> None:
        ns = self.ns(identity)
        try:
            found = json.loads(self.trial.kubectl("get", "namespace", ns, "-o", "json"))
        except RuntimeError:
            return
        if found["metadata"].get("labels", {}).get(LABEL_LEASE) != identity.lease_id:
            raise ProvisioningFailed("namespace is not owned by this lease")
        body = json.dumps(
            {
                "kind": "DeleteOptions",
                "apiVersion": "v1",
                "preconditions": {"uid": found["metadata"]["uid"]},
            }
        )
        self.trial.kubectl("delete", "--raw", f"/api/v1/namespaces/{ns}", "-f", "-", stdin=body)

    def hold(self, lease: EnvironmentLease) -> None:
        identity = self._identity(lease)
        self.trial.kubectl(
            "patch",
            "configmap",
            "seed",
            "-n",
            self.ns(identity),
            "--type",
            "merge",
            "-p",
            json.dumps({"metadata": {"finalizers": ["passish.io/trial-hold"]}}),
        )

    def unhold(self, lease: EnvironmentLease) -> None:
        identity = self._identity(lease)
        self.trial.kubectl(
            "patch",
            "configmap",
            "seed",
            "-n",
            self.ns(identity),
            "--type",
            "json",
            "-p",
            json.dumps([{"op": "remove", "path": "/metadata/finalizers"}]),
        )


def vm_used(cluster: OwnedCluster) -> str:
    """Used space of the Podman machine's /var, read-only, for attribution of growth."""

    try:
        out = run([cluster.podman, "machine", "ssh", "df", "-B1", "/var"], cluster.env)
        return f"{int(out.splitlines()[-1].split()[2]) / GIB:.2f} GiB"
    except (RuntimeError, ValueError, IndexError):
        return "unknown"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--admin-url", default=None)
    parser.add_argument("--skip-kueue", action="store_true")
    parser.add_argument(
        "--only",
        choices=("all", "kueue-orphan"),
        default="all",
        help="kueue-orphan reruns only the Kueue comparison and the V007 orphan case",
    )
    args = parser.parse_args()
    import os

    admin = args.admin_url or os.environ.get("PASSISH_TEST_ADMIN_URL")
    guard = Guard(BOUNDS)
    if guard.start_free < BOUNDS.start_floor:
        print("host free space below the start floor; not staging", file=sys.stderr)
        return 2
    evidence: dict[str, Any] = {
        "date": datetime.now(UTC).date().isoformat(),
        "bounds": {
            "start_floor_gib": BOUNDS.start_floor / GIB,
            "stop_floor_gib": BOUNDS.stop_floor / GIB,
            "max_growth_gib": BOUNDS.max_growth / GIB,
            "time_limit_min": BOUNDS.time_limit_s / 60,
        },
    }
    cluster = OwnedCluster()
    trial = Trial(cluster, guard)
    guard.start()
    staging = cluster.directory / "staging"
    try:
        cluster.create()
        version = None
        for _ in range(10):  # The API can briefly refuse right after creation.
            try:
                version = json.loads(trial.kubectl("version", "-o", "json"))["serverVersion"]
                break
            except RuntimeError:
                guard.pause(3)
        evidence["cluster"] = {
            "run": cluster.run_id,
            "kind_node_image": "kindest/node:v1.37.0",
            "server_version": None if version is None else version["gitVersion"],
        }
        evidence["workload_image"] = trial.choose_image()
        trial.focus = args.only
        evidence["vm_var_used_before"] = vm_used(cluster)
        if args.only == "all":
            trial.v003()
        if args.skip_kueue:
            evidence["kueue"] = "untested: skipped by flag"
        else:
            staging.mkdir(mode=0o700)
            if guard.growth_headroom() < BOUNDS.max_growth / 2:
                evidence["kueue"] = "untested: insufficient growth headroom"
            else:
                try:
                    evidence["kueue"] = trial.kueue(staging)
                except Stop:
                    raise
                except Exception as error:  # noqa: BLE001 - recorded.
                    evidence["kueue"] = f"failed: {type(error).__name__}: {error}"[:200]
        if admin:
            trial.v007(admin)
        else:
            evidence["v007"] = "untested: no loopback PostgreSQL admin URL"
    except Stop as stop:
        evidence["stopped"] = str(stop)
    except Exception as error:  # noqa: BLE001 - recorded with teardown.
        evidence["error"] = f"{type(error).__name__}: {error}"[:200]
    finally:
        guard.halt.set()
        evidence["results"] = trial.results
        evidence["teardown"] = cluster.teardown()
        evidence["resources"] = guard.report()
        evidence["vm_var_used_after"] = vm_used(cluster)
        args.evidence.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n")
    failed = [r["scenario"] for r in trial.results if not r["passed"]]
    print(json.dumps({"failed": failed, "teardown": evidence["teardown"]}))
    return 1 if failed or "error" in evidence or "stopped" in evidence else 0


if __name__ == "__main__":
    raise SystemExit(main())
