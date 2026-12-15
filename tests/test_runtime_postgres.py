"""BC12 runtime delivery against PostgreSQL with the deterministic in-process engine (#45).

Each test gets a fresh random database with separate migration and runtime roles on an
explicitly configured loopback server, plus a separate synthetic target database whose
effect records are counted independently of workflow and assignment status. The shop
target refuses a second order for one operation key; the booking target does not, so
only the executor's lookup prevents a duplicate booking. Nothing contacts a real target,
a model or the Dapr runtime; see ``experiments/p02-dapr-adapter`` for the upstream run.
"""

import secrets
from collections.abc import Callable, Generator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import timedelta
from threading import Barrier, Event
from typing import Any, override
from uuid import UUID, uuid4

import psycopg
import pytest
from passish_api.adapters.inprocess_workflow import (
    InProcessEngine,
    InProcessWorker,
    Journal,
    WorkerCrash,
)
from passish_api.adapters.runtime_postgres import PostgresRuntimeStore
from passish_api.application.admission import (
    AdmissionService,
    CallbackResult,
    DispatchRequest,
    Lease,
    wire,
)
from passish_api.application.mission_contract import Json
from passish_api.application.runtime import (
    Attempt,
    AttemptExecutor,
    AttemptResult,
    DispatchMapping,
    DispatchState,
    EngineStatus,
    OutboxEntry,
    RelaySettings,
    RuntimeRelay,
    RuntimeTransaction,
    Submission,
    TargetUncertain,
    WorkflowDelivery,
    attempt_for,
    encode_result,
)
from passish_api.domain.assignment import AssignmentStatus, Delivery, Outcome
from passish_api.domain.mission import Command, MissionState
from psycopg import sql
from psycopg.conninfo import make_conninfo

from tests.postgres_support import Database, provision_database
from tests.test_admission_postgres import World as AdmissionWorld
from tests.test_admission_postgres import m

S = MissionState
PRIMARY = "in-process"
FALLBACK = "fallback"


# -- synthetic target -------------------------------------------------------------------------


class SyntheticTarget:
    """Independent shop orders and bookings, keyed by the stable operation key.

    Every submission is recorded, so blind resubmission is visible even when the shop
    refuses the duplicate. ``commit_then_fail`` commits the effect and then reports an
    error, as a lost response would.
    """

    def __init__(self, url: str, shop: UUID) -> None:
        self.url = url
        self.shop = str(shop)
        self.commit_then_fail: set[str] = set()
        self.lookups_enabled = True

    def _kind(self, attempt: Attempt) -> str:
        return "order" if attempt.scope.product_id == self.shop else "booking"

    def lookup(self, attempt: Attempt) -> bool:
        if not self.lookups_enabled:
            return False
        with psycopg.connect(self.url) as conn:
            row = conn.execute(
                "SELECT 1 FROM effects WHERE organization_id = %s AND product_id = %s "
                "AND operation_key = %s",
                (attempt.scope.organization_id, attempt.scope.product_id, attempt.operation_key),
            ).fetchone()
        return row is not None

    def submit(self, attempt: Attempt) -> None:
        values = (
            attempt.scope.organization_id,
            attempt.scope.product_id,
            attempt.operation_key,
            self._kind(attempt),
            attempt.generation,
        )
        with psycopg.connect(self.url) as conn:
            conn.execute(
                "INSERT INTO submissions (organization_id, product_id, operation_key, kind, "
                "generation) VALUES (%s,%s,%s,%s,%s)",
                values,
            )
            conn.commit()
            try:
                conn.execute(
                    "INSERT INTO effects (organization_id, product_id, operation_key, kind, "
                    "generation) VALUES (%s,%s,%s,%s,%s)",
                    values,
                )
                conn.commit()
            except psycopg.errors.UniqueViolation:
                raise TargetUncertain("refused duplicate order") from None
        if attempt.operation_key in self.commit_then_fail:
            self.commit_then_fail.discard(attempt.operation_key)
            raise TargetUncertain("response lost after commit")

    def count(self, table: str, operation_key: str | None = None) -> int:
        query = sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table))
        params: tuple[object, ...] = ()
        if operation_key is not None:
            query = query + sql.SQL(" WHERE operation_key = %s")
            params = (operation_key,)
        with psycopg.connect(self.url) as conn:
            row = conn.execute(query, params).fetchone()
        assert row is not None
        return int(row[0])


@pytest.fixture
def target_url(database: Database) -> Generator[str]:
    name = "passish_target_" + secrets.token_hex(8)
    with psycopg.connect(database.admin_url, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    url: str = make_conninfo(database.admin_url, dbname=name)
    with psycopg.connect(url) as conn:
        conn.execute(
            "CREATE TABLE submissions (position bigint GENERATED ALWAYS AS IDENTITY, "
            "organization_id uuid, product_id uuid, operation_key text, kind text, "
            "generation integer, submitted_at timestamptz DEFAULT clock_timestamp())"
        )
        conn.execute(
            "CREATE TABLE effects (organization_id uuid, product_id uuid, operation_key text, "
            "kind text, generation integer)"
        )
        # The shop fences by operation key; the booking target accepts duplicates.
        conn.execute(
            "CREATE UNIQUE INDEX effects_order_once ON effects "
            "(organization_id, product_id, operation_key) WHERE kind = 'order'"
        )
    try:
        yield url
    finally:
        with psycopg.connect(database.admin_url, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


# -- world ----------------------------------------------------------------------------------


class Once:
    """Fault hook that fires for the first matching call only and records its instance."""

    def __init__(self, point: str | None = None) -> None:
        self.point = point
        self.fired: list[str] = []

    def __call__(self, *args: str) -> bool:
        point, instance_id = (args[0], args[1]) if len(args) == 2 else (None, args[0])
        if self.fired or point != self.point:
            return False
        self.fired.append(instance_id)
        return True


class World(AdmissionWorld):
    @override
    def make_service(self) -> AdmissionService:
        return wire(PostgresRuntimeStore(self.database.runtime_url), self.settings, self.clock)


class Runtime:
    """Engines, worker, executor and relay over one database; rebuildable for restarts."""

    def __init__(self, world: World, target: SyntheticTarget, journal: Journal) -> None:
        self.world = world
        self.target = target
        self.journal = journal
        self.engines = {
            PRIMARY: InProcessEngine(journal, PRIMARY),
            FALLBACK: InProcessEngine(journal, FALLBACK),
        }
        self.restart(PRIMARY)

    def restart(self, default: str, crash: Callable[[str, str], bool] | None = None) -> "Runtime":
        """New service, store, delivery, relay and worker objects; the journal remains."""

        self.service = self.world.make_service()
        self.store = PostgresRuntimeStore(self.world.database.runtime_url)
        self.delivery = WorkflowDelivery(self.store, self.engines, default, self.world.clock)
        self.relay = RuntimeRelay(
            self.service, self.store, self.delivery, RelaySettings(), self.world.clock
        )
        self.executor = AttemptExecutor(self.service, self.store, self.target)
        self.worker = InProcessWorker(self.journal, self.executor.execute, crash)
        return self

    def claim_all(self, worker: str = "both", organization: UUID | None = None) -> list[Lease]:
        leases: list[Lease] = []
        while (lease := self.world.claim(worker, organization)) is not None:
            leases.append(lease)
        return leases

    def drive(self, rounds: int = 6, worker: str = "both") -> list[Lease]:
        """Consume, claim, deliver, execute and observe until nothing changes."""

        leases: list[Lease] = []
        for _ in range(rounds):
            self.relay.consume_outbox()
            leases += self.claim_all(worker)
            self.relay.tick()
            self.worker.run()
            self.relay.observe()
        return leases

    def mapping(self, lease: Lease) -> DispatchMapping:
        with self.store.transaction() as tx:
            found = tx.dispatch(lease.scope, lease.assignment_id, lease.generation)
        assert found is not None
        return found


def admit_and_queue(world: World, product: UUID, key: str) -> Any:
    admitted = world.admit(product, key, world.work(product), fresh=True)
    return world.queue(admitted)


def start(world: World, product: UUID, key: str) -> Any:
    """Admit and queue a mission; the outbox consumer, not the test, enqueues its tasks."""

    return admit_and_queue(world, product, key)


@pytest.fixture
def database() -> Generator[Database]:
    with provision_database() as provisioned:
        yield provisioned


@pytest.fixture
def world(database: Database) -> World:
    return World(database)


@pytest.fixture
def runtime(world: World, target_url: str) -> Runtime:
    return Runtime(world, SyntheticTarget(target_url, world.shop), Journal())


def instance(lease: Lease, runtime: Runtime) -> str:
    return runtime.mapping(lease).attempt.instance_id


# -- dispatch, correlation and settlement ------------------------------------------------------


def test_outbox_dispatch_correlates_engine_results_and_settles_once(runtime: Runtime):
    world = runtime.world
    queued = start(world, world.shop, "slice")
    leases = runtime.drive()
    assert [lease.operation_key.rsplit(":", 1)[1] for lease in leases] == ["seed", "order"]
    assert world.mission(queued).state is S.EVALUATING
    for lease in leases:
        mapping = runtime.mapping(lease)
        assert mapping.state is DispatchState.SETTLED
        assert mapping.callback == CallbackResult.ACCEPTED
        assert mapping.engine_status is EngineStatus.COMPLETED
        assert mapping.attempt.operation_key == lease.operation_key
        assert runtime.journal.starts[mapping.attempt.instance_id] == 1
        assert world.assignment(lease).status is AssignmentStatus.COMPLETED
        assert runtime.target.count("effects", lease.operation_key) == 1
        assert runtime.target.count("submissions", lease.operation_key) == 1
    # Holds were released once; the business result is independent of engine status.
    assert all(v["reserved"] == 0 for v in world.accounts(world.shop).values())
    assert len({runtime.mapping(lease).attempt.instance_id for lease in leases}) == 2
    assert world.count("mission_outbox_acks") == world.count("mission_outbox")


def test_redelivery_and_engine_id_reuse_never_repeat_business_effects(runtime: Runtime):
    world = runtime.world
    start(world, world.shop, "reuse")
    seed = runtime.drive(rounds=1)[0]
    attempt = runtime.mapping(seed).attempt
    assert runtime.mapping(seed).state is DispatchState.SETTLED
    # The relay resends the same generation: a receipt, never a second schedule.
    request = _request(attempt)
    assert runtime.delivery.deliver(request) is True
    assert runtime.journal.starts[attempt.instance_id] == 1
    # Negative control: upstream lets a finished ID run again when scheduled directly.
    runtime.engines[PRIMARY].start(
        attempt.instance_id, runtime.journal.instances[attempt.instance_id].attempt
    )
    runtime.worker.run()
    assert runtime.journal.starts[attempt.instance_id] == 2
    assert runtime.journal.activity_runs[attempt.instance_id] == 2
    # The rerun is fenced by the settled assignment; it attaches to the recorded effect
    # instead of claiming no effect, and its result is never applied.
    rerun = runtime.journal.instances[attempt.instance_id].output
    assert isinstance(rerun, dict) and rerun["detail"] == "attached"
    assert runtime.relay.observe() == 0
    assert runtime.target.count("submissions", seed.operation_key) == 1
    assert world.assignment(seed).status is AssignmentStatus.COMPLETED


def test_engine_state_loss_never_reschedules_a_started_instance(runtime: Runtime):
    world = runtime.world
    start(world, world.booking, "state-loss")
    runtime.relay.consume_outbox()
    (lease,) = runtime.claim_all("booking")
    runtime.relay.tick()
    attempt = runtime.mapping(lease).attempt
    assert runtime.mapping(lease).state is DispatchState.STARTED
    del runtime.journal.instances[attempt.instance_id]  # e.g. an uncoordinated restore.
    assert runtime.delivery.deliver(_request(attempt)) is True
    assert runtime.journal.starts[attempt.instance_id] == 1
    assert attempt.instance_id not in runtime.journal.instances
    runtime.relay.observe()
    assert world.log("runtime.instance_missing")[-1]["assignment_id"] == lease.assignment_id
    assert world.assignment(lease).status is AssignmentStatus.CLAIMED  # Left for #46.
    assert runtime.target.count("submissions") == 0


def _request(attempt: Attempt) -> DispatchRequest:
    return DispatchRequest(
        attempt.scope.organization_id,
        attempt.scope.product_id,
        attempt.mission_id,
        attempt.assignment_id,
        attempt.operation_key,
        attempt.attempt,
        attempt.generation,
        attempt.worker_id,
        attempt.deadline,
    )


def test_lost_start_acknowledgement_is_unknown_then_a_receipt_without_second_instance(
    runtime: Runtime,
):
    world = runtime.world
    once = Once()
    runtime.engines[PRIMARY].lose_start_ack = once
    lost = once.fired
    start(world, world.booking, "lost-ack")
    runtime.relay.consume_outbox()
    (lease,) = runtime.claim_all("booking")
    runtime.relay.tick()
    assert world.assignment(lease).delivery is Delivery.UNKNOWN
    assert runtime.mapping(lease).state is DispatchState.INTENDED
    runtime.relay.tick()  # Within the send window a resend does not contact the engine.
    assert world.assignment(lease).delivery is Delivery.UNKNOWN
    world.clock.advance(seconds=31)
    runtime.relay.tick()  # Resent: the engine knows the instance, so it is a receipt.
    assert world.assignment(lease).delivery is Delivery.DELIVERED
    assert runtime.journal.starts[lost[0]] == 1
    runtime.worker.run()
    runtime.relay.observe()
    assert world.assignment(lease).status is AssignmentStatus.COMPLETED
    assert runtime.target.count("submissions", lease.operation_key) == 1


def test_worker_crash_after_effect_replays_by_lookup_without_repeating(runtime: Runtime):
    world = runtime.world
    crash = Once("after_activity")
    crashed = crash.fired
    runtime.restart(PRIMARY, crash)
    start(world, world.booking, "crash-after-effect")
    runtime.relay.consume_outbox()
    (lease,) = runtime.claim_all("booking")
    runtime.relay.tick()
    with pytest.raises(WorkerCrash):
        runtime.worker.run()
    assert runtime.target.count("effects", lease.operation_key) == 1
    assert runtime.relay.observe() == 0  # Nothing terminal yet; nothing settles.
    runtime.restart(PRIMARY)  # A replacement worker resumes from the journal.
    runtime.worker.run()
    runtime.relay.observe()
    assert runtime.journal.activity_runs[crashed[0]] == 2
    output = runtime.journal.instances[crashed[0]].output
    assert isinstance(output, dict) and output["detail"] == "attached"
    # The booking target accepts duplicates, so only the lookup kept this at one.
    assert runtime.target.count("effects", lease.operation_key) == 1
    assert runtime.target.count("submissions", lease.operation_key) == 1
    assert world.assignment(lease).status is AssignmentStatus.COMPLETED


def test_without_lookup_the_intent_still_blocks_a_second_booking(runtime: Runtime):
    world = runtime.world
    runtime.restart(PRIMARY, Once("after_activity"))
    runtime.target.lookups_enabled = False
    start(world, world.booking, "no-lookup")
    runtime.relay.consume_outbox()
    (lease,) = runtime.claim_all("booking")
    runtime.relay.tick()
    with pytest.raises(WorkerCrash):
        runtime.worker.run()
    runtime.restart(PRIMARY)
    runtime.worker.run()
    runtime.relay.observe()
    # Without a lookup the replay cannot attach, so the effect is unknown, not repeated.
    assert runtime.target.count("effects", lease.operation_key) == 1
    assert world.assignment(lease).status is AssignmentStatus.UNCERTAIN


def test_overlapping_activities_submit_once_to_a_non_fencing_target(runtime: Runtime):
    world = runtime.world
    start(world, world.booking, "overlap")
    runtime.relay.consume_outbox()
    (lease,) = runtime.claim_all("booking")
    runtime.relay.tick()
    payload = runtime.journal.instances[instance(lease, runtime)].attempt
    barrier = Barrier(2)
    lookup = runtime.target.lookup

    def lookup_together(attempt: Attempt) -> bool:
        found = lookup(attempt)
        barrier.wait()  # Both activities have seen no effect before either submits.
        return found

    runtime.target.lookup = lookup_together
    with ThreadPoolExecutor(2) as pool:
        reports = list(pool.map(runtime.executor.execute, [payload, payload]))
    details = sorted(str(r["detail"]) for r in reports)
    assert details == ["intent_held_elsewhere", "submitted"]
    assert runtime.target.count("submissions", lease.operation_key) == 1
    assert runtime.target.count("effects", lease.operation_key) == 1


def test_concurrent_senders_contact_the_engine_once_per_generation(runtime: Runtime):
    world = runtime.world
    start(world, world.shop, "senders")
    runtime.relay.consume_outbox()
    (lease,) = runtime.claim_all("shop")
    engine = runtime.engines[PRIMARY]
    state = engine.state
    asked: list[str] = []
    release = Event()

    def slow_state(instance_id: str) -> Any:
        asked.append(instance_id)
        release.wait(10)  # Hold the window until the other sender has answered.
        return state(instance_id)

    engine.state = slow_state
    with runtime.store.transaction() as tx:
        current = tx.assignment(lease.scope, lease.assignment_id, lock=False)
    assert current is not None
    request = DispatchRequest(
        lease.scope.organization_id,
        lease.scope.product_id,
        lease.mission_id,
        lease.assignment_id,
        lease.operation_key,
        current.attempts,
        lease.generation,
        lease.worker_id,
        current.deadline,
    )
    barrier = Barrier(2)

    def send(_: int) -> bool:
        barrier.wait()
        answer = runtime.delivery.deliver(request)
        release.set()
        return answer

    with ThreadPoolExecutor(2) as pool:
        answers = sorted(pool.map(send, range(2)))
    engine.state = state
    assert answers == [False, True]
    assert len(asked) == 1
    assert runtime.journal.starts[asked[0]] == 1


def test_a_late_start_of_a_completed_instance_reruns_but_attaches(runtime: Runtime):
    world = runtime.world
    start(world, world.booking, "late-start")
    runtime.relay.consume_outbox()
    (lease,) = runtime.claim_all("booking")
    runtime.relay.tick()
    runtime.worker.run()  # Completed in the engine, not yet observed.
    instance_id = instance(lease, runtime)
    first = runtime.journal.instances[instance_id]
    runtime.engines[PRIMARY].start(instance_id, first.attempt)  # A delayed start lands.
    runtime.worker.run()
    output = runtime.journal.instances[instance_id].output
    assert isinstance(output, dict) and output["detail"] == "attached"
    assert runtime.journal.starts[instance_id] == 2
    assert runtime.target.count("submissions", lease.operation_key) == 1
    runtime.relay.observe()
    assert world.assignment(lease).status is AssignmentStatus.COMPLETED


def test_deterministic_replay_uses_recorded_activity_result(runtime: Runtime):
    world = runtime.world
    crash = Once("before_completion")
    crashed = crash.fired
    runtime.restart(PRIMARY, crash)
    start(world, world.shop, "replay")
    runtime.relay.consume_outbox()
    (lease,) = runtime.claim_all("shop")
    runtime.relay.tick()
    with pytest.raises(WorkerCrash):
        runtime.worker.run()
    runtime.restart(PRIMARY)
    runtime.worker.run()
    runtime.relay.observe()
    assert runtime.journal.activity_runs[crashed[0]] == 1
    assert runtime.journal.instances[crashed[0]].status is EngineStatus.COMPLETED
    assert world.assignment(lease).status is AssignmentStatus.COMPLETED


class RelayCrash(BaseException):
    """Process death of the relay: not caught by the relay's failure handling."""


def test_relay_crash_after_dispatch_before_acknowledgement_still_settles(runtime: Runtime):
    world = runtime.world
    engine = runtime.engines[PRIMARY]
    original = engine.start

    def start_then_die(instance_id: str, attempt: Json) -> None:
        original(instance_id, attempt)
        raise RelayCrash

    engine.start = start_then_die
    start(world, world.shop, "relay-crash")
    runtime.relay.consume_outbox()
    (lease,) = runtime.claim_all("shop")
    with pytest.raises(RelayCrash):
        runtime.relay.tick()
    engine.start = original
    assert world.assignment(lease).delivery is Delivery.SENDING
    assert runtime.mapping(lease).state is DispatchState.INTENDED
    runtime.restart(PRIMARY)
    runtime.relay.tick()  # Sending work is not resent.
    assert runtime.journal.starts[runtime.mapping(lease).attempt.instance_id] == 1
    runtime.worker.run()
    assert runtime.relay.observe() == 1  # The intended mapping's result is still applied.
    assert world.assignment(lease).status is AssignmentStatus.COMPLETED
    assert runtime.target.count("submissions", lease.operation_key) == 1


# -- outbox consumption ------------------------------------------------------------------------


class Reversed:
    """Store wrapper that hands outbox entries to the consumer in reverse order."""

    def __init__(self, store: PostgresRuntimeStore) -> None:
        self.store = store

    @contextmanager
    def transaction(self) -> Generator[RuntimeTransaction]:
        with self.store.transaction() as tx:
            pending = tx.outbox_pending

            def reversed_pending(consumer: str, limit: int) -> list[OutboxEntry]:
                return list(reversed(pending(consumer, limit)))

            tx.outbox_pending = reversed_pending
            yield tx


def test_concurrent_duplicate_and_reordered_outbox_consumption_is_idempotent(runtime: Runtime):
    world = runtime.world
    for i in range(3):
        start(world, world.shop if i % 2 else world.booking, f"outbox-{i}")
    entries = world.count("mission_outbox")
    relays = [runtime.relay, runtime.restart(PRIMARY).relay]
    barrier = Barrier(2)

    def consume(relay: RuntimeRelay) -> int:
        barrier.wait()
        return relay.consume_outbox()

    with ThreadPoolExecutor(2) as pool:
        consumed = list(pool.map(consume, relays))
    assert sum(consumed) == entries == world.count("mission_outbox_acks")
    assignments = world.count("work_assignments")
    assert assignments == 3  # One seed task per mission; no duplicates under concurrency.
    # A second consumer sees every entry again, in reverse order: nothing changes.
    other = RuntimeRelay(
        runtime.service,
        Reversed(runtime.store),
        runtime.delivery,
        RelaySettings(consumer="audit-replay"),
        world.clock,
    )
    assert other.consume_outbox() == entries
    assert world.count("work_assignments") == assignments
    assert runtime.relay.consume_outbox() == 0  # Already acknowledged by this consumer.


def test_outbox_entries_are_bounded_per_tick(runtime: Runtime):
    world = runtime.world
    for i in range(2):
        start(world, world.shop, f"bounded-{i}")
    relay = RuntimeRelay(
        runtime.service,
        runtime.store,
        runtime.delivery,
        RelaySettings(outbox_limit=2),
        world.clock,
    )
    total = world.count("mission_outbox")
    assert relay.consume_outbox() == 2
    assert world.count("mission_outbox_acks") == 2 < total
    # The next tick continues after acknowledged entries instead of repeating them.
    assert relay.consume_outbox() == 2
    assert world.count("mission_outbox_acks") == min(4, total)


# -- cancellation, revocation and unknown effects --------------------------------------------


def cancel(world: World, admitted: Any) -> None:
    current = world.mission(admitted)
    world.service.missions.command(
        world.owner,
        world.org,
        UUID(current.ref.scope.product_id),
        UUID(current.ref.mission_id),
        uuid4().hex,
        Command.CANCEL,
        current.revision,
        {"reason": {"code": "operator_request", "detail": ""}},
    )


def test_cancellation_after_delivery_stops_before_submission_and_releases_holds(
    runtime: Runtime,
):
    world = runtime.world
    queued = start(world, world.shop, "cancel")
    runtime.relay.consume_outbox()
    (lease,) = runtime.claim_all("shop")
    runtime.relay.tick()
    assert world.assignment(lease).delivery is Delivery.DELIVERED
    cancel(world, queued)
    report = runtime.relay.tick()  # Consumes the cancel event and forwards the stop once.
    assert report.stops == 1 and runtime.relay.relay_stops() == 0
    instance_id = runtime.mapping(lease).attempt.instance_id
    assert runtime.journal.instances[instance_id].stops == 1
    assert runtime.mapping(lease).stop_sent
    runtime.worker.run()
    runtime.relay.observe()
    output = runtime.journal.instances[instance_id].output
    assert isinstance(output, dict) and output["detail"] == "stop_requested"
    assert world.assignment(lease).status is AssignmentStatus.CANCELLED
    assert runtime.target.count("submissions") == 0
    assert all(v["reserved"] == 0 for v in world.accounts(world.shop).values())
    assert runtime.journal.instances[instance_id].status is EngineStatus.COMPLETED


def test_cancellation_after_commit_records_the_effect_without_undoing_it(runtime: Runtime):
    world = runtime.world
    queued = start(world, world.shop, "late-cancel")
    runtime.relay.consume_outbox()
    (lease,) = runtime.claim_all("shop")
    runtime.relay.tick()
    runtime.worker.run()  # The effect commits before the cancellation arrives.
    cancel(world, queued)
    runtime.relay.tick()
    assert world.assignment(lease).status is AssignmentStatus.COMPLETED
    assert runtime.target.count("effects", lease.operation_key) == 1
    assert world.mission(queued).state in (S.CANCELLING, S.CANCELLED)


def test_engine_termination_and_lost_response_are_unknown_and_keep_holds(runtime: Runtime):
    world = runtime.world
    start(world, world.shop, "terminated")
    start(world, world.booking, "lost-response")
    runtime.relay.consume_outbox()
    terminated = runtime.claim_all("shop")[0]
    lost = runtime.claim_all("booking")[0]
    runtime.target.commit_then_fail.add(lost.operation_key)
    runtime.relay.tick()
    runtime.engines[PRIMARY].terminate(instance(terminated, runtime))
    runtime.worker.run()
    runtime.relay.observe()
    for lease in (terminated, lost):
        assert world.assignment(lease).status is AssignmentStatus.UNCERTAIN
        assert world.mission(lease).state is S.RECOVERING
    assert runtime.mapping(terminated).engine_status is EngineStatus.TERMINATED
    assert runtime.target.count("effects", lost.operation_key) == 1
    # No blind retry: the uncertain work is neither claimable nor resent.
    assert runtime.claim_all() == []
    runtime.drive(rounds=2)
    assert runtime.target.count("submissions", lost.operation_key) == 1
    assert world.accounts(world.shop)[("product", str(world.shop))]["reserved"] == 1


def test_late_result_after_lease_expiry_is_recorded_but_never_applied(runtime: Runtime):
    world = runtime.world
    start(world, world.shop, "late")
    runtime.relay.consume_outbox()
    (lease,) = runtime.claim_all("shop")
    runtime.relay.tick()
    world.clock.advance(minutes=3)
    runtime.relay.tick()  # Expiry fences the delivered attempt as uncertain.
    assert world.assignment(lease).status is AssignmentStatus.UNCERTAIN
    runtime.worker.run()
    runtime.relay.observe()
    assert runtime.mapping(lease).callback == CallbackResult.STALE
    assert runtime.target.count("submissions") == 0  # The executor was fenced.
    assert world.log("assignment.late_observation")[-1]["generation"] == lease.generation


def test_revoked_policy_work_is_fenced_by_the_outbox_consumer(runtime: Runtime):
    world = runtime.world
    queued = start(world, world.shop, "revoked")
    runtime.relay.consume_outbox()
    (lease,) = runtime.claim_all("shop")
    with psycopg.connect(world.database.admin_url) as conn:
        conn.execute(
            "UPDATE memberships SET role = 'reader' WHERE organization_id = %s "
            "AND principal_id = %s",
            (world.org, world.owner.principal_id),
        )
    runtime.relay.tick()  # The dispatch recheck refuses to send for a revoked principal.
    assert world.assignment(lease).status is AssignmentStatus.CANCELLED
    assert world.count("runtime_dispatches") == 0
    assert runtime.target.count("submissions") == 0
    assert world.mission(queued).state in (S.CANCELLING, S.CANCELLED)


# -- identity, scope and fallback ------------------------------------------------------------


def test_callback_with_another_identity_is_rejected_without_settling(runtime: Runtime):
    world = runtime.world
    start(world, world.shop, "mismatch")
    runtime.relay.consume_outbox()
    (lease,) = runtime.claim_all("shop")
    runtime.relay.tick()
    attempt = runtime.mapping(lease).attempt
    forged = AttemptResult(
        attempt.instance_id, attempt.operation_key, attempt.generation + 1, Outcome.SUCCEEDED, ""
    )
    current = runtime.journal.instances[attempt.instance_id]
    current.output, current.status = encode_result(forged), EngineStatus.COMPLETED
    runtime.relay.observe()
    assert runtime.mapping(lease).callback == "identity_mismatch"
    assert world.assignment(lease).status is AssignmentStatus.CLAIMED
    assert world.log("runtime.callback_rejected")


def test_two_organizations_run_in_their_own_scoped_instances(runtime: Runtime):
    world = runtime.world
    shop = start(world, world.shop, "scope-a")
    other = world.admit(world.shop2, "scope-b", world.work(world.shop2), fresh=True)
    world.queue(other)
    runtime.relay.consume_outbox()
    mine = runtime.claim_all("shop")
    theirs = runtime.claim_all("w-other", world.org2)
    runtime.relay.tick()
    runtime.worker.run()
    runtime.relay.observe()
    assert mine and theirs
    assert instance(mine[0], runtime) != instance(theirs[0], runtime)
    assert world.assignment(theirs[0]).status is AssignmentStatus.COMPLETED
    assert m(shop).ref.scope != theirs[0].scope


def test_fallback_applies_only_to_new_missions_and_never_switches_in_flight_work(
    runtime: Runtime,
):
    world = runtime.world
    pinned = start(world, world.shop, "pinned")
    runtime.drive(rounds=1, worker="shop")  # Seed ran on the primary engine.
    runtime.engines[PRIMARY].available = False
    runtime.restart(FALLBACK)
    fresh = start(world, world.booking, "fresh")
    runtime.drive(rounds=3)
    with psycopg.connect(world.database.admin_url) as conn:
        pins = dict(
            conn.execute("SELECT mission_id::text, engine FROM runtime_mission_engines").fetchall()
        )
    assert pins == {m(pinned).ref.mission_id: PRIMARY, m(fresh).ref.mission_id: FALLBACK}
    assert world.mission(fresh).state is S.EVALUATING
    with world.service.store.transaction() as tx:
        waiting = next(a for a in tx.mission_assignments(m(pinned).ref) if a.task_id == "order")
    assert waiting.status is AssignmentStatus.CLAIMED and waiting.delivery is Delivery.UNKNOWN
    runtime.engines[PRIMARY].available = True  # The pinned engine returns.
    runtime.drive(rounds=3)
    assert world.mission(pinned).state is S.EVALUATING
    with psycopg.connect(world.database.admin_url) as conn:
        engines = conn.execute(
            "SELECT DISTINCT engine FROM runtime_dispatches WHERE mission_id = %s",
            (m(pinned).ref.mission_id,),
        ).fetchall()
    assert engines == [(PRIMARY,)]


def test_runtime_role_cannot_rewrite_mappings_or_acknowledgements(runtime: Runtime):
    world = runtime.world
    start(world, world.shop, "grants")
    seed = runtime.drive(rounds=1)[0]
    with psycopg.connect(world.database.runtime_url) as conn:
        for statement in (
            "UPDATE runtime_dispatches SET instance_id = 'x'",
            "UPDATE runtime_dispatches SET attempt = '{}'::jsonb",
            "DELETE FROM runtime_dispatches",
            "DELETE FROM mission_outbox_acks",
            "UPDATE runtime_mission_engines SET engine = 'other'",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(statement)
            conn.rollback()
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(
                "UPDATE runtime_dispatches SET callback = 'accepted', state = 'settled', "
                "engine_status = 'failed' WHERE assignment_id = %s",
                (seed.assignment_id,),
            )


# -- review interleavings ------------------------------------------------------------------


def test_a_stale_sender_cannot_release_another_senders_window(runtime: Runtime):
    world = runtime.world
    start(world, world.shop, "window")
    runtime.relay.consume_outbox()
    (lease,) = runtime.claim_all("shop")
    with runtime.store.transaction() as tx:
        current = tx.assignment(lease.scope, lease.assignment_id, lock=False)
    assert current is not None
    request = DispatchRequest(
        lease.scope.organization_id,
        lease.scope.product_id,
        lease.mission_id,
        lease.assignment_id,
        lease.operation_key,
        current.attempts,
        lease.generation,
        lease.worker_id,
        current.deadline,
    )
    engine = runtime.engines[PRIMARY]
    with runtime.store.transaction() as tx:
        mapping = tx.add_dispatch(
            DispatchMapping(
                attempt_for(tx.pin_engine(lease.scope, lease.mission_id, PRIMARY), request),
                Submission.GUARDED,
            )
        )
    t0 = world.clock.now
    window = timedelta(seconds=30)
    with runtime.store.transaction() as tx:
        stalled = tx.claim_send(mapping, t0, t0 + window)  # Sender A, then it stalls.
    with runtime.store.transaction() as tx:
        owner = tx.claim_send(mapping, t0 + window, t0 + 2 * window)  # B after expiry.
        assert stalled is not None and owner is not None and owner != stalled
    with runtime.store.transaction() as tx:
        tx.release_send(mapping, stalled)  # A finally fails and releases its own window.
    with runtime.store.transaction() as tx:
        assert tx.claim_send(mapping, t0 + window, t0 + 2 * window) is None  # C must wait.
        tx.release_send(mapping, owner)
    with runtime.store.transaction() as tx:
        assert tx.claim_send(mapping, t0 + window, t0 + 2 * window) is not None
    assert engine.journal.starts == {}


def blocked_lookup(runtime: Runtime, during: Callable[[], None]) -> None:
    lookup = runtime.target.lookup

    def lookup_then_change(attempt: Attempt) -> bool:
        found = lookup(attempt)
        during()  # Commits while the lookup's answer is in flight.
        return found

    runtime.target.lookup = lookup_then_change


def test_cancellation_committed_during_lookup_prevents_submission(runtime: Runtime):
    world = runtime.world
    queued = start(world, world.shop, "cancel-in-lookup")
    runtime.relay.consume_outbox()
    (lease,) = runtime.claim_all("shop")
    runtime.relay.tick()

    def cancel_now() -> None:
        cancel(world, queued)
        world.service.settle_mission(world.org, world.shop, UUID(lease.mission_id))

    blocked_lookup(runtime, cancel_now)
    runtime.worker.run()
    runtime.relay.observe()
    output = runtime.journal.instances[instance(lease, runtime)].output
    assert isinstance(output, dict)
    assert (output["outcome"], output["detail"]) == ("failed_no_effect", "stop_requested")
    assert runtime.target.count("submissions") == 0
    assert world.assignment(lease).status is AssignmentStatus.CANCELLED


def test_lease_expiry_during_lookup_prevents_submission(runtime: Runtime):
    world = runtime.world
    start(world, world.shop, "expire-in-lookup")
    runtime.relay.consume_outbox()
    (lease,) = runtime.claim_all("shop")
    runtime.relay.tick()
    blocked_lookup(runtime, lambda: world.clock.advance(minutes=3))
    runtime.worker.run()
    output = runtime.journal.instances[instance(lease, runtime)].output
    assert isinstance(output, dict) and output["detail"] == "lease_expired"
    assert runtime.target.count("submissions") == 0


def test_a_fenced_replay_after_an_earlier_intent_is_unknown_not_no_effect(runtime: Runtime):
    world = runtime.world
    queued = start(world, world.booking, "intent-then-stop")
    runtime.relay.consume_outbox()
    (lease,) = runtime.claim_all("booking")
    runtime.relay.tick()
    attempt = runtime.mapping(lease).attempt
    with runtime.store.transaction() as tx:
        assert tx.record_intent(attempt)  # An earlier execution intended, then died.
    cancel(world, queued)
    runtime.relay.tick()
    runtime.worker.run()
    runtime.relay.observe()
    output = runtime.journal.instances[attempt.instance_id].output
    assert isinstance(output, dict) and output["outcome"] == "effect_unknown"
    assert output["detail"] == "fenced_after_intent:stop_requested"
    assert world.assignment(lease).status is AssignmentStatus.UNCERTAIN
    assert runtime.target.count("submissions") == 0


class SlowLock:
    """Store wrapper: acquiring the assignment lock takes past the lease's expiry."""

    def __init__(self, store: PostgresRuntimeStore, clock: Any) -> None:
        self.store = store
        self.clock = clock

    @contextmanager
    def transaction(self) -> Generator[RuntimeTransaction]:
        with self.store.transaction() as tx:
            locked = tx.assignment

            def assignment(scope: Any, assignment_id: str, lock: bool) -> Any:
                found = locked(scope, assignment_id, lock)
                if lock:
                    self.clock.advance(minutes=3)  # The wait for the row lock.
                return found

            tx.assignment = assignment
            yield tx


def test_lease_expiry_while_waiting_for_the_assignment_lock_prevents_submission(
    runtime: Runtime,
):
    world = runtime.world
    start(world, world.shop, "slow-lock")
    runtime.relay.consume_outbox()
    (lease,) = runtime.claim_all("shop")
    runtime.relay.tick()
    executor = AttemptExecutor(
        runtime.service,
        SlowLock(runtime.store, world.clock),
        runtime.target,
    )
    InProcessWorker(runtime.journal, executor.execute).run()
    output = runtime.journal.instances[instance(lease, runtime)].output
    assert isinstance(output, dict)
    assert (output["outcome"], output["detail"]) == ("failed_no_effect", "lease_expired")
    assert runtime.target.count("submissions") == 0
