"""BC06/BC12/BC16 admission, scheduling, leases and budgets against PostgreSQL (#44).

Uses only an explicitly configured loopback server, random databases and separate
migration and runtime roles. All data is synthetic: a shop and a booking product in
one organization and an unrelated organization with its own shop. Time is supplied by
a test clock; nothing contacts a target or a workflow runtime.
"""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from threading import Barrier
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
from passish_api.adapters.admission_postgres import (
    PostgresAdmissionStore,
    PostgresAdmissionTransaction,
)
from passish_api.adapters.postgres import PostgresStore
from passish_api.application.admission import (
    AdmissionPreview,
    AdmissionService,
    AdmissionSettings,
    CallbackResult,
    DispatchRequest,
    Lease,
    Readiness,
    Worker,
    wire,
)
from passish_api.application.admission_contract import (
    AdmissionOutcome,
    AdmissionResult,
    encode_resources,
    encode_work,
)
from passish_api.application.mission_contract import (
    MissionResult,
    encode_limits,
    encode_plan,
    encode_time,
)
from passish_api.application.registration_contract import ContractError, Registration
from passish_api.application.registry import Principal, RegistryService
from passish_api.domain.admission import (
    AdmissionRejected,
    AdmissionRejection,
    PolicyMode,
    PolicyStatus,
    PolicyTerms,
    SchedulerConfig,
    TriggerKind,
    WorkSpec,
)
from passish_api.domain.assignment import (
    AssignmentRejected,
    AssignmentRejection,
    AssignmentStatus,
    Delivery,
    Outcome,
    PriorityClass,
    WorkKind,
)
from passish_api.domain.mission import (
    Command,
    EdgeKind,
    ExplicitOrigin,
    Mission,
    MissionLimits,
    MissionPlan,
    MissionRef,
    MissionScope,
    MissionState,
    PlanEdge,
    PlanTask,
    PolicyOrigin,
)
from passish_api.domain.registry import EntityKind, ErrorCode
from passish_api.domain.resources import BudgetLevel, ResourceKind, ResourceRejected, Resources
from psycopg import sql

from tests.postgres_support import Database, provision_database
from tests.test_mission_postgres import approval, plan

S = MissionState
T0 = datetime(2026, 12, 15, 9, 0, tzinfo=UTC)
LIMITS = MissionLimits(3, 4, 9, 3, 3, 2, timedelta(hours=1))
SLOT = Resources.of({ResourceKind.WORKER_SLOTS: 1, ResourceKind.BROWSER_SLOTS: 1})


def m(result: AdmissionResult | MissionResult) -> Mission:
    assert result.mission is not None
    return result.mission


def res(**amounts: int) -> Resources:
    return Resources.of({ResourceKind(k): v for k, v in amounts.items()})


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta: float) -> None:
        self.now += timedelta(**delta)


class Runtime:
    """Deterministic in-process runtime port; records what it was asked to run."""

    def __init__(self, answer: bool | Exception = True) -> None:
        self.answer = answer
        self.requests: list[DispatchRequest] = []

    def deliver(self, request: DispatchRequest) -> bool:
        self.requests.append(request)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


class World:
    """Shop and booking in one organization, plus an unrelated organization's shop."""

    def __init__(self, database: Database, settings: AdmissionSettings | None = None) -> None:
        self.database = database
        registry = RegistryService(PostgresStore(database.runtime_url))
        suffix = uuid4().hex
        self.owner = Principal("owner-" + suffix, True)
        self.second_owner = Principal("owner2-" + suffix)
        self.reader = Principal("reader-" + suffix)
        self.other = Principal("other-" + suffix, True)
        self.org = registry.create_organization(
            self.owner, Registration("org-" + suffix, "Synthetic"), "seed"
        ).entity_id
        self.shop, self.booking = (
            registry.register(
                self.owner, EntityKind.PRODUCT, self.org, None, Registration(k, k.title()), "seed"
            ).entity_id
            for k in ("shop", "booking")
        )
        self.env = {
            product: registry.register(
                self.owner,
                EntityKind.ENVIRONMENT,
                self.org,
                product,
                Registration("staging", "Staging"),
                "seed",
            ).entity_id
            for product in (self.shop, self.booking)
        }
        self.org2 = registry.create_organization(
            self.other, Registration("org2-" + suffix, "Synthetic Two"), "seed"
        ).entity_id
        self.shop2 = registry.register(
            self.other, EntityKind.PRODUCT, self.org2, None, Registration("shop", "Shop"), "seed"
        ).entity_id
        self.env[self.shop2] = registry.register(
            self.other,
            EntityKind.ENVIRONMENT,
            self.org2,
            self.shop2,
            Registration("staging", "Staging"),
            "seed",
        ).entity_id
        with psycopg.connect(database.admin_url) as conn:
            for principal, role in ((self.second_owner, "owner"), (self.reader, "reader")):
                conn.execute(
                    "INSERT INTO memberships (organization_id, principal_id, role) "
                    "VALUES (%s, %s, %s)",
                    (self.org, principal.principal_id, role),
                )
        self.clock = Clock()
        self.settings = settings or AdmissionSettings()
        self.service = self.make_service()
        # Budgets: organization 6 slots shared; each product 4; 1 slot kept for cleanup.
        for product in (self.shop, self.booking):
            self.budget(BudgetLevel.PRODUCT, product, res(worker_slots=4, browser_slots=4))
        self.budget(
            BudgetLevel.ORGANIZATION,
            self.shop,
            res(worker_slots=6, browser_slots=6),
            res(worker_slots=1, browser_slots=1),
        )
        self.service.configure_budget(
            self.other,
            self.org2,
            self.shop2,
            BudgetLevel.ORGANIZATION,
            res(worker_slots=4, browser_slots=4),
        )
        self.service.configure_budget(
            self.other,
            self.org2,
            self.shop2,
            BudgetLevel.PRODUCT,
            res(worker_slots=4, browser_slots=4),
        )
        for product in (self.shop, self.booking, self.shop2):
            self.ready(product)
        self.workers = {
            "shop": self.worker("w-shop", [self.shop]),
            "both": self.worker("w-both", [self.shop, self.booking]),
            "booking": self.worker("w-booking", [self.booking]),
        }
        self.service.register_worker(
            self.other,
            self.org2,
            self.shop2,
            Worker("w-other", frozenset({str(self.shop2)}), frozenset({"browser"}), True),
        )

    def make_service(self) -> AdmissionService:
        return wire(PostgresAdmissionStore(self.database.runtime_url), self.settings, self.clock)

    def org_of(self, product: UUID) -> UUID:
        return self.org2 if product == self.shop2 else self.org

    def principal_for(self, product: UUID) -> Principal:
        return self.other if product == self.shop2 else self.owner

    def budget(
        self,
        level: BudgetLevel,
        product: UUID,
        capacity: Resources,
        cleanup: Resources | None = None,
    ) -> None:
        self.service.configure_budget(
            self.owner, self.org, product, level, capacity, cleanup or Resources()
        )

    def ready(self, product: UUID, revision: str = "r7", fingerprint: str = "fp-1") -> None:
        self.service.record_readiness(
            self.org_of(product),
            product,
            Readiness(
                str(self.env[product]),
                revision,
                fingerprint,
                True,
                self.clock.now + timedelta(days=1),
            ),
        )

    def worker(self, worker_id: str, products: list[UUID]) -> str:
        worker_id = f"{worker_id}-{uuid4().hex[:6]}"
        self.service.register_worker(
            self.owner,
            self.org,
            products[0],
            Worker(worker_id, frozenset(map(str, products)), frozenset({"browser"}), True),
        )
        return worker_id

    def work(
        self,
        product: UUID,
        objective: str = "Checkout regression on synthetic release r7",
        kind: WorkKind = WorkKind.REGRESSION,
        priority: PriorityClass = PriorityClass.STANDARD,
        actions: frozenset[str] = frozenset({"submit_order"}),
        target: str = "r7",
    ) -> WorkSpec:
        return WorkSpec(
            objective,
            target,
            str(self.env[product]),
            "browser-default",
            frozenset({"order_record"}),
            actions,
            frozenset({"browser"}),
            kind,
            priority,
            SLOT,
            res(worker_slots=3, browser_slots=3),
            LIMITS,
        )

    def admit(
        self,
        product: UUID,
        key: str = "admit-1",
        work: WorkSpec | None = None,
        fresh: bool = False,
        principal: Principal | None = None,
    ) -> AdmissionResult:
        return self.service.admit(
            principal or self.principal_for(product),
            self.org_of(product),
            product,
            key,
            {"work": encode_work(work or self.work(product)), "fresh": fresh},
        )

    def preview(self, product: UUID, key: str = "admit-1") -> AdmissionPreview:
        return self.service.preview(
            self.principal_for(product),
            self.org_of(product),
            product,
            key,
            {"work": encode_work(self.work(product)), "fresh": False},
        )

    def run(
        self, result: MissionResult | AdmissionResult, command: Command, arguments: Any = None
    ) -> MissionResult:
        assert result.mission is not None
        scope = m(result).ref.scope
        product = UUID(scope.product_id)
        return self.service.missions.command(
            self.principal_for(product),
            UUID(scope.organization_id),
            product,
            UUID(m(result).ref.mission_id),
            uuid4().hex,
            command,
            m(result).revision,
            arguments or {},
        )

    def queue(
        self, result: MissionResult | AdmissionResult, submitted: dict[str, Any] | None = None
    ) -> MissionResult:
        current = self.run(result, Command.BEGIN_PLANNING)
        current = self.run(current, Command.SUBMIT_PLAN, {"plan": submitted or plan()})
        if m(current).state is S.AWAITING_APPROVAL:
            current = self.run(current, Command.APPROVE, approval())
        assert m(current).state is S.QUEUED
        return current

    def enqueue(self, result: MissionResult | AdmissionResult) -> list[str]:
        assert result.mission is not None
        ref = m(result).ref
        return self.service.enqueue(
            UUID(ref.scope.organization_id), UUID(ref.scope.product_id), UUID(ref.mission_id)
        )

    def mission(self, result: MissionResult | AdmissionResult | Lease) -> Any:
        if isinstance(result, Lease):
            scope, mission_id = result.scope, result.mission_id
        else:
            assert result.mission is not None
            scope, mission_id = m(result).ref.scope, m(result).ref.mission_id
        product = UUID(scope.product_id)
        return self.service.missions.get(
            self.principal_for(product), UUID(scope.organization_id), product, UUID(mission_id)
        )

    def claim(self, worker: str = "both", organization: UUID | None = None) -> Lease | None:
        return self.service.claim(organization or self.org, self.workers.get(worker, worker))

    def complete(self, lease: Lease, outcome: Outcome = Outcome.SUCCEEDED) -> CallbackResult:
        return self.service.complete(
            UUID(lease.scope.organization_id),
            UUID(lease.scope.product_id),
            lease.worker_id,
            lease.assignment_id,
            lease.generation,
            outcome,
        )

    def assignment(self, lease: Lease) -> Any:
        with self.service.store.transaction() as tx:
            return tx.assignment(lease.scope, lease.assignment_id, lock=False)

    def accounts(self, product: UUID) -> dict[tuple[str, str], dict[str, int]]:
        """Admin view of worker-slot rows: {(level, scope): {field: value}}."""

        with psycopg.connect(self.database.admin_url) as conn:
            rows = conn.execute(
                "SELECT level, scope_id, capacity, reserved, consumed, overrun "
                "FROM budget_accounts WHERE organization_id = %s AND kind = 'worker_slots' "
                "AND (product_id IS NULL OR product_id = %s)",
                (self.org_of(product), product),
            ).fetchall()
        return {
            (r[0], str(r[1])): dict(
                zip(("capacity", "reserved", "consumed", "overrun"), r[2:], strict=True)
            )
            for r in rows
        }

    def count(self, table: str, where: str = "TRUE", params: tuple[object, ...] = ()) -> int:
        with psycopg.connect(self.database.admin_url) as conn:
            row = conn.execute(
                sql.SQL("SELECT count(*) FROM {} WHERE " + where).format(  # ty: ignore[invalid-argument-type]
                    sql.Identifier(table)
                ),
                params,
            ).fetchone()
        assert row is not None
        return int(row[0])

    def reservation_status(self, product: UUID, reservation_id: str) -> str:
        with psycopg.connect(self.database.admin_url) as conn:
            row = conn.execute(
                "SELECT status FROM reservations WHERE organization_id = %s "
                "AND product_id = %s AND reservation_id = %s",
                (self.org_of(product), product, reservation_id),
            ).fetchone()
        assert row is not None
        return str(row[0])

    def log(self, event_type: str) -> list[dict[str, Any]]:
        with psycopg.connect(self.database.admin_url) as conn:
            return [
                r[0]
                for r in conn.execute(
                    "SELECT detail FROM admission_log WHERE organization_id IN (%s, %s) "
                    "AND event_type = %s ORDER BY position",
                    (self.org, self.org2, event_type),
                ).fetchall()
            ]

    def terms(
        self,
        product: UUID,
        mode: PolicyMode = PolicyMode.APPROVAL_REQUIRED,
        work: WorkSpec | None = None,
        cooldown: timedelta = timedelta(0),
        cap: int = 5,
        triggers: frozenset[TriggerKind] = frozenset({TriggerKind.RELEASE_EVENT}),
        interval: timedelta | None = None,
    ) -> PolicyTerms:
        return PolicyTerms(
            mode,
            triggers,
            work or self.work(product),
            cooldown,
            cap,
            timedelta(hours=1),
            res(worker_slots=10, browser_slots=10),
            T0 + timedelta(days=30),
            interval,
        )

    def policy(self, product: UUID, policy_id: str = "release-check", **terms: Any) -> str:
        self.service.put_policy(
            self.principal_for(product),
            self.org_of(product),
            product,
            policy_id,
            self.terms(product, **terms),
            None,
            f"create-{policy_id}",
        )
        return policy_id

    def set_status(self, product: UUID, policy_id: str, status: PolicyStatus) -> Any:
        with self.service.store.transaction() as tx:
            current = tx.policy(MissionScope(str(self.org_of(product)), str(product)), policy_id)
        assert current is not None
        return self.service.set_policy_status(
            self.principal_for(product),
            self.org_of(product),
            product,
            policy_id,
            status,
            current.version,
            f"status-{uuid4()}",
        )

    def occur(
        self,
        product: UUID,
        policy_id: str = "release-check",
        occurrence: str = "release-r7",
        revision: int = 1,
        trigger: TriggerKind = TriggerKind.RELEASE_EVENT,
        scheduled_for: datetime | None = None,
        caused_by: str | None = None,
        dry_run: bool = False,
    ) -> Any:
        decide = self.service.preview_occurrence if dry_run else self.service.admit_occurrence
        return decide(
            self.org_of(product),
            product,
            {
                "policy_id": policy_id,
                "policy_revision": revision,
                "occurrence_id": occurrence,
                "trigger": trigger.value,
                "observed_at": encode_time(self.clock.now),
                "scheduled_for": None if scheduled_for is None else encode_time(scheduled_for),
                "caused_by_policy": caused_by,
            },
        )


@pytest.fixture(scope="module")
def database():
    with provision_database() as provisioned:
        yield provisioned


@pytest.fixture
def world(database: Database) -> World:
    return World(database)


def refused(code: AdmissionRejection, call: Callable[[], object]) -> None:
    with pytest.raises(AdmissionRejected) as error:
        call()
    assert error.value.code is code


def denied(code: ErrorCode, call: Callable[[], object]) -> None:
    with pytest.raises(ContractError) as error:
        call()
    assert error.value.code is code


def ready_to_claim(world: World, product: UUID, key: str, **work: Any) -> AdmissionResult:
    admitted = world.admit(product, key, world.work(product, **work), fresh=True)
    world.queue(admitted)
    assert world.enqueue(admitted)
    return admitted


ADMISSION_TABLES = (
    "missions",
    "mission_history",
    "mission_outbox",
    "mission_admissions",
    "admission_decisions",
    "work_assignments",
    "assignment_claims",
    "reservations",
    "usage_events",
    "admission_log",
    "mission_policies",
)


def snapshot(world: World) -> dict[str, int]:
    counts = {table: world.count(table) for table in ADMISSION_TABLES}
    with psycopg.connect(world.database.admin_url) as conn:
        row = conn.execute("SELECT sum(reserved), sum(consumed) FROM budget_accounts").fetchone()
    assert row is not None
    counts["reserved"], counts["consumed"] = int(row[0] or 0), int(row[1] or 0)
    return counts


# -- explicit admission -------------------------------------------------------------------


def test_explicit_vertical_slice_admits_claims_delivers_charges_and_evaluates(world: World):
    runtime = Runtime()
    preview = world.preview(world.shop)
    assert preview.outcome is AdmissionOutcome.CREATED and preview.blocked == ()
    admitted = world.admit(world.shop)
    assert admitted.outcome is AdmissionOutcome.CREATED
    assert admitted.mission is not None and m(admitted).state is S.CREATED
    assert admitted.work_fingerprint == preview.work_fingerprint
    assert admitted.mission.work_fingerprint == admitted.work_fingerprint
    queued = world.queue(admitted)
    # Nothing is reserved or leased during planning or approval.
    assert world.count("reservations") == 0 and world.claim() is None
    assert world.enqueue(queued) and world.enqueue(queued) == []  # Idempotent per task.
    lease = world.claim()
    assert lease is not None and lease.generation == 1
    assert world.mission(lease).state is S.RUNNING
    mission_id = lease.mission_id
    accounts = world.accounts(world.shop)
    for scope in ((str(world.org)), str(world.shop), mission_id):
        assert next(v for k, v in accounts.items() if k[1] == scope)["reserved"] == 1
    assert lease.assignment_id in world.service.deliver_pending(runtime)
    sent = next(r for r in runtime.requests if r.assignment_id == lease.assignment_id)
    assert sent.operation_key == lease.operation_key
    assert (sent.generation, sent.attempt, sent.worker_id) == (1, 1, lease.worker_id)
    assert world.assignment(lease).delivery is Delivery.DELIVERED
    usage = (
        world.org,
        world.shop,
        lease.worker_id,
        lease.reservation_id,
        "usage-1",
        res(worker_slots=1),
    )
    assert world.service.record_usage(*usage) is CallbackResult.ACCEPTED
    assert world.service.record_usage(*usage) is CallbackResult.DUPLICATE
    assert world.complete(lease) is CallbackResult.ACCEPTED
    assert world.complete(lease) is CallbackResult.DUPLICATE
    second = world.claim()
    assert second is not None and second.mission_id == mission_id
    assert second.operation_key.endswith(":order")
    world.service.deliver_pending(runtime)
    assert world.complete(second) is CallbackResult.ACCEPTED
    assert world.mission(lease).state is S.EVALUATING
    accounts = world.accounts(world.shop)
    assert all(v["reserved"] == 0 for v in accounts.values())
    org_account = accounts[("organization", str(world.org))]
    assert org_account["consumed"] == 1 and org_account["overrun"] == 0
    claims = world.log("assignment.claimed")
    assert [c["rule"] for c in claims] == ["priority_fair_share"] * 2
    assert all("queue_delay_s" in c and "product_weight" in c for c in claims)


def test_dry_run_writes_nothing_and_explains_blocked_prerequisites(world: World):
    world.budget(BudgetLevel.PRODUCT, world.booking, res(worker_slots=1, browser_slots=1))
    ready_to_claim(world, world.booking, "holder")
    assert world.claim("booking") is not None  # Holds the booking product's only slot.
    world.ready(world.booking, revision="r6")
    before = snapshot(world)
    preview = world.preview(world.booking, "dry")
    assert preview.estimate == SLOT and preview.coalesce_with is None
    assert preview.blocked == (
        "target_revision_mismatch",
        "budget:product:browser_slots,worker_slots",
    )
    after = snapshot(world)
    assert after == before
    # The dry run itself records nothing: a real admission with the key still creates.
    assert world.admit(world.booking, "dry").outcome is AdmissionOutcome.CREATED
    occurrence_preview = world.occur(world.shop, world.policy(world.shop), dry_run=True)
    assert occurrence_preview.outcome is AdmissionOutcome.SUPPRESSED  # Policies start off.
    assert world.count("admission_decisions", "origin_key LIKE 'policy|%%'") == 0


def test_dry_run_transaction_is_read_only_negative_control(world: World):
    store = PostgresAdmissionStore(world.database.runtime_url)
    with pytest.raises(ContractError) as error:
        with store.transaction(read_only=True) as tx:
            tx.log(MissionScope(str(world.org), str(world.shop)), None, "probe.write", {})
    assert error.value.code is ErrorCode.UNAVAILABLE
    assert world.count("admission_log", "event_type = 'probe.write'") == 0


def test_replay_conflict_scope_and_server_derived_fingerprint(world: World):
    first = world.admit(world.shop, "replayed")
    queued = world.queue(first)
    assert world.admit(world.shop, "replayed") == first  # Original answer after changes.
    assert m(queued).revision > m(first).revision
    changed = world.work(world.shop, objective="Another objective")
    refused(
        AdmissionRejection.REQUEST_CONFLICT, lambda: world.admit(world.shop, "replayed", changed)
    )
    denied(ErrorCode.FORBIDDEN, lambda: world.admit(world.shop, "r", principal=world.reader))
    denied(ErrorCode.NOT_FOUND, lambda: world.admit(world.shop, "r", principal=world.other))
    denied(
        ErrorCode.NOT_FOUND,
        lambda: world.service.admit(
            world.other,
            world.org,
            world.shop,
            "x",
            {"work": encode_work(world.work(world.shop)), "fresh": False},
        ),
    )
    # Callers cannot supply the work fingerprint or a grant.
    for extra in ({"work_fingerprint": "chosen"}, {"granted_actions": ["submit_order"]}):
        document = {"work": encode_work(world.work(world.shop)), "fresh": False, **extra}
        with pytest.raises(Exception) as error:
            world.service.admit(world.owner, world.org, world.shop, "extra", document)
        assert "unknown field" in str(error.value)
    other = world.admit(world.shop2, "replayed")  # Equal key, other organization.
    assert m(other).ref.scope != m(first).ref.scope
    assert other.work_fingerprint != first.work_fingerprint
    refused(
        AdmissionRejection.UNKNOWN_ENVIRONMENT,
        lambda: world.admit(world.shop, "wrong-env", world.work(world.booking)),
    )


def test_default_deny_without_configured_budget_or_capacity(world: World):
    huge = replace(
        world.work(world.shop),
        estimate=res(worker_slots=6, browser_slots=1),
        mission_budget=res(worker_slots=6, browser_slots=1),
    )
    refused(AdmissionRejection.CAPACITY_EXCEEDED, lambda: world.admit(world.shop, "huge", huge))
    tokens = replace(world.work(world.shop), estimate=res(tokens=1), mission_budget=res(tokens=1))
    refused(AdmissionRejection.CAPACITY_EXCEEDED, lambda: world.admit(world.shop, "tok", tokens))


def test_coalescing_preserves_origins_visibility_and_replay(world: World):
    first = world.admit(world.shop, "a")
    joined = world.admit(world.shop, "b", principal=world.second_owner)
    assert joined.outcome is AdmissionOutcome.COALESCED
    assert m(joined).ref == m(first).ref
    assert len(m(joined).origins) == 2
    assert [o.principal_id for o in m(joined).origins if isinstance(o, ExplicitOrigin)] == [
        world.owner.principal_id,
        world.second_owner.principal_id,
    ]
    assert world.admit(world.shop, "b", principal=world.second_owner) == joined
    fresh = world.admit(world.shop, "c", fresh=True)
    assert fresh.outcome is AdmissionOutcome.CREATED and m(fresh).ref != m(first).ref
    # An approval-required policy has the same authority, so its occurrence joins too.
    world.policy(world.shop)
    world.set_status(world.shop, "release-check", PolicyStatus.ENABLED)
    occurred = world.occur(world.shop)
    assert occurred.outcome is AdmissionOutcome.COALESCED
    assert m(occurred).ref in (m(first).ref, m(fresh).ref)
    assert {o.kind for o in m(occurred).origins} == {"explicit", "policy"}
    # A preauthorized grant is different authority: never coalesced with explicit work.
    world.policy(world.shop, "granted", mode=PolicyMode.PREAUTHORIZED)
    world.set_status(world.shop, "granted", PolicyStatus.ENABLED)
    granted = world.occur(world.shop, "granted", "release-r7")
    assert granted.outcome is AdmissionOutcome.CREATED
    assert granted.work_fingerprint != first.work_fingerprint
    # Running work is no longer pending and is not joined.
    world.queue(granted)
    world.enqueue(granted)
    assert world.claim() is not None
    again = world.occur(world.shop, "granted", "release-r7-again")
    assert again.outcome is AdmissionOutcome.CREATED and m(again).ref != m(granted).ref


def test_concurrent_equivalent_admissions_coalesce(world: World):
    barrier = Barrier(4)

    def admit(n: int) -> AdmissionResult:
        service = world.make_service()
        barrier.wait()
        return service.admit(
            world.owner,
            world.org,
            world.booking,
            f"same-work-{n}",
            {"work": encode_work(world.work(world.booking)), "fresh": False},
        )

    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(admit, range(4)))
    assert sorted(r.outcome for r in results).count(AdmissionOutcome.CREATED) == 1
    assert len({m(r).ref for r in results}) == 1
    final = world.mission(results[0])
    assert len(final.origins) == 4


# -- policies -----------------------------------------------------------------------------


def test_policy_is_opt_in_deduplicated_and_records_reasons(world: World):
    world.policy(world.booking, cooldown=timedelta(minutes=30), cap=1)
    off = world.occur(world.booking, occurrence="o1")
    assert (off.outcome, off.reason) == (AdmissionOutcome.SUPPRESSED, "policy_not_enabled")
    assert world.occur(world.booking, occurrence="o1") == off  # Redelivery replays.
    world.clock.advance(seconds=1)
    refused(
        AdmissionRejection.REQUEST_CONFLICT, lambda: world.occur(world.booking, occurrence="o1")
    )
    world.set_status(world.booking, "release-check", PolicyStatus.ENABLED)
    created = world.occur(world.booking, occurrence="o2")
    assert created.outcome is AdmissionOutcome.CREATED and created.mission is not None
    origin = m(created).origins[0]
    assert isinstance(origin, PolicyOrigin)
    assert (origin.policy_id, origin.policy_revision, origin.occurrence_id) == (
        "release-check",
        1,
        "o2",
    )
    assert world.occur(world.booking, occurrence="o2") == created
    stale = world.occur(world.booking, occurrence="o3", revision=2)
    assert (stale.outcome, stale.reason) == (AdmissionOutcome.REJECTED, "policy_revision_stale")
    loop = world.occur(world.booking, occurrence="o4", caused_by="release-check")
    assert (loop.outcome, loop.reason) == (AdmissionOutcome.SUPPRESSED, "self_triggered")
    cool = world.occur(world.booking, occurrence="o5")
    assert (cool.outcome, cool.reason) == (AdmissionOutcome.DEFERRED, "cooldown")
    world.clock.advance(minutes=31)
    capped = world.occur(world.booking, occurrence="o6")
    assert (capped.outcome, capped.reason) == (AdmissionOutcome.DEFERRED, "concurrency_cap")
    wrong = world.occur(world.booking, occurrence="o7", trigger=TriggerKind.KNOWLEDGE_GAP)
    assert (wrong.outcome, wrong.reason) == (AdmissionOutcome.REJECTED, "trigger_not_allowed")
    decisions = world.count(
        "admission_decisions", "product_id = %s AND origin_key LIKE 'policy|%%'", (world.booking,)
    )
    assert decisions == 7
    world.set_status(world.booking, "release-check", PolicyStatus.SUSPENDED)
    paused = world.occur(world.booking, occurrence="o8")
    assert (paused.outcome, paused.reason) == (AdmissionOutcome.SUPPRESSED, "policy_not_enabled")
    assert world.mission(created).state is S.CREATED  # Suspension does not cancel work.
    world.policy(world.shop, "observe", mode=PolicyMode.OBSERVE_ONLY)
    world.set_status(world.shop, "observe", PolicyStatus.ENABLED)
    proposal = world.occur(world.shop, "observe")
    assert (proposal.outcome, proposal.mission) == (AdmissionOutcome.PROPOSED, None)
    denied(ErrorCode.NOT_FOUND, lambda: world.occur(world.shop2, "observe"))


def test_missed_schedule_intervals_coalesce_into_one_assessment(world: World):
    world.policy(
        world.shop,
        "hourly",
        triggers=frozenset({TriggerKind.SCHEDULE}),
        interval=timedelta(hours=1),
        work=world.work(world.shop, objective="Hourly checkout probe"),
    )
    world.set_status(world.shop, "hourly", PolicyStatus.ENABLED)
    world.clock.advance(hours=5)  # Downtime: four intervals were missed.
    outcomes = [
        world.occur(
            world.shop,
            "hourly",
            f"tick-{h}",
            trigger=TriggerKind.SCHEDULE,
            scheduled_for=T0 + timedelta(hours=h),
        )
        for h in range(1, 5)
    ]
    assert [o.outcome for o in outcomes] == [AdmissionOutcome.CREATED] + [
        AdmissionOutcome.SUPPRESSED
    ] * 3
    assert {o.reason for o in outcomes[1:]} == {"missed_interval"}


def test_preauthorized_grant_and_revision_cannot_silently_expand(world: World):
    world.policy(world.shop, "granted", mode=PolicyMode.PREAUTHORIZED)
    world.set_status(world.shop, "granted", PolicyStatus.ENABLED)
    admitted = world.occur(world.shop, "granted", "g1")
    planned = world.run(admitted, Command.BEGIN_PLANNING)
    queued = world.run(planned, Command.SUBMIT_PLAN, {"plan": plan()})
    assert m(queued).state is S.QUEUED and m(queued).approval is None
    # A revision that widens the grant is suspended until an owner re-enables it.
    wider = world.work(world.shop, actions=frozenset({"submit_order", "refund_order"}))
    revised = world.service.put_policy(
        world.owner,
        world.org,
        world.shop,
        "granted",
        world.terms(world.shop, PolicyMode.PREAUTHORIZED, wider),
        2,  # Control version after create (1) and enable (2).
        "widen",
    )
    assert revised.revision == 2 and revised.status is PolicyStatus.SUSPENDED
    assert revised.version == 3
    # The earlier mission's grant was for revision 1 and no longer preauthorizes plans.
    second = world.occur(world.shop, "granted", "g1-second-admission", revision=1)
    assert second.outcome is AdmissionOutcome.REJECTED
    other = world.admit(world.shop, "explicit-same-work", fresh=True)
    planned = world.run(other, Command.BEGIN_PLANNING)
    assert world.run(planned, Command.SUBMIT_PLAN, {"plan": plan()}).mission.state is (
        S.AWAITING_APPROVAL
    )
    denied(
        ErrorCode.FORBIDDEN,
        lambda: world.service.put_policy(
            world.reader, world.org, world.shop, "p", world.terms(world.shop), None, "k"
        ),
    )


def test_revocation_fences_policy_only_work_and_keeps_explicit_authority(world: World):
    world.policy(world.shop, "granted", mode=PolicyMode.PREAUTHORIZED, cap=5)
    world.set_status(world.shop, "granted", PolicyStatus.ENABLED)
    fenced = world.occur(world.shop, "granted", "g1")
    world.queue(fenced)
    world.enqueue(fenced)
    lease = world.claim("shop")
    assert lease is not None and lease.mission_id == m(fenced).ref.mission_id
    # A second, approval-required policy shares work with an explicit request.
    world.policy(world.booking, "joint")
    world.set_status(world.booking, "joint", PolicyStatus.ENABLED)
    explicit = world.admit(world.booking, "explicit")
    joint = world.occur(world.booking, "joint", "j1")
    assert m(joint).ref == m(explicit).ref
    world.set_status(world.shop, "granted", PolicyStatus.REVOKED)
    world.set_status(world.booking, "joint", PolicyStatus.REVOKED)
    assert world.mission(fenced).state is S.CANCELLING
    assert world.assignment(lease).status is AssignmentStatus.CANCELLED
    assert world.accounts(world.shop)[("product", str(world.shop))]["reserved"] == 0
    assert world.mission(explicit).state is S.CREATED  # The explicit origin still authorizes.
    refused(
        AdmissionRejection.POLICY_STATE,
        lambda: world.set_status(world.shop, "granted", PolicyStatus.ENABLED),
    )
    revoked = world.occur(world.shop, "granted", "g2")
    assert (revoked.outcome, revoked.reason) == (AdmissionOutcome.REJECTED, "policy_revoked")
    assert lease.assignment_id not in world.service.deliver_pending(Runtime())


# -- claims, leases and fencing ---------------------------------------------------------


def test_simultaneous_workers_never_duplicate_an_allocation(world: World):
    for n in range(3):
        ready_to_claim(world, world.shop, f"race-{n}")
    workers = [world.worker(f"racer{n}", [world.shop]) for n in range(8)]
    barrier = Barrier(len(workers))

    def claim(worker_id: str) -> Lease | None:
        service = world.make_service()
        barrier.wait()
        return service.claim(world.org, worker_id)

    with ThreadPoolExecutor(len(workers)) as pool:
        leases = [lease for lease in pool.map(claim, workers) if lease is not None]
    assert len(leases) == 3
    assert len({lease.assignment_id for lease in leases}) == 3
    assert world.count("assignment_claims", "organization_id = %s", (world.org,)) == 3
    assert world.accounts(world.shop)[("product", str(world.shop))]["reserved"] == 3


def test_competing_products_cannot_overspend_shared_organization_quota(world: World):
    world.budget(
        BudgetLevel.ORGANIZATION,
        world.shop,
        res(worker_slots=4, browser_slots=4),
        res(worker_slots=1, browser_slots=1),
    )
    for n in range(3):
        ready_to_claim(world, world.shop, f"shop-{n}")
        ready_to_claim(world, world.booking, f"booking-{n}")
    workers = [world.worker(f"q{n}", [world.shop, world.booking]) for n in range(6)]
    barrier = Barrier(len(workers))

    def claim(worker_id: str) -> Lease | None:
        service = world.make_service()
        barrier.wait()
        return service.claim(world.org, worker_id)

    with ThreadPoolExecutor(len(workers)) as pool:
        leases = [lease for lease in pool.map(claim, workers) if lease is not None]
    assert len(leases) == 3  # 4 slots minus 1 protected for cleanup.
    organization = world.accounts(world.shop)[("organization", str(world.org))]
    assert organization["reserved"] == 3 and organization["capacity"] == 4
    # Negative control: the database itself rejects overspend by the runtime role.
    with psycopg.connect(world.database.runtime_url) as conn:
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(
                "UPDATE budget_accounts SET reserved = capacity + 1 WHERE organization_id = %s "
                "AND level = 'organization' AND kind = 'worker_slots'",
                (world.org,),
            )


def test_reservation_waits_for_concurrent_account_holder_instead_of_losing_update(
    world: World,
):
    world.budget(
        BudgetLevel.ORGANIZATION,
        world.shop,
        res(worker_slots=4, browser_slots=4),
        res(worker_slots=1, browser_slots=1),
    )
    ready_to_claim(world, world.shop, "locked")
    service = world.make_service()
    with psycopg.connect(world.database.admin_url) as holder:
        # A concurrent holder takes the remaining work capacity but has not committed yet.
        holder.execute(
            "UPDATE budget_accounts SET reserved = 3 WHERE organization_id = %s "
            "AND level = 'organization' AND kind = 'worker_slots'",
            (world.org,),
        )
        with ThreadPoolExecutor(1) as pool:
            pending = pool.submit(service.claim, world.org, world.worker("blocked", [world.shop]))
            with psycopg.connect(world.database.admin_url, autocommit=True) as observer:
                for _ in range(500):
                    waiting = observer.execute(
                        "SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' "
                        "AND datname = current_database()"
                    ).fetchone()
                    if waiting is not None and waiting[0] > 0:
                        break
                    observer.execute("SELECT pg_sleep(0.01)")
                else:
                    pytest.fail("claim never waited for the account holder")
            holder.commit()
            # The claim re-reads the committed holding: no work capacity remains.
            assert pending.result(timeout=30) is None
    organization = world.accounts(world.shop)[("organization", str(world.org))]
    assert organization["reserved"] == 3


def test_cleanup_capacity_survives_work_exhaustion(world: World):
    world.budget(
        BudgetLevel.ORGANIZATION,
        world.shop,
        res(worker_slots=2, browser_slots=2),
        res(worker_slots=1, browser_slots=1),
    )
    first = ready_to_claim(world, world.shop, "c1")
    ready_to_claim(world, world.shop, "c2")
    assert world.claim() is not None
    assert world.claim() is None  # Work cannot use the protected reserve.
    reservation = world.service.reserve_cleanup(
        world.org,
        world.shop,
        UUID(m(first).ref.mission_id),
        res(worker_slots=1),
        world.clock.now + timedelta(minutes=5),
    )
    organization = world.accounts(world.shop)[("organization", str(world.org))]
    assert organization["reserved"] == 2
    with pytest.raises(ResourceRejected):
        world.service.reserve_cleanup(
            world.org,
            world.shop,
            UUID(m(first).ref.mission_id),
            res(worker_slots=1),
            world.clock.now + timedelta(minutes=5),
        )
    world.service.release(world.org, world.shop, reservation)
    world.service.release(world.org, world.shop, reservation)  # Released once.
    assert world.accounts(world.shop)[("organization", str(world.org))]["reserved"] == 1


def test_lease_expiry_fences_stale_workers_and_requeues_unsent_work(world: World):
    ready_to_claim(world, world.shop, "lease")
    lease = world.claim("shop")
    assert lease is not None
    world.clock.advance(minutes=3)
    with pytest.raises(AssignmentRejected) as error:
        world.service.heartbeat(world.org, world.shop, lease.worker_id, lease.assignment_id, 1)
    assert error.value.code is AssignmentRejection.LEASE_EXPIRED
    assert world.service.expire() >= 1
    requeued = world.assignment(lease)
    assert requeued.status is AssignmentStatus.ELIGIBLE and requeued.delivery is Delivery.NONE
    assert world.accounts(world.shop)[("product", str(world.shop))]["reserved"] == 0
    # The same worker reclaims: only the generation separates the old and new claim.
    replacement = world.claim("shop")
    assert replacement is not None and replacement.generation == 2
    assert replacement.worker_id == lease.worker_id
    assert replacement.operation_key == lease.operation_key
    # The old holder's callbacks are recorded as late observations, never applied.
    assert world.complete(lease) is CallbackResult.STALE
    observed = world.log("assignment.late_observation")
    assert observed[-1]["generation"] == 1 and observed[-1]["current_generation"] == 2
    with pytest.raises(AssignmentRejected):
        world.service.heartbeat(world.org, world.shop, lease.worker_id, lease.assignment_id, 1)
    assert (
        world.service.heartbeat(
            world.org, world.shop, replacement.worker_id, replacement.assignment_id, 2
        )
        > world.clock.now
    )


def test_expired_lease_after_send_is_uncertain_and_never_reassigned(world: World):
    ready_to_claim(world, world.shop, "uncertain")
    lease = world.claim("shop")
    assert lease is not None
    assert world.service.deliver_pending(Runtime(TimeoutError("no receipt"))) == []
    assert world.assignment(lease).delivery is Delivery.UNKNOWN
    world.clock.advance(minutes=3)
    world.service.expire()
    uncertain = world.assignment(lease)
    assert uncertain.status is AssignmentStatus.UNCERTAIN
    assert world.mission(lease).state is S.RECOVERING and world.mission(lease).unknown_effect
    assert world.claim("both") is None
    # The hold is retained while the effect is unknown (#46 settles it).
    assert world.accounts(world.shop)[("product", str(world.shop))]["reserved"] == 1
    world.clock.advance(hours=1)
    world.service.expire()
    assert world.accounts(world.shop)[("product", str(world.shop))]["reserved"] == 1
    assert world.complete(lease, Outcome.SUCCEEDED) is CallbackResult.STALE


def test_retry_attempt_and_elapsed_bounds(world: World):
    admitted = ready_to_claim(world, world.shop, "retry")
    first = world.claim("shop")
    assert first is not None
    assert world.complete(first, Outcome.FAILED_NO_EFFECT) is CallbackResult.ACCEPTED
    # The seed task allows one attempt; the no-effect failure cannot be retried.
    assert world.assignment(first).status is AssignmentStatus.FAILED
    # The successor can never run, so the mission moves to evaluation instead of hanging.
    assert world.mission(admitted).state is S.EVALUATING
    other = ready_to_claim(world, world.booking, "elapsed")
    world.clock.advance(hours=2)
    assert world.claim("booking") is None  # Past the mission's elapsed bound.
    assert world.mission(other).state is S.QUEUED


def test_unknown_outcome_from_worker_interrupts_instead_of_retrying(world: World):
    ready_to_claim(world, world.booking, "unknown")
    lease = world.claim("booking")
    assert lease is not None
    world.service.deliver_pending(Runtime())
    assert world.complete(lease, Outcome.EFFECT_UNKNOWN) is CallbackResult.ACCEPTED
    assert world.assignment(lease).status is AssignmentStatus.UNCERTAIN
    assert world.mission(lease).state is S.RECOVERING
    assert world.claim("booking") is None


def test_cancellation_fences_unsent_work_and_stops_started_work(world: World):
    sent = ready_to_claim(world, world.shop, "sent")
    sent_lease = world.claim("shop")
    world.service.deliver_pending(Runtime())
    unsent = ready_to_claim(world, world.shop, "unsent")
    unsent_lease = world.claim("shop")
    assert sent_lease is not None and unsent_lease is not None
    for admitted in (sent, unsent):
        current = world.mission(admitted)
        world.service.missions.command(
            world.owner,
            world.org,
            world.shop,
            UUID(current.ref.mission_id),
            uuid4().hex,
            Command.CANCEL,
            current.revision,
            {"reason": {"code": "operator_request", "detail": ""}},
        )
        world.service.settle_mission(world.org, world.shop, UUID(current.ref.mission_id))
    assert world.assignment(unsent_lease).status is AssignmentStatus.CANCELLED
    stopped = world.assignment(sent_lease)
    assert stopped.status is AssignmentStatus.CLAIMED and stopped.stop_requested
    assert world.accounts(world.shop)[("product", str(world.shop))]["reserved"] == 1
    assert world.complete(sent_lease, Outcome.SUCCEEDED) is CallbackResult.ACCEPTED
    assert world.accounts(world.shop)[("product", str(world.shop))]["reserved"] == 0
    delivered = world.service.deliver_pending(Runtime())
    assert {sent_lease.assignment_id, unsent_lease.assignment_id}.isdisjoint(delivered)


def test_dispatch_rechecks_authority_expiry_and_fingerprint(world: World):
    runtime = Runtime()
    ready_to_claim(world, world.shop, "fingerprint")
    lease = world.claim("shop")
    assert lease is not None
    world.ready(world.shop, fingerprint="fp-2")  # Environment changed after the claim.
    assert lease.assignment_id not in world.service.deliver_pending(runtime)
    assert lease.assignment_id not in {r.assignment_id for r in runtime.requests}
    assert world.assignment(lease).status is AssignmentStatus.CANCELLED
    assert world.log("assignment.stopped")[-1]["reason"] == "fingerprint_changed"
    world.ready(world.shop)
    ready_to_claim(world, world.booking, "approval-expiry")
    lease = world.claim("booking")
    assert lease is not None
    world.clock.advance(minutes=31)  # The approval expired between claim and delivery.
    assert lease.assignment_id not in world.service.deliver_pending(runtime)
    assert world.log("assignment.stopped")[-1]["reason"] == "approval_expired"


def test_claim_rechecks_current_membership(world: World):
    ready_to_claim(world, world.booking, "demoted")
    with psycopg.connect(world.database.admin_url) as conn:
        conn.execute(
            "UPDATE memberships SET role = 'reader' WHERE organization_id = %s "
            "AND principal_id = %s",
            (world.org, world.owner.principal_id),
        )
    assert world.claim("booking") is None  # Neither the origin nor the approver authorizes.


def test_partial_failure_rolls_back_claim_reservation_and_mission_start(
    world: World, monkeypatch: pytest.MonkeyPatch
):
    admitted = ready_to_claim(world, world.shop, "fault")
    before = snapshot(world)

    def broken(self, *args, **kwargs):
        raise RuntimeError("reservation fault")

    monkeypatch.setattr(PostgresAdmissionTransaction, "put_reservation", broken)
    with pytest.raises(RuntimeError, match="reservation fault"):
        world.claim("shop")
    monkeypatch.undo()
    assert snapshot(world) == before
    assert world.mission(admitted).state is S.QUEUED
    lease = world.claim("shop")
    assert lease is not None and lease.generation == 1


def test_restart_resumes_from_durable_state(world: World):
    ready_to_claim(world, world.booking, "restart")
    lease = world.claim("booking")
    assert lease is not None
    world.service = world.make_service()  # New store and service; nothing in memory.
    assert lease.assignment_id in world.service.deliver_pending(Runtime())
    world.service = world.make_service()
    assert world.complete(lease) is CallbackResult.ACCEPTED
    assert world.complete(lease) is CallbackResult.DUPLICATE


def test_scope_isolation_for_workers_usage_and_equal_identities(world: World):
    ready_to_claim(world, world.booking, "isolated")
    assert world.claim("shop") is None  # Shop-only worker never sees booking work.
    denied(ErrorCode.FORBIDDEN, lambda: world.service.claim(world.org2, world.workers["both"]))
    denied(ErrorCode.FORBIDDEN, lambda: world.service.claim(world.org, "w-other"))
    lease = world.claim("booking")
    assert lease is not None
    denied(
        ErrorCode.FORBIDDEN,
        lambda: world.service.record_usage(
            world.org, world.booking, world.workers["shop"], lease.reservation_id, "u", SLOT
        ),
    )
    denied(
        ErrorCode.NOT_FOUND,
        lambda: world.service.record_usage(
            world.org, world.shop, world.workers["shop"], lease.reservation_id, "u", SLOT
        ),
    )
    with pytest.raises(AssignmentRejected) as error:
        world.service.heartbeat(
            world.org, world.booking, world.workers["both"], lease.assignment_id, 1
        )
    assert error.value.code is AssignmentRejection.WRONG_WORKER
    denied(
        ErrorCode.FORBIDDEN,
        lambda: world.service.heartbeat(
            world.org, world.booking, "intruder", lease.assignment_id, 1
        ),
    )
    # A worker of another organization is refused before any lookup in that scope.
    denied(
        ErrorCode.FORBIDDEN,
        lambda: world.service.complete(
            world.org2, world.shop2, lease.worker_id, lease.assignment_id, 1, Outcome.SUCCEEDED
        ),
    )
    other = ready_to_claim(world, world.shop2, "isolated")
    assert world.service.claim(world.org2, "w-other") is not None
    assert world.mission(other).ref.scope.organization_id == str(world.org2)
    with psycopg.connect(world.database.admin_url) as conn:
        foreign = conn.execute(
            "SELECT count(*) FROM work_assignments WHERE organization_id = %s AND product_id = %s",
            (world.org, world.shop2),
        ).fetchone()
    assert foreign == (0,)


# -- fairness -----------------------------------------------------------------------------


def test_worker_and_system_callbacks_are_bounded_to_their_holder(world: World):
    ready_to_claim(world, world.shop, "holder")
    lease = world.claim("shop")
    assert lease is not None
    # A worker of the same product that never held the assignment cannot charge it.
    denied(
        ErrorCode.FORBIDDEN,
        lambda: world.service.record_usage(
            world.org, world.shop, world.workers["both"], lease.reservation_id, "u-x", SLOT
        ),
    )
    # Work holds are released only by settlement, cancellation or expiry.
    denied(
        ErrorCode.FORBIDDEN,
        lambda: world.service.release(world.org, world.shop, lease.reservation_id),
    )
    assert world.accounts(world.shop)[("product", str(world.shop))]["reserved"] == 1
    # No worker holds a cleanup reservation, so none can charge it.
    cleanup = world.service.reserve_cleanup(
        world.org, world.shop, UUID(lease.mission_id), SLOT, world.clock.now + timedelta(minutes=5)
    )
    denied(
        ErrorCode.FORBIDDEN,
        lambda: world.service.record_usage(
            world.org, world.shop, lease.worker_id, cleanup, "u-cleanup", SLOT
        ),
    )
    world.service.release(world.org, world.shop, cleanup)
    # Cleanup holds are bounded, so an abandoned hold cannot pin the reserve.
    with pytest.raises(ResourceRejected):
        world.service.reserve_cleanup(
            world.org,
            world.shop,
            UUID(lease.mission_id),
            SLOT,
            world.clock.now + world.settings.cleanup_hold_max + timedelta(seconds=1),
        )
    # A disabled worker can no longer renew or settle its lease.
    world.service.register_worker(
        world.owner,
        world.org,
        world.shop,
        Worker(lease.worker_id, frozenset({str(world.shop)}), frozenset({"browser"}), False),
    )
    denied(
        ErrorCode.FORBIDDEN,
        lambda: world.service.heartbeat(
            world.org, world.shop, lease.worker_id, lease.assignment_id, 1
        ),
    )
    denied(ErrorCode.FORBIDDEN, lambda: world.complete(lease))
    assert world.assignment(lease).status is AssignmentStatus.CLAIMED


def test_booking_exploration_is_served_under_sustained_shop_demand(database: Database):
    world = World(database, AdmissionSettings(scheduler=SchedulerConfig(exploration_window=4)))
    for budget_product in (world.shop, world.booking):
        world.budget(BudgetLevel.PRODUCT, budget_product, res(worker_slots=50, browser_slots=50))
    world.budget(BudgetLevel.ORGANIZATION, world.shop, res(worker_slots=100, browser_slots=100))
    for n in range(8):
        ready_to_claim(world, world.shop, f"shop-{n}", priority=PriorityClass.URGENT)
    world.clock.advance(minutes=1)
    ready_to_claim(
        world,
        world.booking,
        "explore",
        kind=WorkKind.EXPLORATION,
        priority=PriorityClass.BACKGROUND,
        objective="Booking availability probe",
    )
    picks = []
    for _ in range(6):
        lease = world.claim()
        assert lease is not None
        picks.append((lease.scope.product_id, lease.pick.rule.value))
        world.clock.advance(seconds=5)
    booking_at = [i for i, (product, _) in enumerate(picks) if product == str(world.booking)]
    assert booking_at and booking_at[0] < 4
    assert picks[booking_at[0]][1] == "protected_exploration"


def test_without_protected_share_urgent_shop_demand_starves_exploration(database: Database):
    """Negative control: the protection above is what serves booking, not chance."""

    world = World(
        database,
        AdmissionSettings(scheduler=SchedulerConfig(exploration_share=0, max_promotion=0)),
    )
    world.budget(BudgetLevel.PRODUCT, world.shop, res(worker_slots=50, browser_slots=50))
    world.budget(BudgetLevel.ORGANIZATION, world.shop, res(worker_slots=100, browser_slots=100))
    for n in range(6):
        ready_to_claim(world, world.shop, f"shop-{n}", priority=PriorityClass.URGENT)
    ready_to_claim(
        world,
        world.booking,
        "explore",
        kind=WorkKind.EXPLORATION,
        priority=PriorityClass.BACKGROUND,
        objective="Booking availability probe",
    )
    products = []
    for _ in range(6):
        lease = world.claim()
        assert lease is not None
        products.append(lease.scope.product_id)
    assert set(products) == {str(world.shop)}


def two_task_plan(*edges: PlanEdge) -> dict[str, Any]:
    tasks = (PlanTask("seed", 1), PlanTask("order", 2, frozenset({"submit_order"})))
    return encode_plan(MissionPlan(1, None, "checkout regression", tasks, edges, frozenset()))


def test_inadmissible_group_head_does_not_hide_other_groups(database: Database):
    world = World(database, AdmissionSettings(candidate_limit=1, candidate_page=1))
    ready_to_claim(world, world.shop, "stale-target")
    world.clock.advance(seconds=1)
    explore = ready_to_claim(
        world,
        world.booking,
        "explore",
        kind=WorkKind.EXPLORATION,
        priority=PriorityClass.BACKGROUND,
        objective="Booking availability probe",
    )
    world.ready(world.shop, revision="r8")  # The shop work targets r7: not admissible.
    lease = world.claim("both")
    assert lease is not None and lease.mission_id == m(explore).ref.mission_id


def test_inadmissible_prefix_does_not_starve_later_work_in_its_group(database: Database):
    world = World(database, AdmissionSettings(candidate_limit=1, candidate_page=1))
    world.ready(world.shop, revision="r8")
    for n in range(3):  # An older prefix that the environment cannot serve.
        ready_to_claim(world, world.shop, f"stale-{n}")
        world.clock.advance(seconds=1)
    current = ready_to_claim(world, world.shop, "current", target="r8")
    lease = world.claim("shop")
    assert lease is not None and lease.mission_id == m(current).ref.mission_id
    # A scan bound shorter than the prefix bounds the first call, then continues.
    bounded = replace(world.settings, candidate_scan_limit=2)
    service = wire(PostgresAdmissionStore(database.runtime_url), bounded, world.clock)
    later = ready_to_claim(world, world.shop, "current-2", target="r8")
    worker = world.worker("bounded", [world.shop])
    assert service.claim(world.org, worker) is None
    lease = service.claim(world.org, worker)
    assert lease is not None and lease.mission_id == m(later).ref.mission_id


def test_truncated_group_scans_continue_across_claims_and_wrap(database: Database):
    settings = AdmissionSettings(candidate_limit=1, candidate_page=1, candidate_scan_limit=2)
    world = World(database, settings)
    stale = []
    for n in range(2):  # Targets a revision the environment does not serve.
        stale.append(ready_to_claim(world, world.shop, f"r8-{n}", target="r8"))
        world.clock.advance(seconds=1)
    ready = ready_to_claim(world, world.shop, "r7")
    worker = world.worker("scanner", [world.shop])

    def claim() -> Lease | None:
        # A new service each time: the continuation is durable, not in memory.
        return world.make_service().claim(world.org, worker)

    assert claim() is None  # The first call examines only two rows.
    lease = claim()
    assert lease is not None and lease.mission_id == m(ready).ref.mission_id
    world.ready(world.shop, revision="r8")  # Rows behind the cursor become admissible.
    found = [claim(), claim()]  # The next claim wraps to the head and finds them at once.
    assert [lease.mission_id if lease else None for lease in found] == [
        m(result).ref.mission_id for result in stale
    ]  # Oldest first after the wrap.
    assert claim() is None
    # The prefix turns inadmissible again; a wrapped scan stays bounded per call.
    for n in range(3):
        ready_to_claim(world, world.shop, f"r9-{n}", target="r9")
        world.clock.advance(seconds=1)
    last = ready_to_claim(world, world.shop, "r8-last", target="r8")
    results = [claim() for _ in range(3)]
    assert results[0] is None  # Two inadmissible rows examined, then truncated.
    assert any(r is not None and r.mission_id == m(last).ref.mission_id for r in results)


def test_competing_workers_continue_their_own_scans_safely(database: Database):
    settings = AdmissionSettings(candidate_limit=2, candidate_page=1, candidate_scan_limit=2)
    world = World(database, settings)
    for n in range(2):
        ready_to_claim(world, world.shop, f"r8-{n}", target="r8")
        world.clock.advance(seconds=1)
    ready = []
    for n in range(2):
        ready.append(ready_to_claim(world, world.shop, f"r7-{n}"))
        world.clock.advance(seconds=1)
    workers = [world.worker(f"rival{n}", [world.shop]) for n in range(2)]
    barrier = Barrier(len(workers))

    def claim(worker_id: str) -> Lease | None:
        service = world.make_service()
        barrier.wait()
        return service.claim(world.org, worker_id)

    with ThreadPoolExecutor(len(workers)) as pool:
        assert list(pool.map(claim, workers)) == [None, None]  # Each scan is bounded.
        leases = list(pool.map(claim, workers))
    assert all(lease is not None for lease in leases)
    assert {lease.mission_id for lease in leases if lease} == {
        m(result).ref.mission_id for result in ready
    }
    assert world.count("scheduler_cursors", "organization_id = %s", (world.org,)) >= 2


@pytest.mark.parametrize("explorer", ["booking", "shop"])
def test_protected_exploration_stays_visible_beyond_an_eligible_shop_flood(
    database: Database, explorer: str
):
    world = World(database, AdmissionSettings(candidate_limit=2, candidate_page=2))
    explored = world.booking if explorer == "booking" else world.shop
    world.budget(BudgetLevel.PRODUCT, world.shop, res(worker_slots=50, browser_slots=50))
    world.budget(BudgetLevel.ORGANIZATION, world.shop, res(worker_slots=100, browser_slots=100))
    for n in range(6):
        ready_to_claim(world, world.shop, f"flood-{n}", priority=PriorityClass.URGENT)
    world.clock.advance(seconds=1)
    explore = ready_to_claim(
        world,
        explored,
        "explore",
        kind=WorkKind.EXPLORATION,
        priority=PriorityClass.BACKGROUND,
        objective="Availability probe",
    )
    lease = world.claim("both")
    assert lease is not None and lease.mission_id == m(explore).ref.mission_id
    assert lease.pick.rule.value == "protected_exploration"


def test_expiry_sweep_releases_holds_behind_a_retained_hold_once(database: Database):
    world = World(database, AdmissionSettings(sweep_limit=1))
    ready_to_claim(world, world.shop, "uncertain")
    lease = world.claim("shop")
    assert lease is not None
    assert world.service.deliver_pending(Runtime(False)) == []
    until = world.clock.now + timedelta(minutes=5)
    cleanup = world.service.reserve_cleanup(
        world.org, world.shop, UUID(lease.mission_id), res(worker_slots=1), until
    )
    other = ready_to_claim(world, world.shop2, "other-scope")
    other_cleanup = world.service.reserve_cleanup(
        world.org2, world.shop2, UUID(m(other).ref.mission_id), res(worker_slots=1), until
    )
    world.clock.advance(minutes=6)
    for _ in range(20):
        if world.service.expire() == 0:
            break
    assert world.assignment(lease).status is AssignmentStatus.UNCERTAIN
    assert world.reservation_status(world.shop, lease.reservation_id) == "active"
    assert world.reservation_status(world.shop, cleanup) == "released"
    assert world.reservation_status(world.shop2, other_cleanup) == "released"
    released = [e["reservation_id"] for e in world.log("reservation.released")]
    assert released.count(cleanup) == 1 and released.count(other_cleanup) == 1
    assert world.accounts(world.shop)[("product", str(world.shop))]["reserved"] == 1


def test_expired_holds_of_unswept_leases_are_released_once_by_the_lease_sweep(
    database: Database,
):
    world = World(database, AdmissionSettings(sweep_limit=1))
    leases = []
    for n in range(3):
        ready_to_claim(world, world.shop, f"unswept-{n}")
        lease = world.claim("shop")
        assert lease is not None
        leases.append(lease)
    world.clock.advance(minutes=3)
    world.service.expire()  # At most one lease per call; the others wait their turn.
    for lease in leases:
        if world.assignment(lease).status is AssignmentStatus.CLAIMED:
            # Still claimed, so the hold stays with the lease it protects.
            assert world.reservation_status(world.shop, lease.reservation_id) == "active"
    assert sum(world.assignment(lease).status is AssignmentStatus.CLAIMED for lease in leases) >= 2
    for _ in range(20):
        if world.service.expire() == 0:
            break
    released = [e["reservation_id"] for e in world.log("reservation.released")]
    for lease in leases:
        assert world.assignment(lease).status is AssignmentStatus.ELIGIBLE
        assert released.count(lease.reservation_id) == 1
    assert world.accounts(world.shop)[("product", str(world.shop))]["reserved"] == 0


def test_conditional_plan_is_refused_before_any_dispatch(world: World):
    admitted = world.admit(world.shop, "conditional", world.work(world.shop), fresh=True)
    conditional = PlanEdge("seed", "order", EdgeKind.CONDITIONAL, "seed_failed")
    world.queue(admitted, two_task_plan(conditional))
    before = world.count("reservations")
    runtime = Runtime()
    assert world.enqueue(admitted) == []
    mission = world.mission(admitted)
    assert mission.state is S.CANCELLING
    assert mission.reason.detail == "conditional_edge_unsupported"
    assert (
        world.count("work_assignments", "mission_id = %s", (UUID(m(admitted).ref.mission_id),)) == 0
    )
    assert world.count("reservations") == before
    assert world.claim("shop") is None
    world.service.deliver_pending(runtime)
    assert all(r.mission_id != m(admitted).ref.mission_id for r in runtime.requests)
    refused = world.log("plan.refused")[-1]
    assert refused["reason"] == "conditional_edge_unsupported"
    assert refused["edges"] == ["seed->order"]


def test_parallel_tasks_are_enqueued_together(world: World):
    admitted = world.admit(world.shop, "parallel", world.work(world.shop), fresh=True)
    world.queue(admitted, two_task_plan())
    assert len(world.enqueue(admitted)) == 2
    first, second = world.claim("shop"), world.claim("shop")
    assert first is not None and second is not None
    assert {first.operation_key, second.operation_key} == {
        f"{m(admitted).ref.mission_id}:1:seed",
        f"{m(admitted).ref.mission_id}:1:order",
    }


def test_runtime_role_cannot_rewrite_or_delete_admission_records(world: World):
    ready_to_claim(world, world.shop, "grants")
    with psycopg.connect(world.database.runtime_url, autocommit=True) as conn:
        for statement in [
            "DELETE FROM admission_decisions",
            "UPDATE admission_decisions SET fingerprint = fingerprint",
            "DELETE FROM mission_admissions",
            "UPDATE mission_admissions SET work_fingerprint = work_fingerprint",
            "DELETE FROM work_assignments",
            "UPDATE work_assignments SET mission_id = mission_id",
            "DELETE FROM assignment_claims",
            "UPDATE assignment_claims SET generation = generation",
            "DELETE FROM reservations",
            "UPDATE reservations SET mission_id = mission_id",
            "DELETE FROM usage_events",
            "DELETE FROM admission_log",
            "UPDATE admission_log SET detail = detail",
            "DELETE FROM budget_accounts",
            "UPDATE budget_accounts SET organization_id = organization_id",
            "DELETE FROM mission_policies",
            "TRUNCATE work_assignments CASCADE",
        ]:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(statement)
    # A generation cannot move backwards, even through the permitted document column.
    with psycopg.connect(world.database.runtime_url) as conn:
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(
                "UPDATE work_assignments SET document = jsonb_set(document, '{generation}', "
                "'5') WHERE organization_id = %s",
                (world.org,),
            )


def test_encode_resources_is_canonical():
    assert encode_resources(res(tokens=0, worker_slots=2)) == {"worker_slots": 2}
    assert encode_limits(LIMITS)["max_elapsed_us"] == 3_600_000_000
    assert MissionRef(MissionScope("o", "p"), "m").mission_id == "m"
