"""Bounded #50 cluster acceptance: mission execution on native Jobs (V003) and V007.

Run from the repository root, only with explicit authorization and a coordinated slot:

    uv run --frozen python experiments/v050-cluster/acceptance.py \\
        --postgres-bin "$PASSISH_POSTGRES_BIN" --evidence /outside/repo/cluster.json

It creates one owned Podman network and kind cluster (``../v003-jobs/ownership.py``),
stages the local official Python image into the node by archive (nothing is pulled), and
drives the merged product ports against it: ``KubernetesJobEngine`` and ``KubectlApi``
behind ``WorkflowDelivery`` and ``RuntimeRelay``, ``RecoveryService`` with a reconciler
that fences and looks up inside the target pod, and ``EnvironmentService`` with
``KubectlInventory``. Missions, approvals and policies go through the REST API of the
merged default application on a private PostgreSQL server (``scripts/accept_missions``).
The same labelled harness roles as in the native run plan and close missions.

Bounds: host free space is sampled every 2 s and the Podman machine's /var every 15 s.
Staging stops at 13 GiB host free, 3 GiB host or guest growth, or 30 minutes; a tripped
bound wakes waits and kills a running staging tool call. Teardown is never interrupted
and deletes only the run's verified network and node by ID. Images are never removed.
"""

import argparse
import hashlib
import json
import signal
import sys
import threading
import time
import traceback
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, LiteralString, override
from uuid import UUID

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments/v003-jobs"))
sys.path.insert(0, str(HERE))

import bounds  # noqa: E402
import incluster  # noqa: E402
import ownership  # noqa: E402
import psycopg  # noqa: E402
import safety  # noqa: E402
from bounds import GIB, Bounds, Guard, Stop  # noqa: E402
from ownership import OwnedCluster  # noqa: E402
from passish_api.adapters.environment_postgres import PostgresEnvironmentStore  # noqa: E402
from passish_api.adapters.kubernetes_jobs import (  # noqa: E402
    ENGINE_NAME,
    LABEL_INSTANCE,
    LABEL_RUN,
    MANAGED_BY,
    JobProfile,
    KubectlInventory,
    KubernetesJobEngine,
)
from passish_api.adapters.runtime_postgres import PostgresRuntimeStore  # noqa: E402
from passish_api.application.admission import (  # noqa: E402
    AdmissionResult,
    AdmissionService,
    DispatchRequest,
    Readiness,
    Worker,
    wire,
)
from passish_api.application.admission_contract import encode_terms  # noqa: E402
from passish_api.application.environment import (  # noqa: E402
    EnvironmentService,
    EnvironmentSettings,
    ResourceIdentity,
    WriteTicket,
)
from passish_api.application.mission_contract import encode_time  # noqa: E402
from passish_api.application.recovery import (  # noqa: E402
    Operation,
    RecoveryReport,
    RecoveryService,
    RecoverySettings,
    TargetFinding,
)
from passish_api.application.registry import Principal  # noqa: E402
from passish_api.application.runtime import (  # noqa: E402
    DispatchMapping,
    RelaySettings,
    RuntimeRelay,
    WorkflowDelivery,
)
from passish_api.domain.admission import PolicyMode, PolicyTerms, TriggerKind  # noqa: E402
from passish_api.domain.assignment import Assignment  # noqa: E402
from passish_api.domain.environment import EnvironmentLease, LeaseState  # noqa: E402
from passish_api.domain.mission import MissionRef, MissionScope, Reconciliation  # noqa: E402
from passish_api.domain.resources import BudgetLevel, ResourceKind, Resources  # noqa: E402
from trial import Targets, Trial  # noqa: E402

from scripts.accept_missions import Acceptance, Checks  # noqa: E402
from scripts.mission_acceptance import evaluator, verdict  # noqa: E402
from scripts.mission_acceptance.compose import (  # noqa: E402
    HarnessCloser,
    HarnessPlanner,
    settings,
)
from scripts.mission_acceptance.target import business_record  # noqa: E402

IMAGE = "docker.io/library/python:3.15.3-slim-trixie"
BOUNDS = Bounds(start_floor=17 * GIB, stop_floor=13 * GIB, max_growth=3 * GIB)
GUEST_GROWTH = 3 * GIB
TARGET_NS, JOBS_NS, CONTROL_NS = "acc-target", "acc-jobs", "acc-control"
TARGET_URL = f"http://target.{TARGET_NS}.svc:8080"
# No worker transport exists, so a Jobs attempt never heartbeats: the lease is fixed.
LEASE_S = 150.0
SHORT_LEASE_S = 40.0
# How long a blocked control is watched for a new claim, Job or submission before resuming.
SETTLE_S = 20.0
SLOT = Resources.of({ResourceKind.WORKER_SLOTS: 1, ResourceKind.BROWSER_SLOTS: 1})
STAGING = threading.Event()


# -- bounds -------------------------------------------------------------------------------------


class GuestGuard(threading.Thread):
    """Samples the Podman machine's /var use read-only and trips the shared guard."""

    def __init__(self, cluster: OwnedCluster, guard: Guard, interval: float = 15) -> None:
        super().__init__(daemon=True)
        self.cluster, self.guard, self.interval = cluster, guard, interval
        self.halt = threading.Event()
        self.start_used = self.used()
        self.max_used = self.start_used

    def used(self) -> int:
        out = bounds.run(
            [self.cluster.podman, "machine", "ssh", "df", "-B1", "/var"], self.cluster.env, 30
        )
        return int(out.splitlines()[-1].split()[2])

    @override
    def run(self) -> None:
        while not self.halt.wait(self.interval):
            try:
                used = self.used()
            except (RuntimeError, ValueError, IndexError):
                continue
            self.max_used = max(self.max_used, used)
            if used - self.start_used >= GUEST_GROWTH and self.guard.reason is None:
                self.guard.reason = "guest growth reached the bound"
                self.guard.tripped.set()

    def report(self) -> dict[str, Any]:
        return {
            "start_used_gib": round(self.start_used / GIB, 2),
            "max_growth_gib": round((self.max_used - self.start_used) / GIB, 2),
            "scope": "Podman machine /var used bytes, shared with other users of the machine",
        }


def interruptible_staging(guard: Guard) -> None:
    """Cluster creation stops when a bound trips; teardown calls are never interrupted."""

    original = bounds.run

    def staged(
        args: list[str],
        env: dict[str, str],
        timeout: float = 120,
        stdin: str | None = None,
        interrupt: threading.Event | None = None,
        action: str | None = None,
    ) -> str:
        if STAGING.is_set() and interrupt is None:
            interrupt = guard.tripped
        return original(args, env, timeout, stdin, interrupt, action)

    setattr(ownership, "run", staged)  # noqa: B010 - patch the imported name in place


# -- shared inventories -------------------------------------------------------------------------


def inventory(podman: str, env: dict[str, str]) -> dict[str, Any]:
    """Shared machine state, read-only. Only counts and digests reach evidence."""

    def ids(*args: str) -> list[str]:
        return sorted(bounds.run([podman, *args], env, 60).split())

    return {
        "containers": ids("ps", "-a", "--no-trunc", "--format", "{{.ID}}"),
        "networks": ids("network", "ls", "--no-trunc", "--format", "{{.ID}}"),
        "images": ids("images", "-a", "--no-trunc", "--format", "{{.ID}}"),
        "kind_clusters": len(bounds.run(["kind", "get", "clusters"], env, 60).split()),
    }


def compare(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    def digest(values: set[str]) -> str:
        return hashlib.sha256("\n".join(sorted(values)).encode()).hexdigest()[:16]

    out: dict[str, Any] = {"kind_clusters": [before["kind_clusters"], after["kind_clusters"]]}
    for key in ("containers", "networks", "images"):
        b, a = set(before[key]), set(after[key])
        out[key] = {
            "before": len(b),
            "after": len(a),
            "preexisting_removed": len(b - a),
            "left_added": len(a - b),
            "unchanged": a == b,
            "digest_before": digest(b),
            "digest_after": digest(a),
        }
    return out


# -- cluster objects ----------------------------------------------------------------------------


def _phase(pod: dict[str, Any]) -> str | None:
    phase = pod.get("status", {}).get("phase")
    return phase if isinstance(phase, str) else None


class Cluster:
    def __init__(self, trial: Trial) -> None:
        self.trial = trial
        self.run_label = trial.run_label

    def labels(self, **extra: str) -> dict[str, str]:
        return {"app.kubernetes.io/managed-by": MANAGED_BY, LABEL_RUN: self.run_label, **extra}

    def pod(
        self, namespace: str, name: str, labels: dict[str, str], command: list[str], app: bool
    ) -> dict[str, Any]:
        container: dict[str, Any] = {
            "name": "main",
            "image": self.trial.image,
            "imagePullPolicy": "Never",
            "command": command,
            "securityContext": {
                "allowPrivilegeEscalation": False,
                "readOnlyRootFilesystem": True,
                "capabilities": {"drop": ["ALL"]},
            },
            "resources": {"limits": {"cpu": "200m", "memory": "96Mi"}},
        }
        spec: dict[str, Any] = {
            "restartPolicy": "Never",
            "automountServiceAccountToken": False,
            "enableServiceLinks": False,
            "securityContext": {
                "runAsNonRoot": True,
                "runAsUser": 65532,
                "runAsGroup": 65532,
                "fsGroup": 65532,
                "seccompProfile": {"type": "RuntimeDefault"},
            },
            "containers": [container],
        }
        if app:
            container["volumeMounts"] = [
                {"name": "app", "mountPath": "/app", "readOnly": True},
                {"name": "data", "mountPath": "/data"},
            ]
            spec["volumes"] = [
                {"name": "app", "configMap": {"name": "target-src"}},
                {"name": "data", "emptyDir": {"sizeLimit": "8Mi"}},
            ]
        return {
            "apiVersion": "v1",
            "kind": "Pod",
            "metadata": {"name": name, "namespace": namespace, "labels": labels},
            "spec": spec,
        }

    def get(self, namespace: str, kind: str, name: str) -> dict[str, Any] | None:
        try:
            return json.loads(self.trial.kubectl("get", kind, name, "-n", namespace, "-o", "json"))
        except RuntimeError:
            return None

    def ready(self, namespace: str, name: str) -> bool:
        pod = self.get(namespace, "pod", name) or {}
        statuses = pod.get("status", {}).get("containerStatuses") or []
        return bool(statuses and statuses[0].get("ready"))

    def uid(self, namespace: str, name: str) -> str | None:
        pod = self.get(namespace, "pod", name)
        return None if pod is None else str(pod["metadata"]["uid"])

    def start_pod(self, manifest: dict[str, Any]) -> None:
        self.trial.apply(manifest)
        meta = manifest["metadata"]
        if not self.trial.wait(lambda: self.ready(meta["namespace"], meta["name"]), 180, 2):
            raise RuntimeError(f"pod {meta['name']} not ready")

    def deploy_target(self, records: dict[str, Any]) -> str:
        t = self.trial
        t.apply(
            {
                "apiVersion": "v1",
                "kind": "ConfigMap",
                "metadata": {"name": "target-src", "namespace": TARGET_NS, "labels": self.labels()},
                "data": {"target.py": incluster.TARGET, "records.json": json.dumps(records)},
            }
        )
        command = ["python", "/app/target.py", "serve"]
        self.start_pod(self.pod(TARGET_NS, "target", self.labels(app="target"), command, True))
        t.apply(
            {
                "apiVersion": "v1",
                "kind": "Service",
                "metadata": {"name": "target", "namespace": TARGET_NS, "labels": self.labels()},
                "spec": {
                    "selector": {"app": "target"},
                    "ports": [{"port": 8080, "targetPort": 8080}],
                },
            }
        )
        uid = self.uid(TARGET_NS, "target")
        assert uid is not None
        return uid

    def probe(self, namespace: str, name: str) -> str:
        out = self.trial.kubectl(
            "exec", "-n", namespace, name, "--", "python", "-c", incluster.PROBE, TARGET_URL
        )
        return out.strip()

    def target(self, *args: str) -> dict[str, Any]:
        out = self.trial.kubectl(
            "exec", "-n", TARGET_NS, "target", "--", "python", "/app/target.py", *args
        )
        return json.loads(out)

    def policy(self) -> dict[str, Any]:
        """Ingress to the target only from this run's pods in the jobs namespace (one peer)."""

        peer = {
            "namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": JOBS_NS}},
            "podSelector": {"matchLabels": {LABEL_RUN: self.run_label}},
        }
        return {
            "apiVersion": "networking.k8s.io/v1",
            "kind": "NetworkPolicy",
            "metadata": {"name": "target-ingress", "namespace": TARGET_NS, "labels": self.labels()},
            "spec": {
                "podSelector": {"matchLabels": {"app": "target"}},
                "policyTypes": ["Ingress"],
                "ingress": [{"from": [peer], "ports": [{"protocol": "TCP", "port": 8080}]}],
            },
        }


class ClusterReconciler:
    """``RecoveryTarget`` that fences and looks up inside the target pod; it cannot submit."""

    def __init__(self, cluster: Cluster, kinds: dict[str, str]) -> None:
        self.cluster = cluster
        self.kinds = kinds

    def reconcile(self, operation: Operation) -> TargetFinding:
        scope = operation.scope
        request = {
            "organization_id": scope.organization_id,
            "product_id": scope.product_id,
            "operation_key": operation.operation_key,
            "generation": operation.generation,
            "product_kind": self.kinds[scope.product_id],
        }
        found = self.cluster.target("reconcile", json.dumps(request))
        result = Reconciliation.PRESENT if found["found"] else Reconciliation.ABSENT
        return TargetFinding(result, found["fenced_through"], "target_pod_lookup")


class PausableTargets(Targets):
    """#49 harness provisioner whose next provision can pause after its first write."""

    def __init__(self, trial: Trial) -> None:
        super().__init__(trial)
        self.guard = trial.guard  # The #49 class reads it in reset but never sets it.
        self.pause_next = threading.Event()
        self.paused = threading.Event()
        self.resume = threading.Event()

    @override
    def provision(self, identity: ResourceIdentity, ticket: WriteTicket) -> None:
        if self.pause_next.is_set():
            self.pause_next.clear()
            namespace = {
                "apiVersion": "v1",
                "kind": "Namespace",
                "metadata": {"name": self.ns(identity), "labels": self.labels(identity)},
            }
            self.trial.apply(namespace)
            self.paused.set()
            # Paused past its deadline on purpose: this writer ignores the ticket.
            while not self.resume.wait(1):
                if self.guard.reason is not None:
                    break
        super().provision(identity, ticket)


# -- acceptance ---------------------------------------------------------------------------------


class Driver(threading.Thread):
    """Steps the product relay and the labelled harness roles, as a runtime process would."""

    def __init__(self, owner: "ClusterAcceptance") -> None:
        super().__init__(daemon=True)
        self.owner = owner
        self.halt = threading.Event()
        self.errors: list[str] = []

    def step(self) -> None:
        o = self.owner
        o.planner.step()
        for worker in o.workers.values():
            for _ in range(4):
                if o.claimer.claim(o.org, worker) is None:
                    break
        o.relay.tick()
        o.closer.step()
        o.closer.cleanup()

    @override
    def run(self) -> None:
        while not self.halt.wait(1):
            try:
                self.step()
            except Stop:
                return
            except Exception as error:  # noqa: BLE001 - recorded; the loop continues.
                self.errors.append(f"{type(error).__name__}: {error}"[:200])


class ClusterAcceptance:
    def __init__(self, args: argparse.Namespace, cluster: OwnedCluster, guard: Guard) -> None:
        self.args = args
        self.cluster = cluster
        self.guard = guard
        self.checks = Checks()
        self.report: dict[str, Any] = {}
        self.trial = Trial(cluster, guard)
        self.k = Cluster(self.trial)
        self.driver: Driver | None = None
        self.acc: Acceptance | None = None
        self.workers = {"shop": "w-shop", "booking": "w-booking"}

    @property
    def a(self) -> Acceptance:
        assert self.acc is not None
        return self.acc

    def wait[T](
        self, check: Callable[[], T | None], timeout: float, what: str, every: float = 2
    ) -> T:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            self.guard.check()
            value = check()
            if value:
                return value
            self.guard.pause(every)
        raise TimeoutError(what)

    # -- staging ------------------------------------------------------------------------------

    def stage(self) -> None:
        self.report["image"] = self.load_image()
        for name in (TARGET_NS, JOBS_NS, CONTROL_NS):
            self.trial.namespace(name)
        records = {
            f"{kind}:{task}": business_record(True, kind == "shop", task)
            for kind, task in (
                ("shop", "seed"),
                ("shop", "order"),
                ("booking", "seed"),
                ("booking", "reserve"),
            )
        }
        self.target_uid = self.k.deploy_target(records)
        same = self.k.labels(role="probe")
        sleep = ["sleep", "1800"]
        self.k.start_pod(self.k.pod(CONTROL_NS, "control", same, sleep, False))
        self.k.start_pod(self.k.pod(JOBS_NS, "job-probe", same, sleep, False))
        self.k.start_pod(self.k.pod(JOBS_NS, "unlabelled", {"role": "probe"}, sleep, False))

    def load_image(self) -> dict[str, str]:
        c = self.cluster
        archive = c.directory / "image.tar"
        local = bounds.run([c.podman, "image", "inspect", "--format", "{{.Id}}", IMAGE], c.env)
        bounds.run(
            [c.podman, "save", "--format", "docker-archive", "-o", str(archive), IMAGE],
            c.env,
            180,
            interrupt=self.guard.tripped,
        )
        bounds.run(
            ["kind", "load", "image-archive", str(archive), "--name", c.name],
            c.env,
            300,
            interrupt=self.guard.tripped,
        )
        archive.unlink()
        images = json.loads(c.node_exec("crictl", "images", "-o", "json"))["images"]
        found = [i["id"] for i in images if IMAGE in (i.get("repoTags") or [])]
        if len(found) != 1:
            raise RuntimeError("staged image not found in the node")
        self.trial.image = found[0]
        return {"image": IMAGE, "local_id": local.strip(), "node_image_id": found[0]}

    # -- NetworkPolicy ------------------------------------------------------------------------

    def network_policy(self) -> None:
        def sample() -> dict[str, str]:
            return {
                "control_namespace": self.k.probe(CONTROL_NS, "control"),
                "jobs_namespace_run_label": self.k.probe(JOBS_NS, "job-probe"),
                "jobs_namespace_no_run_label": self.k.probe(JOBS_NS, "unlabelled"),
            }

        before = sample()
        self.trial.apply(self.k.policy())
        self.guard.pause(5)
        applied = sample()
        self.report["network_policy"] = {"before": before, "applied": applied}
        self.checks.add(
            "netpol_baseline",
            "Before the policy, all three probes reach the same healthy target endpoint",
            set(before.values()) == {"reachable"},
            before,
        )
        self.checks.add(
            "netpol_enforced",
            "With the policy applied, only the run-labelled pod in the jobs namespace is"
            " allowed; the same labels in another namespace and the jobs namespace without"
            " the run label are denied",
            applied["jobs_namespace_run_label"] == "reachable"
            and applied["control_namespace"].startswith("unreachable")
            and applied["jobs_namespace_no_run_label"].startswith("unreachable"),
            applied,
        )

    # -- platform -----------------------------------------------------------------------------

    def platform(self) -> None:
        options = argparse.Namespace(
            postgres_bin=self.args.postgres_bin, hold=False, web=False, hold_s=0
        )
        self.acc = acc = Acceptance(options)
        acc.setup()
        acc.register()
        acc.api = acc.default  # The merged default application serves every REST call here.
        self.owner = Principal(acc.principals["owner"])
        self.org = UUID(acc.org)
        self.products = {kind: UUID(value) for kind, value in acc.products.items()}
        self.kinds = {value: kind for kind, value in acc.products.items()}
        self.store = PostgresRuntimeStore(acc.runtime_url)
        self.admission: AdmissionService = wire(self.store, settings(LEASE_S))
        # The no_intent control claims with a short lease so it expires while the writer lives.
        self.short: AdmissionService = wire(self.store, settings(SHORT_LEASE_S))
        self.claimer = self.admission
        acc.operator = self.admission
        acc.workers = self.workers
        acc.revisions = {"shop": "r7", "booking": "b3"}
        a, org = self.admission, self.org
        a.configure_budget(
            self.owner,
            org,
            self.products["shop"],
            BudgetLevel.ORGANIZATION,
            Resources.of({ResourceKind.WORKER_SLOTS: 8, ResourceKind.BROWSER_SLOTS: 8}),
            Resources.of({ResourceKind.WORKER_SLOTS: 2, ResourceKind.BROWSER_SLOTS: 2}),
        )
        each = Resources.of({ResourceKind.WORKER_SLOTS: 3, ResourceKind.BROWSER_SLOTS: 3})
        for kind, product in self.products.items():
            a.configure_budget(self.owner, org, product, BudgetLevel.PRODUCT, each)
            capability = frozenset({"browser"})
            worker = Worker(self.workers[kind], frozenset({str(product)}), capability, True)
            a.register_worker(self.owner, org, product, worker)
            ready = Readiness(
                acc.envs[kind],
                acc.revisions[kind],
                f"fp-{kind}",
                True,
                datetime.now(UTC) + timedelta(days=1),
            )
            a.record_readiness(org, product, ready)
        script = incluster.WORKER.replace("KINDS", json.dumps(self.kinds)).replace(
            "TARGET_URL", json.dumps(TARGET_URL)
        )
        profile = JobProfile(
            JOBS_NS,
            self.k.run_label,
            self.trial.image,
            ("python", "-c", script),
            cpu="200m",
            memory="96Mi",
            pull_policy="Never",
        )
        now = lambda: datetime.now(UTC)  # noqa: E731
        self.engine = KubernetesJobEngine(self.trial.api(JOBS_NS), profile, now)
        self.delivery = WorkflowDelivery(self.store, {ENGINE_NAME: self.engine}, ENGINE_NAME)
        self.relay = RuntimeRelay(self.admission, self.store, self.delivery, RelaySettings())
        reconciler = ClusterReconciler(self.k, self.kinds)
        self.recovery = RecoveryService(self.admission, self.store, reconciler, RecoverySettings())
        self.planner = HarnessPlanner(self.admission, acc.runtime_url, self.owner, self.kinds)
        self.closer = HarnessCloser(self.admission, acc.runtime_url, self.owner, self.kinds)
        self.driver = Driver(self)
        self.driver.start()

    def body(self, label: str) -> dict[str, Any]:
        return self.a.mission(label)

    def state(self, label: str) -> str:
        return str(self.body(label)["mission"]["state"]["state"])

    def until(self, label: str, states: set[str], timeout: float = 180) -> dict[str, Any]:
        def check() -> dict[str, Any] | None:
            body = self.body(label)
            return body if body["mission"]["state"]["state"] in states else None

        return self.wait(check, timeout, f"{label} reaches {sorted(states)}")

    def mapping(self, label: str, task: str, generation: int | None = None) -> DispatchMapping:
        m = self.a.missions[label]
        scope = MissionScope(self.a.org, self.a.products[m["kind"]])
        with self.store.transaction() as tx:
            for assignment in tx.mission_assignments(MissionRef(scope, m["mission_id"])):
                if assignment.task_id == task:
                    wanted = assignment.generation if generation is None else generation
                    found = tx.dispatch(scope, assignment.assignment_id, wanted)
                    if found is not None:
                        return found
        raise LookupError(f"{label}/{task}")

    def jobs(self, selector: str) -> list[dict[str, Any]]:
        out = self.trial.kubectl("get", "jobs", "-n", JOBS_NS, "-l", selector, "-o", "json")
        return json.loads(out)["items"]

    def job_pods(self, instance: str, phase: str | None = None) -> list[dict[str, Any]]:
        pods = self.trial.pods(JOBS_NS, f"{LABEL_INSTANCE}={instance}")
        return [p for p in pods if phase is None or _phase(p) == phase]

    def pauses(self, phase: str) -> list[dict[str, Any]]:
        return [p for p in self.k.target("dump")["pauses"] if p["phase"] == phase]

    # -- V003 mission execution ---------------------------------------------------------------

    def explicit_shop(self) -> None:
        acc = self.a
        self.k.target("arm", "after:order")
        status, _ = acc.create("shop", "shop", "jobs-shop", "Checkout regression r7 on Jobs")
        waiting = self.until("shop", {"awaiting_approval"})
        approved, _ = acc.approve("shop", waiting["mission"]["state"]["revision"])
        pause = self.wait(lambda: self.pauses("after"), 240, "order committed and paused")[0]
        effects = [
            e
            for e in self.k.target("dump")["effects"]
            if e["operation_key"] == pause["operation_key"]
        ]
        mapping = self.mapping("shop", "order")
        running = self.job_pods(mapping.attempt.instance_id, "Running")
        self.order = mapping
        self.checks.add(
            "jobs_commit_before_ack",
            "Explicit shop mission approved over REST; its order Job committed at the target"
            " and is still running with no result recorded",
            status == 201
            and approved == 200
            and len(effects) == 1
            and len(running) == 1
            and mapping.engine_status is None
            and self.state("shop") == "running",
            {
                "effects_for_key": len(effects),
                "running_pods": len(running),
                "dispatch_state": mapping.state.value,
                "mission": self.state("shop"),
            },
        )
        att = mapping.attempt
        request = DispatchRequest(
            att.scope.organization_id,
            att.scope.product_id,
            att.mission_id,
            att.assignment_id,
            att.operation_key,
            att.attempt,
            att.generation,
            att.worker_id,
            att.deadline,
        )
        receipt = self.delivery.deliver(request)
        document = {"schema_version": 1, "deadline": encode_time(att.deadline)}
        self.engine.start(att.instance_id, document)
        same = self.jobs(f"{LABEL_INSTANCE}={att.instance_id}")
        self.checks.add(
            "jobs_duplicate_start",
            "Redelivery through the product port and a repeated engine start adopt the one Job",
            receipt and len(same) == 1 and len(self.job_pods(att.instance_id)) == 1,
            {"receipt": receipt, "jobs_for_instance": len(same)},
        )

    def booking_while_busy(self) -> None:
        acc = self.a
        terms = PolicyTerms(
            PolicyMode.PREAUTHORIZED,
            frozenset({TriggerKind.RELEASE_EVENT}),
            acc.work("booking", "Booking availability check b3"),
            timedelta(0),
            2,
            timedelta(hours=1),
            Resources.of({ResourceKind.WORKER_SLOTS: 10, ResourceKind.BROWSER_SLOTS: 10}),
            datetime.now(UTC) + timedelta(days=7),
        )
        path = acc.path("booking", "/policies/booking-availability")
        _, policy = acc.api.rest(
            "PUT", path, {"request_key": "create-policy", "terms": encode_terms(terms)}
        )
        status, policy = acc.api.rest(
            "POST",
            path + "/status",
            {"request_key": "enable", "expected_version": policy["version"], "status": "enabled"},
        )
        self.policy_revision = policy["revision"]
        result = self.occurrence("release-b3")
        assert result.mission is not None
        acc.missions["booking"] = {"kind": "booking", "mission_id": result.mission.ref.mission_id}
        done = self.until("booking", {"completed"}, 240)
        holding = self.job_pods(self.order.attempt.instance_id, "Running")
        self.checks.add(
            "jobs_booking_while_busy",
            "Enabled preauthorized booking policy ran to completion on Jobs while the shop"
            " order pod held its claim",
            status == 200
            and done["mission"]["state"]["state"] == "completed"
            and len(holding) == 1
            and self.state("shop") == "running",
            {"booking": done["mission"]["state"]["state"], "shop": self.state("shop")},
        )

    def occurrence(self, occurrence_id: str) -> AdmissionResult:
        return self.admission.admit_occurrence(
            self.org,
            self.products["booking"],
            {
                "policy_id": "booking-availability",
                "policy_revision": self.policy_revision,
                "occurrence_id": occurrence_id,
                "trigger": "release_event",
                "observed_at": encode_time(datetime.now(UTC).replace(microsecond=0)),
                "scheduled_for": None,
                "caused_by_policy": None,
            },
        )

    def delete_pod(self, pod: dict[str, Any]) -> None:
        """Delete exactly this pod object: the API refuses if the UID no longer matches."""

        options = {
            "kind": "DeleteOptions",
            "apiVersion": "v1",
            "preconditions": {"uid": pod["metadata"]["uid"]},
            "gracePeriodSeconds": 0,
        }
        self.trial.kubectl(
            "delete",
            "--raw",
            f"/api/v1/namespaces/{JOBS_NS}/pods/{pod['metadata']['name']}",
            "-f",
            "-",
            stdin=json.dumps(options),
        )

    def pod_loss_and_recovery(self) -> None:
        instance = self.order.attempt.instance_id
        self.delete_pod(self.job_pods(instance, "Running")[0])
        recovering = self.until("shop", {"recovering"}, 240)
        mapping = self.mapping("shop", "order", self.order.attempt.generation)
        status = None if mapping.engine_status is None else mapping.engine_status.value
        self.checks.add(
            "jobs_pod_loss_uncertain",
            "Deleting the committed order's pod by UID failed its Job without a retry pod;"
            " the relay recorded an unknown effect and the hold stayed",
            recovering["recovery"]["unknown_effect"]
            and bool(recovering["holds"])
            and not self.job_pods(instance, "Running"),
            {
                "state": recovering["mission"]["state"]["state"],
                "engine_status": status,
                "callback": mapping.callback,
                "holds": len(recovering["holds"]),
            },
        )
        with self.store.transaction() as tx:
            intent = tx.intent_exists(mapping.scope, mapping.attempt.operation_key)
        report = self.recovery.reconcile(
            self.org, self.products["shop"], mapping.attempt.assignment_id
        )
        observed = _report(report) | {
            "platform_intent_recorded": intent,
            "submission_path": _str(mapping.submission),
        }
        self.checks.add(
            "jobs_recovered_from_target",
            "Reconciliation fenced the operation in the target pod, found the order and"
            " completed the assignment once with proof target_fenced on the external path"
            " (before #73 the proof was recorded as no_intent)",
            observed["result"] == "present"
            and observed["decision"] == "completed"
            and observed["proof"] == "target_fenced"
            and observed["submission_path"] == "external",
            observed,
        )
        self.until("shop", {"completed"}, 240)

    def no_intent_control(self) -> None:
        """Negative control: a live, non-fencing Jobs writer past its lease (#73).

        The writer pauses between lookup and submit until its lease expires. After one
        reconciliation, either outcome is observed without waiting for completion: a
        retry (the #73 defect) is followed to its effects, and a safe outcome must stay
        blocked with no new generation, Job, submission or effect while the writer is
        out. Only then is the writer resumed, reconciled again and counted.
        """

        acc = self.a
        self.k.target("arm", "before:reserve")
        self.claimer = self.short
        result = self.occurrence("release-b4")
        assert result.mission is not None
        acc.missions["booking_live"] = {
            "kind": "booking",
            "mission_id": result.mission.ref.mission_id,
        }
        paused = self.wait(lambda: self.pauses("before"), 120, "booking paused before submit")
        claimed = self.reserve_assignment()
        self.until("booking_live", {"recovering"}, SHORT_LEASE_S * 4)
        expired = self.reserve_assignment()
        first = self.mapping("booking_live", "reserve", 1)
        prefix = acc.missions["booking_live"]["mission_id"] + ":"
        alive = self.job_pods(first.attempt.instance_id, "Running")
        reconciled_at = datetime.now(UTC)
        report = self.recovery.reconcile(
            self.org, self.products["booking"], first.attempt.assignment_id
        )
        observed: dict[str, Any] = {
            "writer_paused_before_submit": any(
                p["operation_key"].startswith(prefix) for p in paused
            ),
            "writer_running_at_reconcile": len(alive) == 1,
            "lease": {
                "claimed_status": claimed.status.value,
                "claimed_generation": claimed.generation,
                "claimed_lease_expires_at": encode_time(claimed.lease_expires_at)
                if claimed.lease_expires_at is not None
                else None,
                "reconciled_after_expiry": claimed.lease_expires_at is not None
                and reconciled_at >= claimed.lease_expires_at,
                "expired_status": expired.status.value,
                "expired_reason": expired.reason,
                "expired_generation": expired.generation,
            },
            "submission_path": _str(first.submission),
            "work_reservations_before_reconcile": self.work_reservations(first),
            "first_reconcile": _report(report),
        }
        if observed["first_reconcile"]["decision"] == "retry":
            # The #73 path: follow the retry, then let the first writer submit too.
            self.until("booking_live", {"completed"}, 240)
        else:
            self.guard.pause(SETTLE_S)
            observed["before_resume"] = self.booking_live_state(prefix, first)
        self.k.target("resume")
        self.wait(
            lambda: not self.job_pods(first.attempt.instance_id, "Running"),
            120,
            "first booking Job finished",
        )
        after: dict[str, Any] = {}
        if observed["first_reconcile"]["decision"] != "retry":
            after["reconcile"] = _report(
                self.recovery.reconcile(
                    self.org, self.products["booking"], first.attempt.assignment_id
                )
            )
            after["mission_state"] = self.until(
                "booking_live", {"completed", "failed", "cancelled", "blocked"}, 240
            )["mission"]["state"]["state"]
        dump = self.k.target("dump")
        effects = [
            e
            for e in dump["effects"]
            if e["operation_key"].startswith(prefix) and e["kind"] == "booking"
        ]
        submissions = [
            s
            for s in dump["submissions"]
            if s["operation_key"].startswith(prefix) and s["task"] == "reserve"
        ]
        after |= {
            "submissions": len(submissions),
            "effects": len(effects),
            "effect_generations": sorted(e["generation"] for e in effects),
        }
        after["work_reservations"] = self.work_reservations(first)
        observed["after_resume"] = after
        passed, reasons = verdict.no_intent_control(observed)
        observed["reasons"] = reasons
        self.checks.add(
            "jobs_no_intent_duplicate_control",
            "A live, non-fencing Jobs writer past its lease is never settled as retryable:"
            " the work stays blocked until it returns, then completes with one submission"
            " and one effect (failed on a8388e9 with a duplicate booking, #73)",
            passed,
            observed,
        )

    def booking_live_state(self, prefix: str, first: DispatchMapping) -> dict[str, Any]:
        """The blocked control while its writer is out, from platform and target records."""

        m = self.a.missions["booking_live"]
        scope = MissionScope(self.a.org, self.a.products["booking"])
        with self.store.transaction() as tx:
            generations = sorted(
                a.generation
                for a in tx.mission_assignments(MissionRef(scope, m["mission_id"]))
                if a.task_id == "reserve"
            )
        instances = {first.attempt.instance_id, *self.later_generation_jobs(scope, first)}
        jobs = [
            j
            for j in self.jobs(f"{LABEL_RUN}={self.k.run_label}")
            if j["metadata"].get("labels", {}).get(LABEL_INSTANCE) in instances
        ]
        dump = self.k.target("dump")
        body = self.body("booking_live")
        return {
            "mission_state": body["mission"]["state"]["state"],
            "generations": generations,
            "jobs": len(jobs),
            "submissions": sum(
                1
                for s in dump["submissions"]
                if s["operation_key"].startswith(prefix) and s["task"] == "reserve"
            ),
            "effects": sum(
                1
                for e in dump["effects"]
                if e["operation_key"].startswith(prefix) and e["kind"] == "booking"
            ),
            "work_reservations": self.work_reservations(first),
        }

    def reserve_assignment(self) -> Assignment:
        """The booking control's reserve assignment as the platform records it now."""

        m = self.a.missions["booking_live"]
        scope = MissionScope(self.a.org, self.a.products["booking"])
        with self.store.transaction() as tx:
            for assignment in tx.mission_assignments(MissionRef(scope, m["mission_id"])):
                if assignment.task_id == "reserve":
                    return assignment
        raise LookupError("booking_live/reserve")

    def work_reservations(self, mapping: DispatchMapping) -> list[dict[str, str]]:
        """Work holds recorded for exactly this assignment, from the platform tables."""

        scope = mapping.scope
        with psycopg.connect(self.a.reader_url) as conn:
            rows = conn.execute(
                "SELECT reservation_id::text, status FROM reservations"
                " WHERE organization_id = %s AND product_id = %s AND assignment_id = %s"
                " AND purpose = 'work' ORDER BY reservation_id",
                (
                    scope.organization_id,
                    scope.product_id,
                    mapping.attempt.assignment_id,
                ),
            ).fetchall()
        return [{"reservation_id": str(r[0]), "status": str(r[1])} for r in rows]

    def later_generation_jobs(self, scope: MissionScope, first: DispatchMapping) -> list[str]:
        """Instance IDs of any dispatch for the same assignment after the first generation."""

        found: list[str] = []
        with self.store.transaction() as tx:
            generation = first.attempt.generation + 1
            while mapping := tx.dispatch(scope, first.attempt.assignment_id, generation):
                found.append(mapping.attempt.instance_id)
                generation += 1
        return found

    def evaluate(self) -> None:
        acc = self.a
        bound = self.k.uid(TARGET_NS, "target") == self.target_uid
        dump = self.k.target("dump")
        expectations = [
            evaluator.Expectation(
                label, m["kind"], acc.org, acc.products[m["kind"]], m["mission_id"]
            )
            for label, m in acc.missions.items()
            if label in ("shop", "booking")
        ]
        verdicts = evaluator.judge(dump, expectations)
        claims = evaluator.platform_claims(acc.reader_url, expectations)
        self.report["evaluation"] = {
            "target_pod_uid_unchanged": bound,
            "target_records": {k: len(v) for k, v in dump.items()},
            "target": verdicts,
            "platform_claims": claims,
            "consistent": evaluator.consistent(verdicts, claims),
        }
        self.checks.add(
            "jobs_target_bound",
            "Target records were captured from the same target pod UID as at staging",
            bound,
        )
        self.checks.add(
            "jobs_effects_once",
            "Each mission's business action exactly once in target records, no resubmission",
            bound and all(v["effect_once"] and v["no_resubmission"] for v in verdicts.values()),
            {k: [v["business_effects"], v["business_submissions"]] for k, v in verdicts.items()},
        )
        self.checks.add(
            "jobs_one_completion",
            "One completion per mission; every work hold released",
            all(c["completions"] == 1 and c["active_reservations"] == 0 for c in claims.values()),
            {k: [c["completions"], c["active_reservations"]] for k, c in claims.items()},
        )
        self.checks.add(
            "jobs_business_verdict",
            "The evaluator found the seeded r7 checkout defect from target records only",
            verdicts["shop"]["defects"] == ["incorrect-total"]
            and verdicts["booking"]["defects"] == [],
            {k: v["defects"] for k, v in verdicts.items()},
        )
        jobs = self.jobs(f"{LABEL_RUN}={self.k.run_label}")
        self.report["jobs"] = {
            "count": len(jobs),
            "failed": sum(1 for j in jobs if j.get("status", {}).get("failed")),
            "succeeded": sum(1 for j in jobs if j.get("status", {}).get("succeeded")),
        }

    # -- V007 ---------------------------------------------------------------------------------

    def provisioning(self) -> None:
        acc = self.a
        if self.driver is not None:
            self.driver.halt.set()
            self.driver.join(30)
        targets = PausableTargets(self.trial)
        env_settings = EnvironmentSettings(
            readiness_timeout=timedelta(seconds=120),
            max_lease=timedelta(seconds=40),
            cleanup_window=timedelta(seconds=15),
            orphan_retry=timedelta(seconds=3),
            writer_timeout=timedelta(seconds=5),
            writer_recheck=timedelta(seconds=2),
        )
        owned = KubectlInventory(self.trial.api("default"), self.k.run_label)
        service = EnvironmentService(
            PostgresEnvironmentStore(acc.runtime_url), targets, owned, self.admission, env_settings
        )
        missions: dict[str, UUID] = {}
        for kind in ("shop", "booking"):
            status, created = acc.create(f"v007_{kind}", kind, f"v007-{kind}", f"V007 {kind}")
            assert status == 201, created
            missions[kind] = UUID(acc.missions[f"v007_{kind}"]["mission_id"])

        def acquire(kind: str, key: str) -> EnvironmentLease:
            targets.kind[acc.envs[kind]] = kind
            return service.acquire(
                self.org,
                self.products[kind],
                missions[kind],
                UUID(acc.envs[kind]),
                key,
                "acceptance",
                timedelta(seconds=35),
                SLOT,
            )

        observed: dict[str, Any] = {}
        for kind in ("shop", "booking"):
            product = self.products[kind]
            scope = MissionScope(acc.org, acc.products[kind])
            lease = acquire(kind, f"{kind}-healthy")
            current = service.provision(self.org, product, lease.lease_id)
            while current.state is LeaseState.PROVISIONING:
                self.guard.pause(3)
                current = service.check_readiness(self.org, product, lease.lease_id)
            ready = current.state is LeaseState.READY and current.fingerprint is not None
            released = service.release(
                self.org, product, lease.lease_id, lease.generation, "acceptance"
            )
            end = time.monotonic() + 90
            while released.state is LeaseState.ORPHANED and time.monotonic() < end:
                self.guard.pause(3)
                swept = [x for x in service.sweep() if x.lease_id == lease.lease_id]
                released = swept[0] if swept else released
            observed[kind] = {
                "ready": ready,
                "final": released.state.value,
                "remaining": len(owned.owned(service.identity(scope, released))),
            }
        self.checks.add(
            "v007_provision_release",
            "Both targets provisioned to observed readiness, then released after a fresh"
            " inventory showed nothing left",
            all(
                v["ready"] and v["final"] == "released" and v["remaining"] == 0
                for v in observed.values()
            ),
            observed,
        )
        self.paused_writer(service, targets, owned, acquire)
        holds = self._count(
            "SELECT count(*) FROM reservations WHERE purpose = 'cleanup' AND status = 'active'"
        )
        self.checks.add(
            "v007_cleanup_holds_returned",
            "No cleanup hold remains active at the end",
            holds == 0,
            {"active_cleanup_holds": holds},
        )

    def paused_writer(
        self,
        service: EnvironmentService,
        targets: PausableTargets,
        owned: KubectlInventory,
        acquire: Callable[[str, str], EnvironmentLease],
    ) -> None:
        acc = self.a
        booking = self.products["booking"]
        scope = MissionScope(acc.org, acc.products["booking"])
        lease = acquire("booking", "paused-writer")
        targets.pause_next.set()
        outcome: dict[str, Any] = {}

        def write() -> None:
            try:
                outcome["final"] = service.provision(self.org, booking, lease.lease_id).state.value
            except Exception as error:  # noqa: BLE001 - the writer's own result, recorded.
                outcome["final"] = type(error).__name__

        writer = threading.Thread(target=write, daemon=True)
        writer.start()
        self.wait(targets.paused.is_set, 60, "writer paused")
        self.guard.pause(9)  # Past the 5 s writer deadline and the 2 s recheck.
        released = service.release(
            self.org, booking, lease.lease_id, lease.generation, "acceptance"
        )
        swept = [x for x in service.sweep() if x.lease_id == lease.lease_id]
        remaining = owned.owned(service.identity(scope, released))
        hold = self._hold(lease.cleanup_reservation_id)
        current = _lease(service, scope, lease.lease_id)
        self.checks.add(
            "v007_paused_writer_orphan",
            "A writer paused past its deadline keeps the lease orphaned with its cleanup hold;"
            " release and sweep do not release it",
            released.state is LeaseState.ORPHANED
            and current is not None
            and current.state is LeaseState.ORPHANED
            and current.writer is not None
            and bool(remaining)
            and hold == "active",
            {
                "release": released.state.value,
                "after_sweep": None if current is None else current.state.value,
                "swept": len(swept),
                "writer_open": None if current is None else current.writer is not None,
                "remaining": len(remaining),
                "hold": hold,
            },
        )
        expires = self._hold_expiry(lease.cleanup_reservation_id)
        self.wait(lambda: datetime.now(UTC) > expires, 180, "cleanup hold expiry", 3)
        self.admission.expire()
        lapsed = self._hold(lease.cleanup_reservation_id)
        service.sweep()
        reports = [r for r in service.orphans(self.org, booking) if r.lease_id == lease.lease_id]
        self.checks.add(
            "v007_orphan_after_hold_lapse",
            "After the funding hold lapses the orphan stays visible with owner, remaining"
            " resources and a retry time",
            lapsed == "released" and len(reports) == 1 and bool(reports[0].remaining),
            {
                "hold": lapsed,
                "orphans": [
                    {"owner": r.owner, "remaining": len(r.remaining), "attempts": r.attempts}
                    for r in reports
                ],
            },
        )
        targets.resume.set()
        writer.join(180)

        def released_now() -> EnvironmentLease | None:
            service.sweep()
            now = _lease(service, scope, lease.lease_id)
            return now if now is not None and now.state is LeaseState.RELEASED else None

        final = self.wait(released_now, 150, "release after writer return", 3)
        after = owned.owned(service.identity(scope, final))
        self.checks.add(
            "v007_release_after_writer_return",
            "Only after the writer returned and a fresh inventory was empty did the lease release",
            final.state is LeaseState.RELEASED and not after,
            {
                "final": final.state.value,
                "remaining_after": len(after),
                "writer_result": outcome.get("final"),
            },
        )

    def _count(self, query: LiteralString) -> int:
        with psycopg.connect(self.a.reader_url) as conn:
            row = conn.execute(query).fetchone()
        return 0 if row is None else int(row[0])

    def _hold(self, reservation_id: str | None) -> str | None:
        with psycopg.connect(self.a.reader_url) as conn:
            row = conn.execute(
                "SELECT status FROM reservations WHERE reservation_id = %s", (reservation_id,)
            ).fetchone()
        return None if row is None else str(row[0])

    def _hold_expiry(self, reservation_id: str | None) -> datetime:
        with psycopg.connect(self.a.reader_url) as conn:
            row = conn.execute(
                "SELECT expires_at FROM reservations WHERE reservation_id = %s", (reservation_id,)
            ).fetchone()
        assert row is not None and isinstance(row[0], datetime)
        return row[0]


def _str(value: object) -> str | None:
    return None if value is None else str(getattr(value, "value", value))


def _report(report: RecoveryReport) -> dict[str, Any]:
    return {
        "result": _str(report.result),
        "proof": _str(report.proof),
        "decision": _str(report.decision),
        "generation": report.generation,
    }


def _lease(
    service: EnvironmentService, scope: MissionScope, lease_id: str
) -> EnvironmentLease | None:
    with service.store.transaction() as tx:
        return tx.lease(scope, lease_id, lock=False)


def adopt_partial_node(cluster: OwnedCluster) -> str:
    """If creation stopped after the node started, find it by this run's kind label.

    It is adopted only when exactly one container carries the label and inspection shows
    it attached to exactly the network recorded at creation (``safety.adoptable``).
    Replacements are never adopted. Teardown still verifies the node before deleting it.
    Returns what happened, for evidence; inspection errors are reported, not raised.
    """

    if cluster.node_id is not None:
        return "recorded at creation"
    if cluster.network_id is None:
        return "no owned network"
    ids = bounds.run(
        [
            cluster.podman,
            "ps",
            "-a",
            "--no-trunc",
            "--filter",
            f"label=io.x-k8s.kind.cluster={cluster.name}",
            "--format",
            "{{.ID}}",
        ],
        cluster.env,
    ).split()
    if not ids:
        return "no node"
    if len(ids) != 1:
        return "several labelled containers; none adopted"
    info = json.loads(bounds.run([cluster.podman, "inspect", ids[0]], cluster.env))[0]
    if not safety.adoptable(info, cluster.name, cluster.network_id):
        return "labelled container is not on the recorded network; not adopted"
    cluster.node_id = ids[0]
    return "adopted after verification"


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--postgres-bin", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    args = parser.parse_args()
    guard = Guard(BOUNDS)
    if guard.start_free < BOUNDS.start_floor:
        print("refusing: host free space below the start floor")
        return 2
    cluster = OwnedCluster()
    env = cluster.env

    def version(*command: str) -> str:
        return bounds.run(list(command), env).strip()

    before = inventory(cluster.podman, env)
    report: dict[str, Any] = {
        "date": datetime.now(UTC).date().isoformat(),
        "source": {
            "head": version("git", "rev-parse", "HEAD"),
            "product_tree": version("git", "rev-parse", "HEAD:apps"),
            "uncommitted_product_changes": version("git", "status", "--porcelain", "--", "apps")
            != "",
        },
        "versions": {
            "kind": version("kind", "version"),
            "kubectl": version("kubectl", "version", "--client"),
            "podman": version(cluster.podman, "version", "--format", "{{.Client.Version}}"),
            "node_image": "kindest/node:v1.37.0",
        },
        "bounds": {
            "start_floor_gib": 17,
            "stop_floor_gib": 13,
            "host_growth_gib": 3,
            "guest_growth_gib": 3,
            "minutes": 30,
        },
        "lease_s": LEASE_S,
        "short_lease_s": SHORT_LEASE_S,
    }

    def interrupted(signum: int, frame: object) -> None:
        raise KeyboardInterrupt(f"signal {signum}")

    signal.signal(signal.SIGTERM, interrupted)
    interruptible_staging(guard)
    guard.start()
    guest: GuestGuard | None = None
    run = ClusterAcceptance(args, cluster, guard)
    error = None
    STAGING.set()
    try:
        guest = GuestGuard(cluster, guard)
        guest.start()
        cluster.create()
        STAGING.clear()
        run.stage()
        run.network_policy()
        run.platform()
        run.explicit_shop()
        run.booking_while_busy()
        run.pod_loss_and_recovery()
        run.no_intent_control()
        run.evaluate()
        run.provisioning()
    except (Exception, KeyboardInterrupt) as failure:  # noqa: BLE001 - teardown always runs.
        error = f"{type(failure).__name__}: {failure}"[:300]
        print("ERROR", error, flush=True)
        traceback.print_exc()
    finally:
        STAGING.clear()
        received: list[int] = []
        with safety.deferred_signals(received):
            failures = safety.run_phases(teardown_phases(run, cluster, guest, guard), report)
        report["teardown_failures"] = failures
        report["signals_during_teardown"] = len(received)
        try:
            report["inventory"] = compare(before, inventory(cluster.podman, env))
        except Exception as failure:  # noqa: BLE001 - recorded as unverified.
            failures["inventory"] = type(failure).__name__
    report.update(run.report)
    report["error"] = error
    report["checks"] = run.checks.items
    found = verdict.problems(
        run.checks.items,
        verdict.REQUIRED_CLUSTER,
        error,
        verdict.cluster_conditions(report, failures),
    )
    report["summary"] = {
        "passed": sum(c["passed"] for c in run.checks.items),
        "failed": [c["id"] for c in run.checks.items if not c["passed"]],
        "problems": found,
    }
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.evidence.write_text(json.dumps(report, indent=2, sort_keys=True, default=str) + "\n")
    print(json.dumps(report["summary"]), flush=True)
    return verdict.exit_code(found)


def teardown_phases(
    run: "ClusterAcceptance", cluster: OwnedCluster, guest: GuestGuard | None, guard: Guard
) -> list[tuple[str, Callable[[], Any]]]:
    """Every cleanup step, in order; each runs even if an earlier one failed."""

    def driver() -> list[str] | None:
        if run.driver is None:
            return []
        run.driver.halt.set()
        run.driver.join(30)
        if run.driver.is_alive():
            raise RuntimeError("driver did not stop")
        return run.driver.errors[:20]

    def platform() -> dict[str, Any] | None:
        return None if run.acc is None else run.acc.teardown()

    def guest_report() -> dict[str, Any] | None:
        if guest is None:
            return None
        guest.halt.set()
        return guest.report()

    def guard_report() -> dict[str, object]:
        guard.halt.set()
        return guard.report()

    return [
        ("node_adoption", lambda: adopt_partial_node(cluster)),
        ("driver_errors", driver),
        ("platform_teardown", platform),
        ("teardown", cluster.teardown),
        ("guest", guest_report),
        ("guard", guard_report),
    ]


if __name__ == "__main__":
    sys.exit(main())
