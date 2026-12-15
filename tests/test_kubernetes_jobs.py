"""Kubernetes Jobs engine adapter (#49): manifests, state mapping and the product path.

``FakeCluster`` is an in-memory stand-in for the Job API, a scheduler with a per
namespace limit on running pods, and a kubelet that runs ``AttemptExecutor`` with the
attempt from the pod environment. It establishes the adapter's contract with the
relay, admission and reconciliation only. It is not Kubernetes: live behaviour is
recorded separately in ``experiments/v003-jobs``.
"""

import json
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, override
from uuid import UUID, uuid4

import pytest
from passish_api.adapters.inprocess_workflow import Journal
from passish_api.adapters.kubernetes_jobs import (
    ATTEMPT_ENV,
    ENGINE_NAME,
    LABEL_INSTANCE,
    LABEL_LEASE,
    LABEL_QUEUE,
    LABEL_RUN,
    AlreadyExists,
    ApiUnavailable,
    JobProfile,
    KubectlInventory,
    KubernetesJobEngine,
    job_manifest,
)
from passish_api.application.admission import CallbackResult, Lease
from passish_api.application.environment import ResourceIdentity
from passish_api.application.recovery import Decision
from passish_api.application.runtime import (
    DispatchState,
    EngineStatus,
    EngineUnavailable,
    RelaySettings,
    RuntimeRelay,
    Submission,
    WorkflowDelivery,
)
from passish_api.domain.assignment import AssignmentStatus, Proof
from passish_api.domain.mission import MissionScope, MissionState

from tests.postgres_support import Database
from tests.test_recovery_postgres import (
    RecoverableTarget,
    Recovery,
    held,
    releases,
)
from tests.test_runtime_postgres import World, _request, cancel, start
from tests.test_runtime_postgres import database as database  # noqa: F401 - fixture
from tests.test_runtime_postgres import target_url as target_url  # noqa: F401 - fixture

S = MissionState
T0 = datetime(2026, 12, 15, 9, 0, tzinfo=UTC)
IMAGE = "registry.example/passish-worker@sha256:" + "c" * 64
PROFILE = JobProfile("passish-jobs", "run-a1", IMAGE, ("passish-attempt",))


# -- fake cluster --------------------------------------------------------------------------------


class FakeCluster:
    def __init__(self, running_limit: int = 10) -> None:
        self.jobs: dict[str, dict[str, Any]] = {}
        self.pod: dict[str, dict[str, Any]] = {}
        # Pods someone else labelled with a Job's name; they share the selector only.
        self.decoys: dict[str, list[dict[str, Any]]] = {}
        self.extra: list[str] = []  # Objects found by the label inventory only.
        self.running_limit = running_limit
        self.creates = 0
        self.deletes: list[tuple[str, str]] = []
        self.down = False
        self.lose_create_response = False

    def _api(self) -> None:
        if self.down:
            raise ApiUnavailable("down")

    # KubernetesApi

    def create(self, manifest: Mapping[str, Any]) -> None:
        self._api()
        name = manifest["metadata"]["name"]
        if name in self.jobs:
            raise AlreadyExists(name)
        self.creates += 1
        job = json.loads(json.dumps(manifest))
        job["metadata"]["uid"] = str(uuid4())
        job["status"] = {}
        self.jobs[name] = job
        if self.lose_create_response:
            self.lose_create_response = False
            raise ApiUnavailable("response lost")

    def job(self, name: str) -> dict[str, Any] | None:
        self._api()
        return self.jobs.get(name)

    def pods(self, job_name: str) -> list[dict[str, Any]]:
        self._api()
        owned = [self.pod[job_name]] if job_name in self.pod else []
        return [*self.decoys.get(job_name, []), *owned]

    def delete_job(self, name: str, uid: str) -> None:
        self._api()
        job = self.jobs.get(name)
        if job is None:
            return
        if job["metadata"]["uid"] != uid:
            raise ApiUnavailable("precondition failed")
        self.deletes.append((name, uid))
        del self.jobs[name]
        self.pod.pop(name, None)

    def labelled(self, kinds: Sequence[str], selector: str) -> list[str]:
        self._api()
        wanted = dict(term.split("=") for term in selector.split(","))
        found = [
            f"Job/{job['metadata']['namespace']}/{name}"
            for name, job in self.jobs.items()
            if wanted.items() <= job["metadata"]["labels"].items()
        ]
        extra = [ref for ref in self.extra if ref.endswith(wanted[LABEL_LEASE])]
        return sorted(found + (extra if len(wanted) == 1 else []))

    # scheduler and kubelet

    def schedule(self) -> None:
        """Create pods for runnable Jobs; start them while the running limit allows."""

        running = sum(1 for p in self.pod.values() if p["status"]["phase"] == "Running")
        for name, job in self.jobs.items():
            if job["spec"]["suspend"] or _done(job):
                continue
            owner = {"kind": "Job", "uid": job["metadata"]["uid"], "controller": True}
            pod = self.pod.setdefault(
                name,
                {
                    "metadata": {"ownerReferences": [owner]},
                    "status": {"phase": "Pending", "containerStatuses": []},
                },
            )
            if pod["status"]["phase"] == "Pending" and running < self.running_limit:
                pod["status"] = {
                    "phase": "Running",
                    "containerStatuses": [{"state": {"running": {}}}],
                }
                job["status"]["active"] = 1
                running += 1

    def run(
        self, execute: Callable[[Any], dict[str, Any]], lose_after: frozenset[str] = frozenset()
    ) -> int:
        """Run every running pod once; ``lose_after`` pods die before reporting."""

        ran = 0
        for name, pod in list(self.pod.items()):
            if pod["status"]["phase"] != "Running":
                continue
            job = self.jobs[name]
            env = job["spec"]["template"]["spec"]["containers"][0]["env"]
            payload = json.loads(next(e["value"] for e in env if e["name"] == ATTEMPT_ENV))
            result = execute(payload)
            ran += 1
            job["status"]["active"] = 0
            if name in lose_after:
                pod["status"] = {"phase": "Failed", "containerStatuses": []}
                job["status"]["conditions"] = [{"type": "Failed", "status": "True"}]
                continue
            pod["status"] = {
                "phase": "Succeeded",
                "containerStatuses": [
                    {"state": {"terminated": {"exitCode": 0, "message": json.dumps(result)}}}
                ],
            }
            job["status"]["conditions"] = [{"type": "Complete", "status": "True"}]
        return ran


def _done(job: dict[str, Any]) -> bool:
    return any(c["status"] == "True" for c in job["status"].get("conditions", []))


def attempt_doc(deadline: datetime = T0 + timedelta(minutes=5)) -> dict[str, Any]:
    return {"schema_version": 1, "deadline": deadline.isoformat().replace("+00:00", "Z")}


# -- manifest and engine contract -------------------------------------------------------------


def test_manifest_is_least_privilege_non_retrying_and_digest_pinned():
    job = job_manifest(PROFILE, "passish-" + "0" * 40, attempt_doc(), T0 + timedelta(minutes=5), T0)
    spec = job["spec"]
    pod = spec["template"]["spec"]
    container = pod["containers"][0]
    assert spec["backoffLimit"] == 0 and spec["suspend"] is False
    assert spec["activeDeadlineSeconds"] == 300 and spec["ttlSecondsAfterFinished"] == 600
    assert pod["restartPolicy"] == "Never" and pod["automountServiceAccountToken"] is False
    assert pod["securityContext"]["runAsNonRoot"] is True
    assert container["securityContext"] == {
        "allowPrivilegeEscalation": False,
        "readOnlyRootFilesystem": True,
        "capabilities": {"drop": ["ALL"]},
    }
    assert container["resources"]["limits"] == {"cpu": "100m", "memory": "64Mi"}
    labels = job["metadata"]["labels"]
    assert labels[LABEL_RUN] == "run-a1" and LABEL_QUEUE not in labels
    assert job["spec"]["template"]["metadata"]["labels"][LABEL_INSTANCE] == labels[LABEL_INSTANCE]
    with pytest.raises(ValueError):
        JobProfile("ns", "run", "registry.example/worker:latest", ("x",))
    with pytest.raises(ValueError):
        JobProfile("Bad_NS", "run", IMAGE, ("x",))
    assert JobProfile("ns", "run", "sha256:" + "d" * 64, ("x",)).image.startswith("sha256:")


def test_kueue_profile_creates_a_suspended_queued_job():
    queued = JobProfile("passish-jobs", "run-a1", IMAGE, ("x",), queue_name="passish-local")
    job = job_manifest(queued, "passish-" + "1" * 40, attempt_doc(), T0 + timedelta(minutes=1), T0)
    assert job["spec"]["suspend"] is True
    assert job["metadata"]["labels"][LABEL_QUEUE] == "passish-local"


def test_state_mapping_and_result_from_the_termination_message():
    cluster = FakeCluster(running_limit=0)
    engine = KubernetesJobEngine(cluster, PROFILE, lambda: T0)
    name = "passish-" + "2" * 40
    assert engine.state(name) is None
    engine.start(name, attempt_doc())
    cluster.schedule()
    state = engine.state(name)
    assert state is not None and state.status is EngineStatus.PENDING
    cluster.running_limit = 1
    cluster.schedule()
    state = engine.state(name)
    assert state is not None and state.status is EngineStatus.RUNNING
    cluster.run(lambda payload: {"echo": payload["schema_version"]})
    state = engine.state(name)
    assert state is not None and (state.status, state.output) == (
        EngineStatus.COMPLETED,
        {"echo": 1},
    )
    cluster.jobs[name]["metadata"]["deletionTimestamp"] = "2026-12-15T09:00:00Z"
    state = engine.state(name)
    assert state is not None and state.status is EngineStatus.TERMINATED
    cluster.down = True
    with pytest.raises(EngineUnavailable):
        engine.state(name)


def test_duplicate_start_is_one_job_and_a_foreign_name_is_never_adopted():
    cluster = FakeCluster()
    engine = KubernetesJobEngine(cluster, PROFILE, lambda: T0)
    name = "passish-" + "3" * 40
    engine.start(name, attempt_doc())
    engine.start(name, attempt_doc())
    assert cluster.creates == 1 and len(cluster.jobs) == 1
    other = KubernetesJobEngine(
        cluster, JobProfile("passish-jobs", "run-b2", IMAGE, ("x",)), lambda: T0
    )
    with pytest.raises(EngineUnavailable):
        other.start(name, attempt_doc())  # Same name, different run: not ours.
    with pytest.raises(EngineUnavailable):
        other.state(name)
    other.request_stop(name)
    assert cluster.deletes == []
    cluster.lose_create_response = True
    with pytest.raises(EngineUnavailable):
        engine.start("passish-" + "4" * 40, attempt_doc())


def test_stop_deletes_only_a_job_whose_containers_never_started():
    cluster = FakeCluster(running_limit=0)
    engine = KubernetesJobEngine(cluster, PROFILE, lambda: T0)
    pending, running = "passish-" + "5" * 40, "passish-" + "6" * 40
    engine.start(running, attempt_doc())
    cluster.running_limit = 1
    cluster.schedule()
    engine.start(pending, attempt_doc())
    cluster.schedule()
    uid = cluster.jobs[pending]["metadata"]["uid"]
    engine.request_stop(running)
    engine.request_stop(pending)
    assert cluster.deletes == [(pending, uid)]
    assert running in cluster.jobs and engine.state(pending) is None


def test_inventory_fails_closed_on_copied_labels_without_revealing_names():
    cluster = FakeCluster()
    lease = str(uuid4())
    manifest = job_manifest(PROFILE, "passish-" + "7" * 40, attempt_doc(), T0, T0)
    manifest["metadata"]["labels"][LABEL_LEASE] = lease
    cluster.create(manifest)
    cluster.extra.append(f"ConfigMap/target-a/seed-{lease}")
    foreign = job_manifest(PROFILE, "passish-" + "8" * 40, attempt_doc(), T0, T0)
    foreign["metadata"]["labels"] = {LABEL_LEASE: lease}  # Copies one label only.
    # The extra ConfigMap also lacks the managed-by and run labels.
    cluster.create(foreign)
    identity = ResourceIdentity(MissionScope(str(uuid4()), str(uuid4())), "env", lease, 1)
    inventory = KubectlInventory(cluster, "run-a1")
    # Copies still block release, but only as an opaque count: names are withheld.
    assert inventory.owned(identity) == frozenset(
        {f"Job/passish-jobs/passish-{'7' * 40}", "unmanaged:2"}
    )


# -- product path: relay, admission, holds and reconciliation over Jobs ---------------------------


class JobsRuntime(Recovery):
    """The #45/#46 runtime with the Jobs engine as the only engine."""

    def __init__(self, world: World, target: RecoverableTarget, cluster: FakeCluster) -> None:
        self.cluster = cluster
        self.world = world
        self.target = target
        self.journal = Journal()
        self.engines = {ENGINE_NAME: KubernetesJobEngine(cluster, PROFILE, world.clock)}
        self.restart(ENGINE_NAME)

    @override
    def restart(self, default: str, crash: Any = None) -> "JobsRuntime":
        super().restart(default, crash)
        return self

    def kubelet(self, lose_after: frozenset[str] = frozenset()) -> int:
        self.cluster.schedule()
        return self.cluster.run(self.executor.execute, lose_after)

    @override
    def drive(self, rounds: int = 6, worker: str = "both") -> list[Lease]:
        leases: list[Lease] = []
        for _ in range(rounds):
            self.relay.consume_outbox()
            leases += self.claim_all(worker)
            self.relay.tick()
            self.kubelet()
            self.relay.observe()
        return leases

    def to_order_jobs(self, product: UUID, key: str) -> Lease:
        """Run the seed Job, then claim and deliver the order Job without running it."""

        world = self.world
        worker = self.worker_for(product)
        organization = world.org_of(product)
        if product == world.shop2:
            world.queue(world.admit(world.shop2, key, world.work(world.shop2), fresh=True))
        else:
            start(world, product, key)
        self.relay.consume_outbox()
        (seed,) = self.claim_all(worker, organization)
        self.relay.tick()
        limit = self.cluster.running_limit
        self.cluster.running_limit = 10
        self.kubelet()
        self.cluster.running_limit = limit
        self.relay.observe()
        assert world.assignment(seed).status is AssignmentStatus.COMPLETED
        (order,) = self.claim_all(worker, organization)
        self.relay.tick()
        return order


@pytest.fixture
def jobs(database: Database, target_url: str) -> JobsRuntime:  # noqa: F811
    world = World(database)
    return JobsRuntime(
        world, RecoverableTarget(target_url, {world.shop, world.shop2}), FakeCluster()
    )


def test_jobs_settle_each_generation_once_with_one_effect(jobs: JobsRuntime):
    world = jobs.world
    queued = start(world, world.shop, "jobs-slice")
    leases = jobs.drive()
    assert [lease.operation_key.rsplit(":", 1)[1] for lease in leases] == ["seed", "order"]
    assert world.mission(queued).state is S.EVALUATING
    assert jobs.cluster.creates == 2
    for lease in leases:
        mapping = jobs.mapping(lease)
        assert (mapping.state, mapping.callback) == (DispatchState.SETTLED, CallbackResult.ACCEPTED)
        assert mapping.attempt.instance_id in jobs.cluster.jobs
        assert jobs.target.count("submissions", lease.operation_key) == 1
        assert jobs.target.count("effects", lease.operation_key) == 1
    assert held(world, world.shop) == 0


def test_duplicate_delivery_and_lost_create_response_start_one_job(jobs: JobsRuntime):
    world = jobs.world
    start(world, world.shop, "jobs-duplicate")
    jobs.relay.consume_outbox()
    (seed,) = jobs.claim_all("shop")
    jobs.cluster.lose_create_response = True
    jobs.relay.tick()  # The Job was created but the answer was lost: unknown.
    assert jobs.mapping(seed).state is DispatchState.INTENDED
    world.clock.advance(seconds=31)  # Past the send window.
    attempt = jobs.mapping(seed).attempt
    assert jobs.delivery.deliver(_request(attempt)) is True  # Found, never created twice.
    assert jobs.delivery.deliver(_request(attempt)) is True
    assert jobs.cluster.creates == 1
    jobs.kubelet()
    jobs.relay.observe()
    assert world.assignment(seed).status is AssignmentStatus.COMPLETED
    assert jobs.target.count("submissions", seed.operation_key) == 1


def test_quota_exhaustion_then_pending_cancellation_never_submits(jobs: JobsRuntime):
    world = jobs.world
    jobs.cluster.running_limit = 0  # Cluster capacity exhausted: pods stay Pending.
    queued = start(world, world.shop, "jobs-pending-cancel")
    jobs.relay.consume_outbox()
    (seed,) = jobs.claim_all("shop")
    jobs.relay.tick()
    jobs.cluster.schedule()
    state = jobs.engines[ENGINE_NAME].state(jobs.mapping(seed).attempt.instance_id)
    assert state is not None and state.status is EngineStatus.PENDING
    cancel(world, queued)
    jobs.relay.tick()  # Stop forwarded: an unstarted Job is deleted by UID.
    assert len(jobs.cluster.deletes) == 1 and jobs.cluster.jobs == {}
    jobs.cluster.running_limit = 10
    assert jobs.kubelet() == 0
    world.clock.advance(minutes=3)
    for _ in range(3):
        jobs.relay.tick()
    assert jobs.target.count("submissions", seed.operation_key) == 0
    assert world.assignment(seed).status in (AssignmentStatus.CANCELLED, AssignmentStatus.UNCERTAIN)
    if world.assignment(seed).status is AssignmentStatus.UNCERTAIN:
        assert jobs.reconcile(seed).decision is Decision.CANCELLED
    assert world.assignment(seed).status is AssignmentStatus.CANCELLED
    assert jobs.target.count("submissions") == 0
    assert held(world, world.shop) == 0 and releases(world, seed) == 1


def test_pod_lost_after_commit_is_reconciled_from_the_target_once(jobs: JobsRuntime):
    world = jobs.world
    lease = jobs.to_order_jobs(world.booking, "jobs-lost-pod")
    instance = jobs.mapping(lease).attempt.instance_id
    jobs.cluster.schedule()
    jobs.cluster.run(jobs.executor.execute, frozenset({instance}))  # Commits, then the pod is lost.
    jobs.relay.observe()  # Failed Job: effect unknown, never a Kubernetes retry.
    assert world.assignment(lease).status is AssignmentStatus.UNCERTAIN
    assert jobs.cluster.creates == 2  # No replacement pod or Job for this generation.
    jobs.restart(ENGINE_NAME)  # Application restart before reconciliation.
    assert jobs.reconcile(lease).decision is Decision.COMPLETED
    assert jobs.target.count("submissions", lease.operation_key) == 1
    assert jobs.target.count("effects", lease.operation_key) == 1
    assert world.mission(lease).state is S.EVALUATING


def test_a_stale_generation_pod_starting_late_is_fenced(jobs: JobsRuntime):
    world = jobs.world
    jobs.cluster.running_limit = 0
    lease = jobs.to_order_jobs(world.shop, "jobs-stale")
    world.clock.advance(minutes=3)  # Lease expires while the pod waits for capacity.
    jobs.relay.tick()
    assert world.assignment(lease).status is AssignmentStatus.UNCERTAIN
    report = jobs.reconcile(lease)  # Only the target's fence proves the pod harmless.
    assert (report.decision, report.proof) == (Decision.RETRY, Proof.TARGET_FENCED)
    jobs.cluster.running_limit = 10
    jobs.kubelet()  # The stale pod finally starts and is fenced before submitting.
    assert jobs.target.count("submissions", lease.operation_key) == 0
    jobs.drive(rounds=3, worker="shop")
    assert jobs.target.count("submissions", lease.operation_key) == 1
    assert jobs.target.generations("submissions", lease.operation_key) == [2]


def test_a_waiting_booking_pod_without_a_fence_keeps_the_work_blocked(jobs: JobsRuntime):
    """#73: a Job need not record an intent, so its absence proves nothing."""

    world = jobs.world
    jobs.cluster.running_limit = 0
    lease = jobs.to_order_jobs(world.booking, "jobs-stale-booking")
    world.clock.advance(minutes=3)
    jobs.relay.tick()
    report = jobs.reconcile(lease)
    assert (report.decision, report.proof) == (Decision.BLOCKED, Proof.NONE)
    assert jobs.mapping(lease).submission is Submission.EXTERNAL
    assert held(world, world.booking) == 1 and releases(world, lease) == 0
    jobs.drive(rounds=2, worker="booking")
    assert world.assignment(lease).generation == 1 and jobs.cluster.creates == 2


def test_equal_work_in_another_organization_gets_its_own_job(jobs: JobsRuntime):
    world = jobs.world
    mine = jobs.to_order_jobs(world.shop, "same-key")
    theirs = jobs.to_order_jobs(world.shop2, "same-key")
    first, second = (jobs.mapping(lease).attempt.instance_id for lease in (mine, theirs))
    assert first != second and {first, second} <= set(jobs.cluster.jobs)
    jobs.kubelet()
    jobs.relay.observe()
    for lease in (mine, theirs):
        assert world.assignment(lease).status is AssignmentStatus.COMPLETED
        assert jobs.target.count("effects", lease.operation_key) == 1


def test_relay_without_the_jobs_engine_never_switches_in_flight_work(jobs: JobsRuntime):
    world = jobs.world
    start(world, world.shop, "jobs-pinned")
    jobs.relay.consume_outbox()
    (seed,) = jobs.claim_all("shop")
    jobs.relay.tick()
    other = WorkflowDelivery(jobs.store, {"other": jobs.engines[ENGINE_NAME]}, "other", world.clock)
    relay = RuntimeRelay(jobs.service, jobs.store, other, RelaySettings(), world.clock)
    assert relay.observe() == 0
    assert jobs.mapping(seed).attempt.engine == ENGINE_NAME


def decoy(name: str, phase: str, message: dict[str, bool] | None = None) -> dict[str, Any]:
    """A pod that copies the Job's name label but is not controlled by that Job."""

    statuses = []
    if message is not None:
        statuses = [{"state": {"terminated": {"message": json.dumps(message)}}}]
    return {
        "metadata": {
            "labels": {"job-name": name},
            "ownerReferences": [{"kind": "Job", "uid": "another-uid", "controller": True}],
        },
        "status": {"phase": phase, "containerStatuses": statuses},
    }


def test_a_pod_copying_the_job_name_label_cannot_supply_the_result():
    cluster = FakeCluster()
    engine = KubernetesJobEngine(cluster, PROFILE, lambda: T0)
    name = "passish-" + "9" * 40
    engine.start(name, attempt_doc())
    cluster.decoys[name] = [decoy(name, "Succeeded", {"forged": True})]
    cluster.schedule()
    cluster.run(lambda payload: {"echo": payload["schema_version"]})
    state = engine.state(name)
    assert state is not None and (state.status, state.output) == (
        EngineStatus.COMPLETED,
        {"echo": 1},
    )


def test_a_pod_copying_the_job_name_label_cannot_block_a_pending_stop():
    cluster = FakeCluster(running_limit=0)
    engine = KubernetesJobEngine(cluster, PROFILE, lambda: T0)
    name = "passish-" + "8" * 40
    engine.start(name, attempt_doc())
    cluster.schedule()
    cluster.decoys[name] = [decoy(name, "Running")]
    uid = cluster.jobs[name]["metadata"]["uid"]
    engine.request_stop(name)
    assert cluster.deletes == [(name, uid)]
