"""BC12 reconciliation of uncertain effects against PostgreSQL (#46).

Each test gets fresh random runtime and target databases on an explicitly configured
loopback server (see ``test_runtime_postgres``). The synthetic target counts every
submission and every effect separately from workflow, assignment and mission state.
The shop fences: reconciliation durably refuses older generations of an operation key
before looking it up. The booking target can only look up, so a booking submission
that may still be in flight can never be proven absent. Nothing contacts a real
target, a model or the Dapr runtime.
"""

from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from threading import Barrier, BrokenBarrierError, Event
from typing import Any, override
from uuid import UUID, uuid4

import psycopg
import pytest
from passish_api.adapters.inprocess_workflow import Journal, WorkerCrash
from passish_api.application.admission import CallbackResult, Lease
from passish_api.application.mission_contract import Json, MissionResult
from passish_api.application.recovery import (
    Decision,
    Operation,
    RecoveryService,
    RecoverySettings,
    TargetFinding,
)
from passish_api.application.runtime import Attempt, TargetUncertain, encode_attempt
from passish_api.domain.assignment import AssignmentStatus, Outcome, Proof
from passish_api.domain.mission import Command, MissionRejected, MissionState, Reconciliation
from passish_api.domain.mission import RejectionCode as MissionRejection
from psycopg import sql

from tests.postgres_support import Database
from tests.test_runtime_postgres import (
    PRIMARY,
    Runtime,
    SyntheticTarget,
    World,
    _request,
    cancel,
    start,
)
from tests.test_runtime_postgres import database as database  # noqa: F401 - fixture
from tests.test_runtime_postgres import target_url as target_url  # noqa: F401 - fixture

S = MissionState
REVISIT = 31  # seconds; just beyond RecoverySettings.revisit_after


# -- synthetic target -------------------------------------------------------------------------


class RecoverableTarget(SyntheticTarget):
    """Shop orders fence by generation; bookings accept anything that arrives.

    Fault hooks: crash the worker after its submission intent but before contacting
    the target, hold a submission in flight between recording it and committing, make
    a lookup fail, run code right after a lookup, or claim a fence that was never
    taken (a negative control).
    """

    def __init__(self, url: str, fencing: set[UUID]) -> None:
        super().__init__(url, next(iter(fencing)))
        self.fencing = {str(product) for product in fencing}
        self.crash_before_submit: set[str] = set()
        self.hold: dict[str, tuple[Event, Event]] = {}
        self.lookup_fault: Callable[[Operation], object] | None = None
        self.after_lookup: Callable[[Operation], object] | None = None
        self.lie_about_fence = False
        self.reconcile_calls = 0
        with psycopg.connect(url) as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS fences (organization_id uuid, product_id uuid, "
                "operation_key text, through integer NOT NULL, "
                "PRIMARY KEY (organization_id, product_id, operation_key))"
            )

    @override
    def _kind(self, attempt: Attempt) -> str:
        return "order" if attempt.scope.product_id in self.fencing else "booking"

    @staticmethod
    def _serialize(conn: psycopg.Connection[Any], org: str, product: str, key: str) -> None:
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"{org}|{product}|{key}",))

    def hold_next(self, operation_key: str) -> tuple[Event, Event]:
        entered, release = Event(), Event()
        self.hold[operation_key] = (entered, release)
        return entered, release

    @override
    def submit(self, attempt: Attempt) -> None:
        key = attempt.operation_key
        if key in self.crash_before_submit:
            self.crash_before_submit.discard(key)
            raise WorkerCrash(key)  # The process dies after its intent, before the target.
        org, product = attempt.scope.organization_id, attempt.scope.product_id
        values = (org, product, key, self._kind(attempt), attempt.generation)
        with psycopg.connect(self.url) as conn:
            conn.execute(
                "INSERT INTO submissions (organization_id, product_id, operation_key, kind, "
                "generation) VALUES (%s,%s,%s,%s,%s)",
                values,
            )
        if key in self.hold:
            entered, release = self.hold.pop(key)
            entered.set()
            assert release.wait(10)
        with psycopg.connect(self.url) as conn:
            self._serialize(conn, org, product, key)
            if self._kind(attempt) == "order":
                fence = conn.execute(
                    "SELECT through FROM fences WHERE organization_id = %s AND product_id = %s "
                    "AND operation_key = %s",
                    (org, product, key),
                ).fetchone()
                if fence is not None and fence[0] >= attempt.generation:
                    raise TargetUncertain("fenced generation refused")
            try:
                conn.execute(
                    "INSERT INTO effects (organization_id, product_id, operation_key, kind, "
                    "generation) VALUES (%s,%s,%s,%s,%s)",
                    values,
                )
                conn.commit()
            except psycopg.errors.UniqueViolation:
                raise TargetUncertain("refused duplicate order") from None
        if key in self.commit_then_fail:
            self.commit_then_fail.discard(key)
            raise TargetUncertain("response lost after commit")

    def reconcile(self, operation: Operation) -> TargetFinding:
        self.reconcile_calls += 1
        if self.lookup_fault is not None:
            self.lookup_fault(operation)
        org, product = operation.scope.organization_id, operation.scope.product_id
        key = operation.operation_key
        fences = product in self.fencing
        with psycopg.connect(self.url) as conn:
            self._serialize(conn, org, product, key)
            if fences:
                conn.execute(
                    "INSERT INTO fences VALUES (%s,%s,%s,%s) ON CONFLICT (organization_id, "
                    "product_id, operation_key) DO UPDATE "
                    "SET through = GREATEST(fences.through, EXCLUDED.through)",
                    (org, product, key, operation.generation),
                )
            found = conn.execute(
                "SELECT 1 FROM effects WHERE organization_id = %s AND product_id = %s "
                "AND operation_key = %s",
                (org, product, key),
            ).fetchone()
        if self.after_lookup is not None:
            self.after_lookup(operation)
        result = Reconciliation.ABSENT if found is None else Reconciliation.PRESENT
        fenced = operation.generation if fences or self.lie_about_fence else None
        return TargetFinding(result, fenced, "lookup")

    def generations(self, table: str, operation_key: str) -> list[int]:
        query = sql.SQL("SELECT generation FROM {} WHERE operation_key = %s ORDER BY 1").format(
            sql.Identifier(table)
        )
        with psycopg.connect(self.url) as conn:
            rows = conn.execute(query, (operation_key,)).fetchall()
        return [row[0] for row in rows]


# -- runtime with reconciliation ---------------------------------------------------------------


class Recovery(Runtime):
    target: RecoverableTarget

    @override
    def restart(self, default: str, crash: Callable[[str, str], bool] | None = None) -> "Recovery":
        super().restart(default, crash)
        self.recovery = RecoveryService(self.service, self.store, self.target, RecoverySettings())
        return self

    def reconcile(self, lease: Lease) -> Any:
        scope = lease.scope
        return self.recovery.reconcile(
            UUID(scope.organization_id), UUID(scope.product_id), lease.assignment_id
        )

    def worker_for(self, product: UUID) -> str:
        world = self.world
        return {world.shop: "shop", world.booking: "booking", world.shop2: "w-other"}[product]

    def to_order(self, product: UUID, key: str) -> Lease:
        """Run the seed task, then claim and deliver the order task without executing it."""

        world = self.world
        worker = self.worker_for(product)
        organization = world.org_of(product)
        start(world, product, key) if product != world.shop2 else _start_other(world, key)
        self.relay.consume_outbox()
        (seed,) = self.claim_all(worker, organization)
        self.relay.tick()
        self.worker.run()
        self.relay.observe()
        assert world.assignment(seed).status is AssignmentStatus.COMPLETED
        (order,) = self.claim_all(worker, organization)
        assert order.operation_key.endswith(":order")
        self.relay.tick()
        return order

    def attempt(self, lease: Lease) -> Attempt:
        return self.mapping(lease).attempt

    def in_flight(self, lease: Lease) -> tuple[Future[dict[str, Json]], Event, Event]:
        """Run the delivered activity in another thread and stop it inside ``submit``."""

        entered, release = self.target.hold_next(lease.operation_key)
        pool = ThreadPoolExecutor(1)
        future = pool.submit(self.executor.execute, encode_attempt(self.attempt(lease)))
        pool.shutdown(wait=False)
        assert entered.wait(10)
        return future, entered, release


def _start_other(world: World, key: str) -> Any:
    admitted = world.admit(world.shop2, key, world.work(world.shop2), fresh=True)
    return world.queue(admitted)


@pytest.fixture
def world(database: Database) -> World:  # noqa: F811 - rebinds the imported fixture
    return World(database)


@pytest.fixture
def rt(world: World, target_url: str) -> Recovery:  # noqa: F811
    target = RecoverableTarget(target_url, {world.shop, world.shop2})
    return Recovery(world, target, Journal())


# -- helpers --------------------------------------------------------------------------------------


def lose_response(rt: Recovery, lease: Lease) -> None:
    rt.target.commit_then_fail.add(lease.operation_key)
    rt.worker.run()
    rt.relay.observe()
    assert rt.world.assignment(lease).status is AssignmentStatus.UNCERTAIN


def crash_after_intent(rt: Recovery, lease: Lease) -> None:
    rt.target.crash_before_submit.add(lease.operation_key)
    with pytest.raises(WorkerCrash):
        rt.worker.run()
    rt.restart(PRIMARY)  # The replacement replays the activity and finds the intent.
    rt.worker.run()
    rt.relay.observe()
    current = rt.world.assignment(lease)
    assert current.status is AssignmentStatus.UNCERTAIN and current.generation == 1


def held(world: World, product: UUID) -> int:
    return world.accounts(product)[("product", str(product))]["reserved"]


def releases(world: World, lease: Lease) -> int:
    return world.count(
        "admission_log",
        "event_type = 'reservation.released' AND detail->>'reservation_id' = %s",
        (lease.reservation_id,),
    )


def mission_events(world: World, lease: Lease, command: str) -> int:
    return world.count(
        "mission_history",
        "organization_id = %s AND product_id = %s AND mission_id = %s AND event_type = %s",
        (
            lease.scope.organization_id,
            lease.scope.product_id,
            lease.mission_id,
            f"mission.{command}",
        ),
    )


def assignment_events(world: World, lease: Lease, event_type: str) -> int:
    return world.count(
        "admission_log",
        "organization_id = %s AND product_id = %s AND event_type = %s "
        "AND detail->>'assignment_id' = %s",
        (lease.scope.organization_id, lease.scope.product_id, event_type, lease.assignment_id),
    )


def intents(world: World, lease: Lease) -> list[tuple[int, str | None]]:
    with psycopg.connect(world.database.admin_url) as conn:
        rows = conn.execute(
            "SELECT generation, resolution FROM runtime_submission_intents "
            "WHERE organization_id = %s AND product_id = %s AND operation_key = %s "
            "ORDER BY generation",
            (lease.scope.organization_id, lease.scope.product_id, lease.operation_key),
        ).fetchall()
    return [(row[0], row[1]) for row in rows]


def rounds(world: World, lease: Lease) -> list[tuple[str | None, str | None, str | None]]:
    with psycopg.connect(world.database.admin_url) as conn:
        rows = conn.execute(
            "SELECT result, proof, decision FROM recovery_rounds WHERE organization_id = %s "
            "AND product_id = %s AND assignment_id = %s ORDER BY started_at, decision",
            (lease.scope.organization_id, lease.scope.product_id, lease.assignment_id),
        ).fetchall()
    return [(row[0], row[1], row[2]) for row in rows]


def finish_cancellation(world: World, lease: Lease) -> Any:
    current = world.mission(lease)
    product = UUID(lease.scope.product_id)
    return world.service.missions.command(
        world.principal_for(product),
        UUID(lease.scope.organization_id),
        product,
        UUID(lease.mission_id),
        uuid4().hex,
        Command.FINISH_CANCELLATION,
        current.revision,
        {"evidence": "complete"},
    )


def refused_finish(world: World, lease: Lease) -> None:
    with pytest.raises(MissionRejected) as error:
        finish_cancellation(world, lease)
    assert error.value.code is MissionRejection.UNRESOLVED_EFFECT


# -- interruption after commit ------------------------------------------------------------------


@pytest.mark.parametrize("product", ["shop", "booking"])
def test_lost_response_after_commit_settles_present_once_without_resubmission(
    rt: Recovery, product: str
):
    world = rt.world
    lease = rt.to_order(getattr(world, product), f"present-{product}")
    lose_response(rt, lease)
    assert world.mission(lease).state is S.RECOVERING
    assert held(world, UUID(lease.scope.product_id)) == 1  # The hold is retained.
    assert rt.claim_all() == []

    report = rt.reconcile(lease)
    assert (report.decision, report.result) == (Decision.COMPLETED, Reconciliation.PRESENT)
    current = world.assignment(lease)
    assert current.status is AssignmentStatus.COMPLETED and current.outcome is Outcome.SUCCEEDED
    assert world.mission(lease).state is S.EVALUATING  # Requeued, restarted, evaluated.
    assert held(world, UUID(lease.scope.product_id)) == 0
    assert intents(world, lease) == [(1, "present")]

    # Repeated reconciliation, duplicate delivery and an engine rerun change nothing.
    assert rt.reconcile(lease).decision is None
    assert rt.recovery.sweep() == []
    assert rt.delivery.deliver(_request(rt.attempt(lease))) is True
    attempt = rt.attempt(lease)
    rt.engines[PRIMARY].start(attempt.instance_id, encode_attempt(attempt))
    rt.worker.run()
    rt.relay.observe()
    assert world.complete(lease) is CallbackResult.DUPLICATE

    assert rt.target.count("submissions", lease.operation_key) == 1
    assert rt.target.count("effects", lease.operation_key) == 1
    assert releases(world, lease) == 1
    assert assignment_events(world, lease, "assignment.completed") == 1
    assert mission_events(world, lease, "reconcile") == 1
    proof = "target_fenced" if product == "shop" else "none"  # Recorded, not needed.
    assert rounds(world, lease) == [("present", proof, "completed")]


def test_worker_lost_after_commit_is_fenced_by_expiry_then_settled_by_lookup(rt: Recovery):
    world = rt.world
    lease = rt.to_order(world.booking, "lost-worker")
    rt.target.commit_then_fail.add(lease.operation_key)
    crash = Event()

    def crash_after_commit(point: str, _instance: str) -> bool:
        if point == "after_activity" and not crash.is_set():
            crash.set()
            return True
        return False

    rt.restart(PRIMARY, crash_after_commit)
    rt.target.commit_then_fail.discard(lease.operation_key)
    with pytest.raises(WorkerCrash):
        rt.worker.run()  # The effect committed; the process died before reporting.
    world.clock.advance(minutes=3)
    rt.relay.tick()  # Lease expiry after send: uncertain, never reassigned.
    assert world.assignment(lease).status is AssignmentStatus.UNCERTAIN
    assert rt.reconcile(lease).decision is Decision.COMPLETED
    # The old worker resumes: fenced, it attaches to the effect; its callback is a duplicate.
    rt.restart(PRIMARY)
    rt.worker.run()
    rt.relay.observe()
    assert rt.mapping(lease).callback == CallbackResult.DUPLICATE
    assert rt.target.count("submissions", lease.operation_key) == 1
    assert rt.target.count("effects", lease.operation_key) == 1
    assert world.mission(lease).state is S.EVALUATING


# -- interruption after intent --------------------------------------------------------------------


def test_after_intent_a_fencing_shop_retries_once_with_the_same_operation_key(rt: Recovery):
    world = rt.world
    lease = rt.to_order(world.shop, "intent-shop")
    crash_after_intent(rt, lease)
    assert rt.target.count("submissions", lease.operation_key) == 0

    report = rt.reconcile(lease)
    assert (report.decision, report.proof) == (Decision.RETRY, Proof.TARGET_FENCED)
    assert intents(world, lease) == [(1, "absent")]
    assert world.assignment(lease).status is AssignmentStatus.ELIGIBLE
    assert held(world, world.shop) == 0  # Released once; the retry reserves again.
    assert world.mission(lease).state is S.QUEUED

    (retry,) = rt.claim_all("shop")
    assert (retry.operation_key, retry.generation) == (lease.operation_key, 2)
    # A stale callback of the first generation cannot settle the second.
    assert world.complete(lease) is CallbackResult.STALE
    assert world.assignment(retry).status is AssignmentStatus.CLAIMED
    rt.relay.tick()
    rt.worker.run()
    rt.relay.observe()
    assert world.assignment(retry).status is AssignmentStatus.COMPLETED
    assert rt.target.generations("submissions", lease.operation_key) == [2]
    assert rt.target.generations("effects", lease.operation_key) == [2]
    assert intents(world, lease) == [(1, "absent"), (2, None)]
    assert world.mission(lease).state is S.EVALUATING
    assert held(world, world.shop) == 0
    assert releases(world, lease) == 1 and releases(world, retry) == 1


def test_after_intent_a_non_fencing_booking_blocks_and_keeps_the_hold(rt: Recovery):
    world = rt.world
    lease = rt.to_order(world.booking, "intent-booking")
    crash_after_intent(rt, lease)

    report = rt.reconcile(lease)
    assert (report.decision, report.proof) == (Decision.BLOCKED, Proof.NONE)
    assert world.assignment(lease).status is AssignmentStatus.UNCERTAIN
    mission = world.mission(lease)
    assert mission.state is S.BLOCKED and mission.unknown_effect
    # Repeated reconciliation keeps blocking without new mission events or retries.
    world.clock.advance(seconds=REVISIT)
    assert [r.decision for r in rt.recovery.sweep()] == [Decision.BLOCKED]
    world.clock.advance(minutes=5)  # Long after the lease and hold expired.
    rt.drive(rounds=2, worker="booking")
    assert rt.claim_all() == []
    assert held(world, world.booking) == 1
    assert intents(world, lease) == [(1, None)]
    assert rt.target.count("submissions", lease.operation_key) == 0
    assert mission_events(world, lease, "reconcile") == 1
    assert len(rounds(world, lease)) >= 2


def test_without_any_intent_a_booking_retries_after_lease_expiry(rt: Recovery):
    world = rt.world
    lease = rt.to_order(world.booking, "no-intent")
    world.clock.advance(minutes=3)  # Delivered, but the worker never ran the activity.
    rt.relay.tick()
    assert world.assignment(lease).status is AssignmentStatus.UNCERTAIN
    report = rt.reconcile(lease)
    assert (report.decision, report.proof) == (Decision.RETRY, Proof.NO_INTENT)
    # The stale engine instance of generation 1 runs late: fenced, no submission.
    rt.worker.run()
    rt.relay.observe()
    assert rt.target.count("submissions", lease.operation_key) == 0
    rt.drive(rounds=2, worker="booking")
    assert rt.target.generations("effects", lease.operation_key) == [2]
    assert rt.target.count("submissions", lease.operation_key) == 1
    assert world.mission(lease).state is S.EVALUATING


# -- forced termination and late commits ------------------------------------------------------


def test_termination_mid_submission_on_booking_blocks_until_the_late_commit_is_seen(
    rt: Recovery,
):
    world = rt.world
    lease = rt.to_order(world.booking, "terminate-booking")
    future, _, release = rt.in_flight(lease)
    rt.engines[PRIMARY].terminate(rt.attempt(lease).instance_id)
    rt.relay.observe()
    assert world.assignment(lease).status is AssignmentStatus.UNCERTAIN
    assert rt.reconcile(lease).decision is Decision.BLOCKED  # Termination proves nothing.
    release.set()
    late = future.result(10)
    assert late["detail"] == "submitted"
    # The late callback is recorded, never applied.
    assert world.complete(lease) is CallbackResult.STALE
    assert world.log("assignment.late_observation")[-1]["generation"] == 1
    world.clock.advance(seconds=REVISIT)
    (report,) = rt.recovery.sweep()
    assert report.decision is Decision.COMPLETED
    assert rt.target.count("submissions", lease.operation_key) == 1
    assert rt.target.count("effects", lease.operation_key) == 1
    assert world.mission(lease).state is S.EVALUATING
    assert releases(world, lease) == 1


def test_termination_mid_submission_on_shop_fences_the_late_commit_and_retries(rt: Recovery):
    world = rt.world
    lease = rt.to_order(world.shop, "terminate-shop")
    future, _, release = rt.in_flight(lease)
    rt.engines[PRIMARY].terminate(rt.attempt(lease).instance_id)
    rt.relay.observe()
    assert rt.reconcile(lease).decision is Decision.RETRY
    release.set()
    late = future.result(10)
    assert (late["outcome"], late["detail"]) == ("effect_unknown", "submission_uncertain")
    rt.drive(rounds=2, worker="shop")
    # Two submissions, one refused by the fence: one order, from the authorized retry.
    assert rt.target.generations("submissions", lease.operation_key) == [1, 2]
    assert rt.target.generations("effects", lease.operation_key) == [2]
    assert world.mission(lease).state is S.EVALUATING


def test_negative_control_a_false_fence_claim_double_books(rt: Recovery):
    """The counters detect a double effect when the proof is wrong."""

    world = rt.world
    rt.target.lie_about_fence = True
    lease = rt.to_order(world.booking, "lying-target")
    future, _, release = rt.in_flight(lease)
    rt.engines[PRIMARY].terminate(rt.attempt(lease).instance_id)
    rt.relay.observe()
    assert rt.reconcile(lease).decision is Decision.RETRY  # Wrongly trusted.
    rt.drive(rounds=2, worker="booking")
    release.set()  # The first booking was still in flight and now commits late.
    future.result(10)
    assert rt.target.generations("effects", lease.operation_key) == [1, 2]


def test_a_retry_stopped_before_its_intent_is_cancelled_without_uncertainty(rt: Recovery):
    """An intent proven absent no longer counts as a possible earlier submission."""

    world = rt.world
    lease = rt.to_order(world.shop, "retry-stopped")
    crash_after_intent(rt, lease)
    assert rt.reconcile(lease).decision is Decision.RETRY
    (retry,) = rt.claim_all("shop")
    rt.relay.tick()  # Delivered, not yet executed.
    cancel(world, retry)
    rt.relay.tick()
    rt.worker.run()
    rt.relay.observe()
    current = world.assignment(retry)
    assert (current.status, current.outcome) == (
        AssignmentStatus.CANCELLED,
        Outcome.FAILED_NO_EFFECT,
    )
    assert not world.mission(retry).unknown_effect
    assert finish_cancellation(world, retry).mission.state is S.CANCELLED
    assert rt.target.count("submissions", lease.operation_key) == 0
    assert held(world, world.shop) == 0


# -- cancellation in both orders --------------------------------------------------------------


def test_cancellation_before_the_outcome_waits_for_reconciliation(rt: Recovery):
    world = rt.world
    lease = rt.to_order(world.shop, "cancel-first")
    future, _, release = rt.in_flight(lease)
    cancel(world, lease)
    rt.relay.tick()  # Stop requested; started work may still commit.
    mission = world.mission(lease)
    assert mission.state is S.CANCELLING and mission.unknown_effect
    refused_finish(world, lease)
    rt.target.commit_then_fail.add(lease.operation_key)
    release.set()
    result = future.result(10)
    assert result["outcome"] == "effect_unknown"
    assert world.complete(lease, Outcome.EFFECT_UNKNOWN) is CallbackResult.ACCEPTED
    assert world.assignment(lease).status is AssignmentStatus.UNCERTAIN
    refused_finish(world, lease)
    assert held(world, world.shop) == 1
    report = rt.reconcile(lease)
    assert report.decision is Decision.COMPLETED  # Recorded, not undone.
    mission = world.mission(lease)
    assert mission.state is S.CANCELLING and not mission.unknown_effect
    assert finish_cancellation(world, lease).mission.state is S.CANCELLED
    assert rt.target.count("submissions", lease.operation_key) == 1
    assert rt.target.count("effects", lease.operation_key) == 1
    assert held(world, world.shop) == 0 and releases(world, lease) == 1


def test_cancellation_after_uncertainty_never_submits_again(rt: Recovery):
    world = rt.world
    lease = rt.to_order(world.shop, "uncertain-first")
    crash_after_intent(rt, lease)
    cancel(world, lease)
    rt.relay.tick()
    assert world.assignment(lease).stop_requested
    refused_finish(world, lease)
    report = rt.reconcile(lease)
    assert (report.decision, report.proof) == (Decision.CANCELLED, Proof.TARGET_FENCED)
    assert rt.claim_all() == []
    rt.drive(rounds=2, worker="shop")
    assert rt.target.count("submissions", lease.operation_key) == 0
    assert finish_cancellation(world, lease).mission.state is S.CANCELLED
    assert held(world, world.shop) == 0 and releases(world, lease) == 1


# -- competing, repeated and interrupted reconciliation ----------------------------------------


def test_competing_reconcilers_settle_once(rt: Recovery):
    world = rt.world
    lease = rt.to_order(world.booking, "competing")
    lose_response(rt, lease)
    barrier = Barrier(2, timeout=10)
    rt.target.after_lookup = lambda _operation: None if barrier.wait() < 0 else None
    services = [
        RecoveryService(
            world.make_service(), rt.store, rt.target, RecoverySettings(reconciler=f"r{n}")
        )
        for n in (1, 2)
    ]
    scope = lease.scope
    with ThreadPoolExecutor(2) as pool:
        reports = list(
            pool.map(
                lambda s: s.reconcile(
                    UUID(scope.organization_id), UUID(scope.product_id), lease.assignment_id
                ),
                services,
            )
        )
    assert sorted(str(r.decision) for r in reports) == ["None", "completed"]
    assert sorted(rounds(world, lease), key=str) == [
        ("present", "none", "completed"),
        ("present", None, "superseded"),
    ]
    assert releases(world, lease) == 1
    assert assignment_events(world, lease, "assignment.completed") == 1
    assert mission_events(world, lease, "reconcile") == 1
    assert rt.target.count("submissions", lease.operation_key) == 1


def test_inconclusive_lookup_blocks_then_a_later_round_settles(rt: Recovery):
    world = rt.world
    lease = rt.to_order(world.booking, "inconclusive")
    lose_response(rt, lease)

    def timeout(_operation: Operation) -> None:
        raise TargetUncertain("lookup timed out")

    rt.target.lookup_fault = timeout
    report = rt.reconcile(lease)
    assert (report.decision, report.result) == (Decision.BLOCKED, Reconciliation.INCONCLUSIVE)
    assert world.mission(lease).state is S.BLOCKED
    rt.target.lookup_fault = lambda _operation: (_ for _ in ()).throw(OSError("reset"))
    assert rt.reconcile(lease).decision is Decision.BLOCKED
    world.clock.advance(minutes=5)
    rt.relay.tick()  # Expiry never releases the hold of uncertain work.
    assert held(world, world.booking) == 1
    rt.target.lookup_fault = None
    assert rt.reconcile(lease).decision is Decision.COMPLETED
    assert held(world, world.booking) == 0
    assert world.mission(lease).state is S.EVALUATING
    assert rt.target.count("submissions", lease.operation_key) == 1


def test_application_restart_between_lookup_and_settlement(rt: Recovery):
    world = rt.world
    lease = rt.to_order(world.shop, "restart")
    crash_after_intent(rt, lease)

    class Died(BaseException):
        pass

    def die(_operation: Operation) -> None:
        raise Died

    rt.target.after_lookup = die
    with pytest.raises(Died):
        rt.reconcile(lease)  # The target fenced; nothing was settled.
    assert world.assignment(lease).status is AssignmentStatus.UNCERTAIN
    assert rounds(world, lease) == [(None, None, None)]  # Recorded before the lookup.
    rt.target.after_lookup = None
    rt.restart(PRIMARY)
    world.clock.advance(seconds=REVISIT)
    (report,) = rt.recovery.sweep()
    assert report.decision is Decision.RETRY
    rt.drive(rounds=2, worker="shop")
    assert rt.target.generations("effects", lease.operation_key) == [2]
    assert world.mission(lease).state is S.EVALUATING


# -- authority rechecked after the lookup -----------------------------------------------------


@pytest.mark.parametrize("change", ["revoked", "approval_expired"])
def test_authority_lost_during_lookup_cancels_instead_of_retrying(rt: Recovery, change: str):
    world = rt.world
    lease = rt.to_order(world.shop, f"authority-{change}")
    crash_after_intent(rt, lease)

    def lose_authority(_operation: Operation) -> None:
        if change == "revoked":
            with psycopg.connect(world.database.admin_url) as conn:
                conn.execute(
                    "UPDATE memberships SET role = 'reader' WHERE organization_id = %s "
                    "AND principal_id = %s",
                    (world.org, world.owner.principal_id),
                )
        else:
            world.clock.advance(minutes=31)  # The approval expires at 30 minutes.

    rt.target.after_lookup = lose_authority
    report = rt.reconcile(lease)
    assert (report.decision, report.proof) == (Decision.CANCELLED, Proof.TARGET_FENCED)
    mission = world.mission(lease)
    assert mission.state is S.CANCELLING and not mission.unknown_effect
    rt.drive(rounds=2, worker="shop")
    assert rt.target.count("submissions", lease.operation_key) == 0
    assert held(world, world.shop) == 0 and releases(world, lease) == 1


# -- scope isolation with equal identities --------------------------------------------------------


class Ids:
    """Resettable UUID sequence, so separate scopes receive equal identities."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.n = 0

    def __call__(self) -> UUID:
        self.n += 1
        return UUID(int=(0xA5 << 120) + self.n)


def test_equal_identities_in_other_organizations_and_products_stay_isolated(
    database: Database,  # noqa: F811
    target_url: str,  # noqa: F811
):
    ids = Ids()

    class SameIds(World):
        @override
        def make_service(self) -> Any:
            from passish_api.adapters.runtime_postgres import PostgresRuntimeStore
            from passish_api.application.admission import wire

            store = PostgresRuntimeStore(self.database.runtime_url)
            return wire(store, self.settings, self.clock, ids)

    world = SameIds(database)
    rt = Recovery(world, RecoverableTarget(target_url, {world.shop, world.shop2}), Journal())
    leases = {}
    faults = {world.shop: lose_response, world.booking: lose_response}
    for product in (world.shop, world.booking, world.shop2):
        ids.reset()
        leases[product] = rt.to_order(product, "same-key")
        faults.get(product, crash_after_intent)(rt, leases[product])
    shop, booking, other = leases[world.shop], leases[world.booking], leases[world.shop2]
    assert shop.mission_id == booking.mission_id == other.mission_id
    assert shop.assignment_id == booking.assignment_id == other.assignment_id
    assert shop.operation_key == other.operation_key
    assert rt.reconcile(other).decision is Decision.RETRY  # Absent in its own scope only.
    assert world.assignment(shop).status is AssignmentStatus.UNCERTAIN
    assert rt.reconcile(shop).decision is Decision.COMPLETED
    assert rt.reconcile(booking).decision is Decision.COMPLETED
    rt.relay.consume_outbox()
    rt.claim_all("w-other", world.org2)
    rt.relay.tick()
    rt.worker.run()
    rt.relay.observe()
    with psycopg.connect(rt.target.url) as conn:
        effects = conn.execute(
            "SELECT organization_id, product_id, generation FROM effects "
            "WHERE operation_key = %s ORDER BY organization_id, product_id",
            (shop.operation_key,),
        ).fetchall()
    assert sorted((str(o), str(p), g) for o, p, g in effects) == sorted(
        [
            (str(world.org), str(world.shop), 1),
            (str(world.org), str(world.booking), 1),
            (str(world.org2), str(world.shop2), 2),
        ]
    )
    for lease in (shop, booking, other):
        assert len(rounds(world, lease)) == 1


# -- relay integration and database guards ------------------------------------------------------


def test_relay_tick_reconciles_uncertain_work(rt: Recovery):
    world = rt.world
    lease = rt.to_order(world.booking, "tick")
    lose_response(rt, lease)
    rt.relay.recovery = rt.recovery
    assert rt.relay.tick().reconciled == 1
    assert world.assignment(lease).status is AssignmentStatus.COMPLETED
    assert rt.relay.tick().reconciled == 0


def test_database_refuses_settlement_without_a_matching_round(rt: Recovery):
    world = rt.world
    lease = rt.to_order(world.booking, "guards")
    crash_after_intent(rt, lease)
    key = (lease.scope.organization_id, lease.scope.product_id, lease.assignment_id)
    with psycopg.connect(world.database.runtime_url) as conn:
        for statement, params in (
            (
                "UPDATE work_assignments SET document = jsonb_set(document, '{status}', "
                "'\"completed\"') WHERE organization_id = %s AND product_id = %s "
                "AND assignment_id = %s",
                key,
            ),
            (
                "UPDATE runtime_submission_intents SET resolution = 'absent', "
                "resolved_at = now() WHERE organization_id = %s AND product_id = %s",
                key[:2],
            ),
        ):
            with pytest.raises(psycopg.errors.CheckViolation):
                conn.execute(statement, params)
            conn.rollback()
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("DELETE FROM recovery_rounds")
        conn.rollback()
    rt.reconcile(lease)  # Blocked: unproven absence on the booking target.
    with psycopg.connect(world.database.runtime_url) as conn:
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute("UPDATE recovery_rounds SET detail = 'rewritten'")
        conn.rollback()
    assert rt.target.reconcile_calls == 1
    assert rt.target.count("submissions", lease.operation_key) == 0


# -- settlement authority (#46 review) ----------------------------------------------------------


def mission_snapshot(world: World, lease: Lease) -> tuple[Any, ...]:
    mission = world.mission(lease)
    where = "organization_id = %s AND product_id = %s AND mission_id = %s"
    key = (lease.scope.organization_id, lease.scope.product_id, lease.mission_id)
    return (
        mission.state,
        mission.revision,
        mission.unknown_effect,
        world.count("mission_history", where, key),
        world.count("mission_outbox", where, key),
        world.count("mission_inbox"),
        held(world, UUID(lease.scope.product_id)),
        world.assignment(lease).status,
    )


def owner_reconcile(world: World, lease: Lease, result: str, key: str | None = None) -> Any:
    current = world.mission(lease)
    product = UUID(lease.scope.product_id)
    return world.service.missions.command(
        world.principal_for(product),
        UUID(lease.scope.organization_id),
        product,
        UUID(lease.mission_id),
        key or uuid4().hex,
        Command.RECONCILE,
        current.revision,
        {"result": result},
    )


def inbox_reconcile(world: World, lease: Lease, result: str) -> Any:
    return world.service.missions.receive(
        UUID(lease.scope.organization_id),
        UUID(lease.scope.product_id),
        "runtime-relay",
        uuid4().hex,
        UUID(lease.mission_id),
        Command.RECONCILE,
        world.mission(lease).revision,
        {"result": result},
    )


def refused_without_change(world: World, lease: Lease, call: Callable[[], object]) -> None:
    before = mission_snapshot(world, lease)
    with pytest.raises(MissionRejected) as error:
        call()
    assert error.value.code is MissionRejection.UNRESOLVED_EFFECT
    assert mission_snapshot(world, lease) == before


SETTLEMENTS = [
    ("shop", crash_after_intent, "absent", Decision.CANCELLED),
    ("booking", lose_response, "present", Decision.COMPLETED),
]


@pytest.mark.parametrize("product,fault,result,decision", SETTLEMENTS, ids=["absent", "present"])
def test_cancellation_cannot_finish_by_asserting_an_assignment_effect(
    rt: Recovery, product: str, fault: Callable[[Recovery, Lease], None], result: str, decision
):
    world = rt.world
    lease = rt.to_order(getattr(world, product), f"assert-{result}")
    fault(rt, lease)
    cancel(world, lease)
    rt.relay.tick()
    refused_finish(world, lease)
    for claimed in ("absent", "present"):
        refused_without_change(world, lease, lambda c=claimed: owner_reconcile(world, lease, c))
        refused_without_change(world, lease, lambda c=claimed: inbox_reconcile(world, lease, c))
    refused_finish(world, lease)
    # The persistence boundary refuses the same shortcut from any writer.
    with psycopg.connect(world.database.runtime_url) as conn:
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(
                "UPDATE missions SET document = jsonb_set(document, '{unknown_effect}', "
                "'false') WHERE organization_id = %s AND product_id = %s AND mission_id = %s",
                (lease.scope.organization_id, lease.scope.product_id, lease.mission_id),
            )
    assert world.mission(lease).unknown_effect and held(world, UUID(lease.scope.product_id)) == 1
    # Genuine settlement from the target's records, then cancellation finishes.
    assert rt.reconcile(lease).decision is decision
    assert not world.mission(lease).unknown_effect
    assert finish_cancellation(world, lease).mission.state is S.CANCELLED
    assert held(world, UUID(lease.scope.product_id)) == 0 and releases(world, lease) == 1
    assert rt.target.count("submissions", lease.operation_key) == (result == "present")


def test_a_recovering_mission_cannot_be_requeued_by_assertion(rt: Recovery):
    world = rt.world
    lease = rt.to_order(world.booking, "recovering-assert")
    lose_response(rt, lease)
    assert world.mission(lease).state is S.RECOVERING
    refused_without_change(world, lease, lambda: owner_reconcile(world, lease, "absent"))
    refused_without_change(world, lease, lambda: inbox_reconcile(world, lease, "present"))
    # An inconclusive assertion settles nothing, so it may still block the mission.
    assert owner_reconcile(world, lease, "inconclusive").mission.state is S.BLOCKED
    refused_without_change(world, lease, lambda: owner_reconcile(world, lease, "present"))
    with pytest.raises(MissionRejected):
        world.run(MissionResult(world.mission(lease), None), Command.RESUME)
    assert rt.reconcile(lease).decision is Decision.COMPLETED
    assert world.mission(lease).state is S.EVALUATING
    assert rt.target.count("submissions", lease.operation_key) == 1


def test_missions_without_assignments_still_settle_their_own_effects_and_replay(rt: Recovery):
    world = rt.world
    queued = start(world, world.shop, "pure")  # Never consumed: no assignment exists.
    running = world.run(queued, Command.START)
    interrupted = world.run(running, Command.INTERRUPT, {"detail": "lost"})
    assert interrupted.mission.state is S.RECOVERING
    product = world.shop
    ref = interrupted.mission.ref

    def reconcile() -> Any:
        return world.service.missions.command(
            world.owner,
            world.org,
            product,
            UUID(ref.mission_id),
            "pure-reconcile",
            Command.RECONCILE,
            interrupted.mission.revision,
            {"result": "absent"},
        )

    first = reconcile()
    assert first.mission.state is S.QUEUED and not first.mission.unknown_effect
    replayed = reconcile()  # A recorded request replays its result.
    assert replayed.event_id == first.event_id


@pytest.mark.parametrize("concurrent", [True, False])
def test_settlements_of_sibling_assignments_clear_the_flag_exactly_once(
    rt: Recovery, concurrent: bool
):
    from passish_api.application.mission_contract import encode_plan
    from passish_api.domain.mission import MissionPlan, PlanTask

    world = rt.world
    parallel = encode_plan(
        MissionPlan(1, None, "two bookings", (PlanTask("a", 2), PlanTask("b", 2)), (), frozenset())
    )
    admitted = world.admit(world.booking, "siblings", world.work(world.booking), fresh=True)
    world.queue(admitted, parallel)
    rt.relay.consume_outbox()
    first, second = rt.claim_all("booking")
    rt.relay.tick()
    for lease in (first, second):
        rt.target.commit_then_fail.add(lease.operation_key)
    rt.worker.run()
    rt.relay.observe()
    assert {world.assignment(x).status for x in (first, second)} == {AssignmentStatus.UNCERTAIN}
    if concurrent:
        barrier = Barrier(2, timeout=10)
        rt.target.after_lookup = lambda _operation: None if barrier.wait() < 0 else None
        services = [
            RecoveryService(world.make_service(), rt.store, rt.target, RecoverySettings())
            for _ in (first, second)
        ]
        # Each settlement pauses just before it reads its siblings. Without the
        # per-mission lock both would read there and see the other still uncertain.
        meet = Barrier(2)
        for service in services:
            read = service.admission.effects_unresolved

            def paused(tx: Any, ref: Any, read: Callable[[Any, Any], bool] = read) -> bool:
                try:
                    meet.wait(timeout=1)
                except BrokenBarrierError:
                    pass  # The other settlement holds the lock: it cannot meet us here.
                return read(tx, ref)

            service.admission.effects_unresolved = paused
        with ThreadPoolExecutor(2) as pool:
            reports = list(
                pool.map(
                    lambda pair: pair[0].reconcile(world.org, world.booking, pair[1].assignment_id),
                    zip(services, (first, second), strict=True),
                )
            )
    else:
        reports = [rt.reconcile(first)]
        mission = world.mission(first)
        assert mission.state is S.RECOVERING and mission.unknown_effect  # Not cleared early.
        refused_without_change(world, first, lambda: owner_reconcile(world, first, "present"))
        reports.append(rt.reconcile(second))
    assert [r.decision for r in reports] == [Decision.COMPLETED, Decision.COMPLETED]
    mission = world.mission(first)
    assert not mission.unknown_effect and mission.state is S.EVALUATING
    assert mission_events(world, first, "reconcile") == 1
    assert world.accounts(world.booking)[("product", str(world.booking))]["reserved"] == 0
