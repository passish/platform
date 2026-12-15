"""#73: Jobs that submit without ``AttemptExecutor`` and outlive their lease.

The #50 cluster control ``jobs_no_intent_duplicate_control`` paused a Job before it
submitted a booking. The lease expired, reconciliation found no effect and no
submission intent, accepted ``no_intent`` and retried. The first Job resumed and the
target recorded two bookings. A missing intent only proves safety when every
submission of the generation must record one first.

Here the fake cluster's pods are external writers: they submit straight to the
synthetic target, never through ``AttemptExecutor``, so no intent is recorded. A pod
"paused before submit" is simply a Running pod the kubelet has not run yet. Every
case counts submissions and effects in the target database, independently of
workflow, assignment and mission state, and reports holds, rounds and generations
from the platform database. Nothing here is Kubernetes: live behaviour stays with #50.
"""

import json
from pathlib import Path
from typing import Any, override
from uuid import UUID

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from passish_api import migrate
from passish_api.adapters.inprocess_workflow import InProcessEngine, Journal
from passish_api.adapters.kubernetes_jobs import ENGINE_NAME, KubernetesJobEngine
from passish_api.application.admission import DispatchRequest, Lease
from passish_api.application.recovery import Decision, Operation, TargetFinding
from passish_api.application.runtime import (
    AttemptResult,
    DispatchState,
    RelaySettings,
    RuntimeRelay,
    Submission,
    TargetUncertain,
    WorkflowDelivery,
    WorkflowEngine,
    decode_attempt,
    encode_result,
)
from passish_api.domain.assignment import AssignmentStatus, Outcome, Proof
from passish_api.domain.mission import MissionState
from sqlalchemy import create_engine, make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool

from tests.postgres_support import Database
from tests.test_kubernetes_jobs import PROFILE, FakeCluster, JobsRuntime
from tests.test_recovery_postgres import (
    RecoverableTarget,
    Recovery,
    held,
    intents,
    releases,
)
from tests.test_recovery_postgres import world as world  # noqa: F401 - fixture
from tests.test_runtime_postgres import PRIMARY, World, _request, cancel, start
from tests.test_runtime_postgres import database as database  # noqa: F401 - fixture
from tests.test_runtime_postgres import target_url as target_url  # noqa: F401 - fixture

S = MissionState


class FenceOverride(RecoverableTarget):
    """Reports ``fenced_through`` from ``fence`` when set: a stale or missing fence."""

    def __init__(self, url: str, fencing: set[UUID]) -> None:
        super().__init__(url, fencing)
        self.fence: Any = None

    @override
    def reconcile(self, operation: Operation) -> TargetFinding:
        found = super().reconcile(operation)
        if self.fence is None:
            return found
        return TargetFinding(found.result, self.fence(operation), found.detail)


class ExternalJobs(JobsRuntime):
    """Pods submit directly to the target; ``AttemptExecutor`` is never involved.

    A pod in ``held`` is paused: the kubelet skips it until ``resume``.
    """

    held: set[str]

    def __init__(self, world: World, target: FenceOverride, cluster: FakeCluster) -> None:
        self.fences = target
        super().__init__(world, target, cluster)

    @override
    def restart(self, default: str, crash: Any = None) -> "ExternalJobs":
        super().restart(default, crash)
        self.held = getattr(self, "held", set())
        return self

    def pod(self, payload: Any) -> dict[str, Any]:
        attempt = decode_attempt(payload)
        try:
            self.target.submit(attempt)
            outcome, detail = Outcome.SUCCEEDED, "submitted"
        except TargetUncertain:
            outcome, detail = Outcome.EFFECT_UNKNOWN, "refused"
        result = AttemptResult(
            attempt.instance_id, attempt.operation_key, attempt.generation, outcome, detail
        )
        return encode_result(result)

    @override
    def kubelet(self, lose_after: frozenset[str] = frozenset()) -> int:
        self.cluster.schedule()
        parked = {name: self.cluster.pod.pop(name) for name in self.held & set(self.cluster.pod)}
        try:
            return self.cluster.run(self.pod, lose_after)
        finally:
            self.cluster.pod.update(parked)

    def pause(self, lease: Lease) -> None:
        """The lease's pod starts and pauses before submitting."""

        instance = self.mapping(lease).attempt.instance_id
        self.held.add(instance)
        self.cluster.schedule()
        assert self.cluster.pod[instance]["status"]["phase"] == "Running"

    def paused(self, product: UUID, key: str) -> Lease:
        lease = self.to_order_jobs(product, key)
        self.pause(lease)
        return lease

    def outlive_lease(self, lease: Lease) -> None:
        self.world.clock.advance(minutes=3)
        self.relay.tick()
        assert self.world.assignment(lease).status is AssignmentStatus.UNCERTAIN

    def resume(self) -> None:
        """Every paused pod runs now, then the relay observes the Jobs."""

        self.held.clear()
        self.cluster.run(self.pod)
        self.relay.observe()


@pytest.fixture
def ext(database: Database, target_url: str) -> ExternalJobs:  # noqa: F811
    world = World(database)
    target = FenceOverride(target_url, {world.shop, world.shop2})
    return ExternalJobs(world, target, FakeCluster())


def rounds(world: World, lease: Lease) -> list[tuple[int, str | None, str | None]]:
    with psycopg.connect(world.database.admin_url) as conn:
        rows = conn.execute(
            "SELECT generation, proof, decision FROM recovery_rounds "
            "WHERE assignment_id = %s ORDER BY started_at, round_id",
            (UUID(lease.assignment_id),),
        ).fetchall()
    return [(row[0], row[1], row[2]) for row in rows]


def jobs_for(ext: ExternalJobs, lease: Lease) -> int:
    return sum(1 for job in ext.cluster.jobs.values() if _assignment(job) == lease.assignment_id)


def _assignment(job: dict[str, Any]) -> str:
    env = job["spec"]["template"]["spec"]["containers"][0]["env"]
    payload = next(e["value"] for e in env if e["name"] == "PASSISH_ATTEMPT")
    return decode_attempt(json.loads(payload)).assignment_id


# -- the reported race -------------------------------------------------------------------------


def test_paused_external_booking_is_never_settled_by_a_missing_intent(ext: ExternalJobs):
    world = ext.world
    lease = ext.paused(world.booking, "paused-booking")
    ext.outlive_lease(lease)
    report = ext.reconcile(lease)
    # The booking target cannot fence and no intent was ever recorded: no proof.
    assert (report.result, report.proof, report.decision) == ("absent", Proof.NONE, "blocked")
    assert world.assignment(lease).generation == 1
    assert held(world, world.booking) == 1 and releases(world, lease) == 0
    ext.drive(rounds=2, worker="booking")  # Nothing is claimable: no second Job.
    assert jobs_for(ext, lease) == 1
    ext.resume()  # The first Job finally submits.
    assert ext.target.generations("effects", lease.operation_key) == [1]
    assert ext.reconcile(lease).decision is Decision.COMPLETED
    assert ext.target.count("submissions", lease.operation_key) == 1
    assert ext.target.count("effects", lease.operation_key) == 1
    assert releases(world, lease) == 1 and held(world, world.booking) == 0
    assert world.mission(lease).state is S.EVALUATING


def test_present_after_a_lost_external_pod_completes_once_without_a_fence(ext: ExternalJobs):
    world = ext.world
    lease = ext.paused(world.booking, "lost-booking-pod")
    instance = ext.mapping(lease).attempt.instance_id
    ext.cluster.run(ext.pod, frozenset({instance}))  # Commits, then the pod is lost.
    ext.relay.observe()
    assert world.assignment(lease).status is AssignmentStatus.UNCERTAIN
    report = ext.reconcile(lease)
    assert (report.result, report.proof, report.decision) == ("present", Proof.NONE, "completed")
    assert ext.reconcile(lease).decision is None  # A repeated round changes nothing.
    assert ext.target.count("effects", lease.operation_key) == 1
    assert releases(world, lease) == 1 and jobs_for(ext, lease) == 1


def test_repeated_rounds_keep_the_hold_and_the_generation_until_the_late_commit(
    ext: ExternalJobs,
):
    world = ext.world
    lease = ext.paused(world.booking, "repeated-rounds")
    ext.outlive_lease(lease)
    for _ in range(3):
        assert ext.reconcile(lease).decision is Decision.BLOCKED
        world.clock.advance(seconds=31)
        ext.drive(rounds=1, worker="booking")  # Nothing claimable, nothing started.
    assert rounds(world, lease) == [(1, "none", "blocked")] * 3
    assert world.mission(lease).state is S.BLOCKED  # Unresolved: blocked for review.
    assert world.assignment(lease).generation == 1 and jobs_for(ext, lease) == 1
    assert held(world, world.booking) == 1 and releases(world, lease) == 0
    ext.resume()
    assert ext.reconcile(lease).decision is Decision.COMPLETED
    assert ext.reconcile(lease).decision is None
    assert ext.target.generations("effects", lease.operation_key) == [1]
    assert releases(world, lease) == 1 and held(world, world.booking) == 0


def test_a_valid_target_fence_retries_and_the_resumed_pod_is_refused(ext: ExternalJobs):
    world = ext.world
    lease = ext.paused(world.shop, "fenced-order")
    ext.outlive_lease(lease)
    report = ext.reconcile(lease)
    assert (report.result, report.proof, report.decision) == (
        "absent",
        Proof.TARGET_FENCED,
        "retry",
    )
    assert releases(world, lease) == 1
    ext.resume()  # Generation 1 submits after all; the target's fence refuses it.
    ext.drive(rounds=3, worker="shop")
    assert ext.target.generations("submissions", lease.operation_key) == [1, 2]
    assert ext.target.generations("effects", lease.operation_key) == [2]
    assert world.assignment(lease).status is AssignmentStatus.COMPLETED
    assert world.assignment(lease).generation == 2 and jobs_for(ext, lease) == 2


def test_a_stale_fence_proves_nothing_for_a_later_generation(ext: ExternalJobs):
    world = ext.world
    lease = ext.paused(world.shop, "stale-fence")
    ext.outlive_lease(lease)
    assert ext.reconcile(lease).decision is Decision.RETRY  # Fenced through 1.
    ext.relay.consume_outbox()
    (second,) = ext.claim_all("shop")
    assert second.generation == 2
    ext.relay.tick()
    ext.pause(second)  # Generation 2's pod starts and pauses as well.
    ext.outlive_lease(second)
    ext.fences.fence = lambda operation: operation.generation - 1  # Covers 1 only.
    report = ext.reconcile(second)
    assert (report.proof, report.decision) == (Proof.NONE, Decision.BLOCKED)
    assert held(world, world.shop) == 1 and releases(world, second) == 0
    ext.fences.fence = None
    world.clock.advance(seconds=31)
    report = ext.reconcile(second)
    # A covering fence settles it; both attempts are spent, so it fails, never retries.
    assert (report.proof, report.decision) == (Proof.TARGET_FENCED, Decision.FAILED)
    assert held(world, world.shop) == 0 and releases(world, second) == 1
    ext.resume()  # Both paused pods submit late; both are refused.
    ext.drive(rounds=3, worker="shop")
    assert ext.target.generations("submissions", lease.operation_key) == [1, 2]
    assert ext.target.generations("effects", lease.operation_key) == []
    assert world.assignment(lease).generation == 2 and jobs_for(ext, lease) == 2
    assert [r[1:] for r in rounds(world, lease)] == [
        ("target_fenced", "retry"),
        ("none", "blocked"),
        ("target_fenced", "failed"),
    ]


def test_stop_never_settles_a_paused_external_booking_before_its_late_commit(ext: ExternalJobs):
    world = ext.world
    lease = ext.paused(world.booking, "stopped-booking")
    cancel(world, lease)
    ext.relay.tick()  # The stop is forwarded; the started Job is left running.
    assert jobs_for(ext, lease) == 1 and ext.cluster.deletes == []
    ext.outlive_lease(lease)
    report = ext.reconcile(lease)
    assert (report.proof, report.decision) == (Proof.NONE, Decision.BLOCKED)
    assert world.mission(lease).state is S.CANCELLING
    assert world.mission(lease).unknown_effect
    assert held(world, world.booking) == 1 and releases(world, lease) == 0
    ext.resume()  # The first commit arrives after the cancellation request.
    report = ext.reconcile(lease)
    assert (report.result, report.decision) == ("present", Decision.COMPLETED)
    assert ext.target.count("effects", lease.operation_key) == 1
    assert releases(world, lease) == 1 and held(world, world.booking) == 0
    assert not world.mission(lease).unknown_effect
    assert world.assignment(lease).generation == 1 and jobs_for(ext, lease) == 1


def test_stop_with_a_valid_fence_cancels_and_the_resumed_pod_is_refused(ext: ExternalJobs):
    world = ext.world
    lease = ext.paused(world.shop, "stopped-order")
    cancel(world, lease)
    ext.relay.tick()
    ext.outlive_lease(lease)
    report = ext.reconcile(lease)
    assert (report.proof, report.decision) == (Proof.TARGET_FENCED, Decision.CANCELLED)
    ext.resume()
    assert ext.target.count("submissions", lease.operation_key) == 1
    assert ext.target.count("effects", lease.operation_key) == 0
    assert world.assignment(lease).generation == 1 and releases(world, lease) == 1


def test_the_recorded_path_survives_restart_and_engine_reconfiguration(ext: ExternalJobs):
    world = ext.world
    lease = ext.paused(world.booking, "reconfigured")
    ext.outlive_lease(lease)
    # The operator now installs a guarded engine under the same name and restarts.
    ext.engines = {ENGINE_NAME: InProcessEngine(Journal(), name=ENGINE_NAME)}
    ext.restart(ENGINE_NAME)
    assert ext.mapping(lease).submission is Submission.EXTERNAL
    report = ext.reconcile(lease)
    assert (report.proof, report.decision) == (Proof.NONE, Decision.BLOCKED)
    ext.resume()
    assert ext.reconcile(lease).decision is Decision.COMPLETED
    assert ext.target.count("effects", lease.operation_key) == 1


def test_an_intended_mapping_is_never_sent_under_another_path(ext: ExternalJobs):
    world = ext.world
    start(world, world.booking, "mismatch")
    ext.relay.consume_outbox()
    (seed,) = ext.claim_all("booking")
    ext.cluster.down = True  # The engine cannot be asked: the mapping stays intended.
    ext.relay.tick()
    ext.cluster.down = False
    mapping = ext.mapping(seed)
    assert (mapping.state, mapping.submission) == (DispatchState.INTENDED, Submission.EXTERNAL)
    guarded = InProcessEngine(Journal(), name=ENGINE_NAME)
    ext.engines = {ENGINE_NAME: guarded}
    ext.restart(ENGINE_NAME)
    world.clock.advance(seconds=31)
    assert ext.delivery.deliver(_request(mapping.attempt)) is False
    assert guarded.journal.starts == {} and ext.cluster.creates == 0
    assert world.log("runtime.submission_mismatch")[-1]["recorded"] == "external"


def test_unmapped_and_legacy_generations_fail_closed(world: World, target_url: str):  # noqa: F811
    rt = Recovery(world, RecoverableTarget(target_url, {world.shop, world.shop2}), Journal())
    # Unmapped: a delivery that records no mapping, then the lease expires.
    start(world, world.booking, "unmapped")
    rt.relay.consume_outbox()
    (seed,) = rt.claim_all("booking")
    rt.service.deliver_pending(Unmapped(), 10)
    world.clock.advance(minutes=3)
    rt.service.expire()
    assert world.assignment(seed).status is AssignmentStatus.UNCERTAIN
    assert world.count("runtime_dispatches") == 0
    report = rt.reconcile(seed)
    assert (report.proof, report.decision) == (Proof.NONE, Decision.BLOCKED)
    assert intents(world, seed) == [] and rt.target.count("submissions") == 0
    # Legacy: a guarded engine's mapping recorded before #73 has no path.
    lease = rt.to_order(world.shop2, "legacy")
    assert rt.mapping(lease).submission is Submission.GUARDED
    with psycopg.connect(world.database.admin_url) as conn:
        conn.execute("ALTER TABLE runtime_dispatches DISABLE TRIGGER runtime_dispatches_submission")
        conn.execute(
            "UPDATE runtime_dispatches SET submission = NULL WHERE assignment_id = %s",
            (UUID(lease.assignment_id),),
        )
        conn.execute("ALTER TABLE runtime_dispatches ENABLE TRIGGER runtime_dispatches_submission")
    world.clock.advance(minutes=3)
    rt.relay.tick()
    assert world.assignment(lease).status is AssignmentStatus.UNCERTAIN
    rt.target.fencing.discard(str(world.shop2))  # No fence either: nothing proves absence.
    report = rt.reconcile(lease)
    assert (report.proof, report.decision) == (Proof.NONE, Decision.BLOCKED)
    assert held(world, world.shop2) == 1


class Unmapped:
    def deliver(self, request: DispatchRequest) -> bool:
        return True


def test_the_database_refuses_proofs_without_their_basis(ext: ExternalJobs):
    world = ext.world
    lease = ext.paused(world.booking, "guards")
    ext.outlive_lease(lease)
    ext.reconcile(lease)  # Leaves a finished round; open another one by hand.
    scope = (UUID(lease.scope.organization_id), UUID(lease.scope.product_id))
    with psycopg.connect(world.database.runtime_url) as conn:
        for proof, fenced, refusal in (
            ("no_intent", None, "guarded dispatch"),
            ("target_fenced", None, "fence covering"),
        ):
            with conn.transaction(), pytest.raises(psycopg.errors.CheckViolation, match=refusal):
                conn.execute(
                    "INSERT INTO recovery_rounds (organization_id, product_id, round_id, "
                    "assignment_id, generation, mission_id, operation_key, reconciler, "
                    "started_at) VALUES (%s,%s,gen_random_uuid(),%s,1,%s,%s,'probe',now())",
                    (
                        *scope,
                        UUID(lease.assignment_id),
                        UUID(lease.mission_id),
                        lease.operation_key,
                    ),
                )
                conn.execute(
                    "UPDATE recovery_rounds SET finished_at = now(), result = 'absent', "
                    "proof = %s, fenced_through = %s, decision = 'retry' "
                    "WHERE reconciler = 'probe'",
                    (proof, fenced),
                )
        with conn.transaction(), pytest.raises(psycopg.errors.CheckViolation, match="unfinished"):
            conn.execute(  # A finished round inserted directly would skip both checks.
                "INSERT INTO recovery_rounds (organization_id, product_id, round_id, "
                "assignment_id, generation, mission_id, operation_key, reconciler, "
                "started_at, finished_at, result, proof, decision) VALUES (%s,%s,"
                "gen_random_uuid(),%s,1,%s,%s,'probe',now(),now(),'absent','no_intent','retry')",
                (*scope, UUID(lease.assignment_id), UUID(lease.mission_id), lease.operation_key),
            )
        with conn.transaction(), pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("UPDATE runtime_dispatches SET submission = 'guarded'")
    # A copy of an existing mapping that satisfies every other constraint.
    copy = (
        "INSERT INTO runtime_dispatches (organization_id, product_id, assignment_id, "
        "generation, mission_id, engine, instance_id, attempt{}) SELECT organization_id, "
        "product_id, assignment_id, generation + 10, mission_id, engine, instance_id || 'x', "
        "jsonb_set(jsonb_set(attempt, '{{generation}}', to_jsonb(generation + 10)), "
        "'{{instance_id}}', to_jsonb(instance_id || 'x')){} FROM runtime_dispatches LIMIT 1"
    )
    with psycopg.connect(world.database.runtime_url) as conn:
        with conn.transaction(force_rollback=True):
            conn.execute(copy.format(", submission", ", 'external'"))  # Positive control.
        with conn.transaction(), pytest.raises(psycopg.errors.CheckViolation, match="path"):
            conn.execute(copy.format("", ""))
    with psycopg.connect(world.database.admin_url) as conn:
        with conn.transaction(), pytest.raises(psycopg.errors.CheckViolation, match="immutable"):
            conn.execute("UPDATE runtime_dispatches SET submission = 'guarded'")
    assert world.assignment(lease).status is AssignmentStatus.UNCERTAIN


def test_equal_keys_in_two_organizations_settle_from_their_own_records(ext: ExternalJobs):
    world = ext.world
    booking = ext.paused(world.booking, "same-key")
    other = ext.paused(world.shop2, "same-key")
    assert booking.operation_key.split(":")[1:] == other.operation_key.split(":")[1:]
    ext.outlive_lease(booking)
    assert world.assignment(other).status is AssignmentStatus.UNCERTAIN
    assert ext.reconcile(booking).decision is Decision.BLOCKED
    report = ext.reconcile(other)
    assert (report.proof, report.decision) == (Proof.TARGET_FENCED, Decision.RETRY)
    ext.resume()
    for _ in range(3):
        ext.relay.consume_outbox()
        ext.claim_all("w-other", world.org_of(world.shop2))
        ext.relay.tick()
        ext.kubelet()
        ext.relay.observe()
    assert world.assignment(other).generation == 2
    assert world.assignment(booking).generation == 1
    assert ext.reconcile(booking).decision is Decision.COMPLETED
    assert ext.target.generations("effects", booking.operation_key) == [1]
    assert ext.target.generations("effects", other.operation_key) == [2]
    assert held(world, world.booking) == 0 and held(world, world.shop2) == 0


def test_negative_control_a_false_fence_claim_lets_the_duplicate_through(ext: ExternalJobs):
    """The counters catch a duplicate: a target that claims a fence it never took."""

    world = ext.world
    lease = ext.paused(world.booking, "control")
    ext.outlive_lease(lease)
    ext.target.lie_about_fence = True
    assert ext.reconcile(lease).proof is Proof.TARGET_FENCED
    ext.drive(rounds=3, worker="booking")
    ext.resume()
    assert ext.target.generations("effects", lease.operation_key) == [1, 2]


def test_guarded_absence_reports_the_fence_when_the_target_took_one(
    world: World,  # noqa: F811
    target_url: str,  # noqa: F811
):
    """A covering fence is reported as such, even where ``no_intent`` would also hold.

    The guarded booking case, which keeps ``no_intent``, is
    ``test_recovery_postgres::test_without_any_intent_a_booking_retries_after_lease_expiry``.
    """

    rt = Recovery(world, RecoverableTarget(target_url, {world.shop, world.shop2}), Journal())
    lease = rt.to_order(world.shop, "guarded-fenced")
    world.clock.advance(minutes=3)  # Delivered, but the activity never ran.
    rt.relay.tick()
    assert rt.mapping(lease).submission is Submission.GUARDED
    assert world.assignment(lease).status is AssignmentStatus.UNCERTAIN
    assert intents(world, lease) == []
    report = rt.reconcile(lease)
    assert (report.proof, report.decision) == (Proof.TARGET_FENCED, Decision.RETRY)
    rt.worker.run()  # The stale guarded instance runs late: fenced by the executor.
    rt.relay.observe()
    rt.drive(rounds=3, worker="shop")
    assert rt.target.generations("effects", lease.operation_key) == [2]


def test_downgrade_refuses_unsettled_external_work_and_upgrade_fails_closed(ext: ExternalJobs):
    world = ext.world
    lease = ext.paused(world.booking, "downgrade")
    ext.outlive_lease(lease)
    config = Config()
    config.set_main_option("script_location", str(Path(migrate.__file__).parent / "migrations"))
    url = make_url(world.database.migration_url).set(drivername="postgresql+psycopg")

    def stage(target: str, down: bool = False) -> None:
        with create_engine(url, poolclass=NullPool).connect() as connection:
            with connection.begin():
                config.attributes["connection"] = connection
                (command.downgrade if down else command.upgrade)(config, target)

    with pytest.raises(DBAPIError, match="settle external or unknown dispatches"):
        stage("0008_product_access", down=True)
    ext.resume()
    assert ext.reconcile(lease).decision is Decision.COMPLETED
    stage("0008_product_access", down=True)
    stage("head")
    with psycopg.connect(world.database.admin_url) as conn:
        paths = conn.execute("SELECT DISTINCT submission FROM runtime_dispatches").fetchall()
    assert paths == [(None,)]  # Recorded before the upgrade: unknown, never guarded.


def test_a_pending_legacy_mapping_is_never_sent_by_a_replacement_adapter(
    world: World,  # noqa: F811
    target_url: str,  # noqa: F811
):
    """Review of 778c430: an intended mapping without a recorded path stays unsent.

    It was recorded before 0009 and never confirmed started. After a restart, whatever
    adapter is installed under the pinned name, guarded or external, the relay neither
    takes the send window nor contacts the engine. The work then settles only by
    recovery: here the shop target fences it, and the retry runs on the guarded path.
    """

    rt = Recovery(world, RecoverableTarget(target_url, {world.shop, world.shop2}), Journal())
    start(world, world.shop, "legacy-pending")
    rt.relay.consume_outbox()
    (lease,) = rt.claim_all("shop")
    rt.engines[PRIMARY].available = False  # Not asked: the mapping stays intended.
    rt.relay.tick()
    rt.engines[PRIMARY].available = True
    assert rt.mapping(lease).state is DispatchState.INTENDED
    with psycopg.connect(world.database.admin_url) as conn:  # As recorded before 0009.
        conn.execute("ALTER TABLE runtime_dispatches DISABLE TRIGGER runtime_dispatches_submission")
        conn.execute(
            "UPDATE runtime_dispatches SET submission = NULL WHERE assignment_id = %s",
            (UUID(lease.assignment_id),),
        )
        conn.execute("ALTER TABLE runtime_dispatches ENABLE TRIGGER runtime_dispatches_submission")
    window = send_window(world, lease)
    assert window[0] is None and window[1] is not None  # Released by the failed ask.
    attempt = rt.mapping(lease).attempt
    cluster = FakeCluster()
    for replacement in (
        InProcessEngine(Journal(), PRIMARY),  # Guarded, but not the recorded adapter.
        KubernetesJobEngine(cluster, PROFILE, world.clock),  # External, same name.
    ):
        # A restarted composition with another adapter under the pinned name.
        engines: dict[str, WorkflowEngine] = {PRIMARY: replacement}
        delivery = WorkflowDelivery(rt.store, engines, PRIMARY, world.clock)
        relay = RuntimeRelay(rt.service, rt.store, delivery, RelaySettings(), world.clock)
        world.clock.advance(seconds=31)  # Any earlier window has expired.
        assert delivery.deliver(_request(attempt)) is False
        relay.tick()
        assert send_window(world, lease) == window  # No send claim was taken.
        logged = world.log("runtime.submission_mismatch")[-1]
        assert (logged["recorded"], logged["configured"]) == (
            "unknown",
            replacement.submission.value,
        )
    assert cluster.creates == 0 and rt.journal.starts == {}
    assert rt.mapping(lease).state is DispatchState.INTENDED
    # Meanwhile the dispatch recheck stopped it (its reservation lapsed). Recovery with
    # a positive fence settles it without any submission.
    rt.restart(PRIMARY)  # The original guarded composition again.
    world.clock.advance(minutes=3)
    rt.relay.tick()
    assert world.assignment(lease).status is AssignmentStatus.UNCERTAIN
    report = rt.reconcile(lease)
    assert (report.proof, report.decision) == (Proof.TARGET_FENCED, Decision.CANCELLED)
    assert releases(world, lease) == 1 and rt.journal.starts == {}
    assert rt.target.count("submissions", lease.operation_key) == 0
    # The guarded path is unchanged for new work on the same pinned name.
    fresh = start(world, world.shop, "after-legacy")
    leases = rt.drive(rounds=3, worker="shop")
    assert leases and all(done.mission_id == world.mission(fresh).ref.mission_id for done in leases)
    for done in leases:
        mapping = rt.mapping(done)
        assert (mapping.submission, mapping.state) == (Submission.GUARDED, DispatchState.SETTLED)
        assert rt.target.count("effects", done.operation_key) == 1


def send_window(world: World, lease: Lease) -> tuple[Any, Any]:
    with psycopg.connect(world.database.admin_url) as conn:
        row = conn.execute(
            "SELECT send_until, send_token FROM runtime_dispatches "
            "WHERE assignment_id = %s AND generation = %s",
            (UUID(lease.assignment_id), lease.generation),
        ).fetchone()
    assert row is not None
    return row[0], row[1]
