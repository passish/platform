"""BC06 mission persistence against real PostgreSQL (#43).

Uses only explicitly configured loopback servers, random databases and separate
migration and runtime roles. All data is synthetic.
"""

import os
import secrets
import shutil
import socket
import subprocess
import tempfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier, Event
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from passish_api import migrate
from passish_api.adapters.mission_postgres import (
    PostgresMissionStore,
    PostgresMissionTransaction,
)
from passish_api.adapters.postgres import SCHEMA_REVISION, PostgresStore
from passish_api.application.admission_contract import encode_policy
from passish_api.application.mission import MissionService
from passish_api.application.mission_contract import (
    ActorKind,
    ContractViolation,
    MissionEventRecord,
    MissionResult,
    decode_mission,
    encode_limits,
    encode_plan,
    encode_time,
)
from passish_api.application.registration_contract import ContractError, Registration
from passish_api.application.registry import Principal, RegistryService
from passish_api.domain.admission import Policy
from passish_api.domain.mission import (
    Command,
    MissionLimits,
    MissionPlan,
    MissionState,
    PlanEdge,
    PlanTask,
    PolicyOrigin,
    Reason,
    ReasonCode,
    RejectionCode,
)
from passish_api.domain.mission import (
    MissionRejected as Rejected,
)
from passish_api.domain.registry import EntityKind, ErrorCode
from passish_api.migrate import upgrade
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool

from tests.postgres_support import Database, provision_database
from tests.test_admission_domain import terms

S = MissionState
T0 = datetime(2026, 12, 15, 9, 0, tzinfo=UTC)
LIMITS = encode_limits(MissionLimits(3, 4, 9, 3, 3, 2, timedelta(hours=1)))
DRAFT = {
    "objective": "Checkout regression on synthetic shop release 7",
    "work_fingerprint": "work-checkout-r7",
    "limits": LIMITS,
    "repeats": None,
}
REASON = {"code": "operator_request", "detail": ""}


def plan(revision: int = 1) -> dict[str, Any]:
    return encode_plan(
        MissionPlan(
            revision,
            None if revision == 1 else revision - 1,
            "checkout regression",
            (PlanTask("seed", 1), PlanTask("order", 2, frozenset({"submit_order"}))),
            (PlanEdge("seed", "order"),),
            frozenset({"seed"}) if revision > 1 else frozenset(),
        )
    )


def approval(revision: int = 1) -> dict[str, Any]:
    return {
        "plan_revision": revision,
        "permitted_actions": ["refund_order", "submit_order"],
        "expires_at": encode_time(T0 + timedelta(minutes=30)),
    }


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now


def mission_id(result: MissionResult) -> UUID:
    return UUID(result.mission.ref.mission_id)


class World:
    """Two organizations; the first has shop and booking, the second its own shop."""

    def __init__(self, database: Database, new_id: Callable[[], UUID] = uuid4) -> None:
        self.database = database
        registry = RegistryService(PostgresStore(database.runtime_url))
        suffix = uuid4().hex
        self.owner = Principal("owner-" + suffix, True)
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
        self.org2 = registry.create_organization(
            self.other, Registration("org2-" + suffix, "Synthetic Two"), "seed"
        ).entity_id
        self.shop2 = registry.register(
            self.other, EntityKind.PRODUCT, self.org2, None, Registration("shop", "Shop"), "seed"
        ).entity_id
        with psycopg.connect(database.admin_url) as conn:
            conn.execute(
                "INSERT INTO memberships (organization_id, principal_id, role) "
                "VALUES (%s, %s, 'reader')",
                (self.org, self.reader.principal_id),
            )
        self.clock = Clock()
        self.service = self.make_service(new_id)

    def make_service(self, new_id: Callable[[], UUID] = uuid4) -> MissionService:
        return MissionService(PostgresMissionStore(self.database.runtime_url), self.clock, new_id)

    def principal_for(self, organization: UUID) -> Principal:
        return self.owner if organization == self.org else self.other

    def create(
        self,
        key: str = "create-1",
        product: UUID | None = None,
        organization: UUID | None = None,
        draft: dict[str, Any] | None = None,
        principal: Principal | None = None,
    ) -> MissionResult:
        organization = organization or self.org
        return self.service.create(
            principal or self.principal_for(organization),
            organization,
            product or (self.shop if organization == self.org else self.shop2),
            key,
            draft or DRAFT,
        )

    def run(
        self,
        result: MissionResult,
        command: Command,
        arguments: dict[str, Any] | None = None,
        key: str | None = None,
        expected: int | None = None,
        principal: Principal | None = None,
        service: MissionService | None = None,
    ) -> MissionResult:
        scope = result.mission.ref.scope
        organization = UUID(scope.organization_id)
        return (service or self.service).command(
            principal or self.principal_for(organization),
            organization,
            UUID(scope.product_id),
            mission_id(result),
            key or uuid4().hex,
            command,
            result.mission.revision if expected is None else expected,
            arguments or {},
        )

    def to_running(self, result: MissionResult) -> MissionResult:
        result = self.run(result, Command.BEGIN_PLANNING)
        result = self.run(result, Command.SUBMIT_PLAN, {"plan": plan()})
        assert result.mission.state is S.AWAITING_APPROVAL
        result = self.run(result, Command.APPROVE, approval())
        return self.run(result, Command.START)

    def counts(self, result: MissionResult) -> dict[str, int]:
        ref = result.mission.ref
        values = (UUID(ref.scope.organization_id), UUID(ref.scope.product_id), UUID(ref.mission_id))
        counts = {}
        with psycopg.connect(self.database.admin_url) as conn:
            for table in (
                "mission_history",
                "mission_outbox",
                "mission_plans",
                "mission_requests",
                "mission_inbox",
            ):
                row = conn.execute(
                    sql.SQL(
                        "SELECT count(*) FROM {} WHERE organization_id = %s AND product_id = %s "
                        "AND mission_id = %s"
                    ).format(sql.Identifier(table)),
                    values,
                ).fetchone()
                assert row is not None
                counts[table] = int(row[0])
        return counts


@pytest.fixture(scope="module")
def database():
    with provision_database() as provisioned:
        yield provisioned


@pytest.fixture
def world(database: Database) -> World:
    return World(database)


def rejected(code: RejectionCode, call: Callable[[], object]) -> None:
    with pytest.raises(Rejected) as error:
        call()
    assert error.value.code is code


def denied(code: ErrorCode, call: Callable[[], object]) -> None:
    with pytest.raises(ContractError) as error:
        call()
    assert error.value.code is code


def test_lifecycle_persists_state_plans_history_and_outbox_atomically(world: World):
    created = world.create()
    assert created.mission.revision == 1 and created.event_id is not None
    result = world.to_running(created)
    result = world.run(result, Command.INTERRUPT, {"detail": "worker lost after submit"})
    assert result.mission.unknown_effect and result.mission.state is S.RECOVERING
    result = world.run(result, Command.RECONCILE, {"result": "inconclusive"})
    assert result.mission.state is S.BLOCKED and result.mission.unknown_effect
    # The unknown effect survives a fresh store and still gates resumption.
    restarted = world.make_service()
    rejected(
        RejectionCode.UNRESOLVED_EFFECT,
        lambda: world.run(result, Command.RESUME, service=restarted),
    )
    result = world.run(result, Command.RECONCILE, {"result": "present"}, service=restarted)
    assert result.mission.state is S.QUEUED and not result.mission.unknown_effect
    result = world.run(result, Command.START)
    result = world.run(result, Command.PAUSE)
    result = world.run(result, Command.REPLAN, {"reason": REASON})
    result = world.run(result, Command.SUBMIT_PLAN, {"plan": plan(2)})
    result = world.run(result, Command.APPROVE, approval(2))
    cleanup = {"status": "pending", "confirmation_ref": None, "owner_id": None, "retry_by": None}
    result = world.run(result, Command.RECORD_CLEANUP, {"outcome": cleanup})
    stored = restarted.get(world.owner, world.org, world.shop, mission_id(result))
    assert stored == result.mission
    assert [p.revision for p in stored.plans] == [1, 2] and stored.authorized_plan == 2
    assert stored.approval is not None and stored.approval.approver_id == world.owner.principal_id
    history = restarted.history(world.owner, world.org, world.shop, mission_id(result))
    assert [event.revision for event in history] == list(range(1, result.mission.revision + 1))
    assert history[0].event_type == "mission.create" and history[0].from_state is None
    assert [event.command for event in history[1:6]] == [
        "begin_planning",
        "submit_plan",
        "approve",
        "start",
        "interrupt",
    ]
    assert history[-1].to_state is S.QUEUED and history[-1].command == "record_cleanup"
    assert history[5].reason is not None and history[5].reason.detail == "worker lost after submit"
    page = restarted.history(world.owner, world.org, world.shop, mission_id(result), 3, 2)
    assert [event.revision for event in page] == [4, 5]
    counts = world.counts(result)
    assert counts["mission_history"] == counts["mission_outbox"] == result.mission.revision
    assert counts["mission_plans"] == 2
    with psycopg.connect(world.database.admin_url) as conn:
        positions = conn.execute(
            "SELECT o.revision FROM mission_outbox o WHERE o.mission_id = %s ORDER BY position",
            (mission_id(result),),
        ).fetchall()
    assert [row[0] for row in positions] == list(range(1, result.mission.revision + 1))
    reader_view = world.service.get(world.reader, world.org, world.shop, mission_id(result))
    assert reader_view == stored
    denied(ErrorCode.FORBIDDEN, lambda: world.run(result, Command.PAUSE, principal=world.reader))


def test_request_replay_returns_the_original_response_after_later_changes(world: World):
    first = world.create("create-replay")
    advanced = world.run(first, Command.BEGIN_PLANNING, key="plan-replay")
    advanced = world.run(advanced, Command.SUBMIT_PLAN, {"plan": plan()})
    assert world.create("create-replay") == first  # Revision 1 snapshot, same event.
    replayed = world.run(first, Command.BEGIN_PLANNING, key="plan-replay", expected=1)
    assert replayed.mission.revision == 2 and replayed.mission.state is S.PLANNING
    assert (
        replayed.event_id
        == world.service.history(world.owner, world.org, world.shop, mission_id(first))[1].event_id
    )
    changed = {**DRAFT, "objective": "A different objective"}
    rejected(RejectionCode.REQUEST_CONFLICT, lambda: world.create("create-replay", draft=changed))
    rejected(
        RejectionCode.REQUEST_CONFLICT,
        lambda: world.run(first, Command.BEGIN_PLANNING, key="plan-replay", expected=2),
    )
    # Equivalent canonical input (reordered action set) replays instead of conflicting.
    approved = world.run(advanced, Command.APPROVE, approval(), key="approve-replay")
    swapped = {**approval(), "permitted_actions": ["submit_order", "refund_order"]}
    again = world.run(advanced, Command.APPROVE, swapped, key="approve-replay")
    assert again == approved
    # The key is scoped by command: the same key on another command is unrelated.
    started = world.run(approved, Command.START, key="approve-replay")
    assert started.mission.state is S.RUNNING
    counts = world.counts(first)
    assert counts["mission_history"] == started.mission.revision
    assert counts["mission_requests"] == 5
    with psycopg.connect(world.database.admin_url) as conn:
        row = conn.execute(
            "SELECT count(*) FROM missions WHERE organization_id = %s", (world.org,)
        ).fetchone()
    assert row == (1,)


def test_noop_commands_write_no_event_and_no_dispatch(world: World):
    result = world.run(world.create(), Command.CANCEL, {"reason": REASON})
    assert result.mission.state is S.CANCELLING
    before = world.counts(result)
    repeat = world.run(result, Command.CANCEL, {"reason": REASON}, expected=1)
    assert repeat.event_id is None and repeat.mission == result.mission
    cleanup = {"status": "none", "confirmation_ref": None, "owner_id": None, "retry_by": None}
    same = world.run(result, Command.RECORD_CLEANUP, {"outcome": cleanup})
    assert same.event_id is None
    after = world.counts(result)
    assert after["mission_history"] == before["mission_history"]
    assert after["mission_outbox"] == before["mission_outbox"]
    assert after["mission_requests"] == before["mission_requests"] + 2
    # A rejected command leaves neither an event nor a replay record.
    rejected(RejectionCode.STALE_REVISION, lambda: world.run(result, Command.PAUSE, expected=1))
    assert world.counts(result) == after
    done = world.run(result, Command.FINISH_CANCELLATION, {"evidence": "complete"})
    assert done.mission.state is S.CANCELLED
    late = world.run(done, Command.CANCEL, {"reason": REASON}, expected=2)
    assert late.event_id is None and late.mission.state is S.CANCELLED


def test_scope_is_enforced_before_replay(world: World):
    created = world.create("scoped-key")
    with psycopg.connect(world.database.admin_url) as conn:
        conn.execute(
            "UPDATE memberships SET role = 'reader' WHERE organization_id = %s "
            "AND principal_id = %s",
            (world.org, world.owner.principal_id),
        )
    denied(ErrorCode.FORBIDDEN, lambda: world.create("scoped-key"))
    with psycopg.connect(world.database.admin_url) as conn:
        conn.execute(
            "DELETE FROM memberships WHERE organization_id = %s AND principal_id = %s",
            (world.org, world.owner.principal_id),
        )
    denied(ErrorCode.NOT_FOUND, lambda: world.create("scoped-key"))
    denied(
        ErrorCode.NOT_FOUND,
        lambda: world.service.get(world.owner, world.org, world.shop, mission_id(created)),
    )
    # The other organization's owner reusing the key and ID learns nothing.
    denied(ErrorCode.NOT_FOUND, lambda: world.create("scoped-key", principal=world.other))
    denied(
        ErrorCode.NOT_FOUND,
        lambda: world.service.history(world.other, world.org, world.shop, mission_id(created)),
    )
    with psycopg.connect(world.database.admin_url) as conn:
        conn.execute(
            "INSERT INTO memberships (organization_id, principal_id, role) "
            "VALUES (%s, %s, 'owner')",
            (world.org, world.owner.principal_id),
        )
    assert world.create("scoped-key") == created
    # A second owner of the same organization has an independent key space.
    colleague = Principal("colleague-" + uuid4().hex)
    with psycopg.connect(world.database.admin_url) as conn:
        conn.execute(
            "INSERT INTO memberships (organization_id, principal_id, role) "
            "VALUES (%s, %s, 'owner')",
            (world.org, colleague.principal_id),
        )
    theirs = world.create("scoped-key", principal=colleague)
    assert mission_id(theirs) != mission_id(created)


def test_independent_scopes_with_equal_mission_ids_and_keys(database: Database):
    shared = uuid4()
    world = World(database, new_id=lambda: shared)
    first = world.create("same-key")
    second = world.create("same-key", organization=world.org2)
    third = world.create("same-key", product=world.booking)
    assert mission_id(first) == mission_id(second) == mission_id(third) == shared
    world.run(first, Command.BEGIN_PLANNING, key="same-command-key")
    other = world.run(second, Command.CANCEL, {"reason": REASON}, key="same-command-key")
    assert other.mission.state is S.CANCELLING
    shop = world.service.get(world.owner, world.org, world.shop, shared)
    booking = world.service.get(world.owner, world.org, world.booking, shared)
    foreign = world.service.get(world.other, world.org2, world.shop2, shared)
    assert (shop.state, booking.state, foreign.state) == (S.PLANNING, S.CREATED, S.CANCELLING)
    assert len(world.service.history(world.owner, world.org, world.booking, shared)) == 1
    denied(
        ErrorCode.NOT_FOUND, lambda: world.service.get(world.owner, world.org2, world.shop2, shared)
    )
    # Same inbox source and event ID in two scopes are separate deliveries.
    for organization, product in ((world.org, world.shop), (world.org2, world.shop2)):
        assert (
            world.service.receive(
                organization,
                product,
                "worker:synthetic",
                "event-1",
                shared,
                Command.BLOCK if organization == world.org else Command.CANCEL,
                world.service.get(
                    world.principal_for(organization), organization, product, shared
                ).revision,
                {"reason": {"code": "missing_input", "detail": ""}},
            )
            is not None
        )


def test_wrong_parent_attempts_are_rejected(world: World):
    created = world.create()
    denied(ErrorCode.NOT_FOUND, lambda: world.create(product=world.shop2))
    denied(
        ErrorCode.NOT_FOUND,
        lambda: world.service.get(world.owner, world.org, world.booking, mission_id(created)),
    )
    denied(
        ErrorCode.NOT_FOUND,
        lambda: world.service.receive(
            world.org, world.shop2, "worker", "e", mission_id(created), Command.PAUSE, 1, {}
        ),
    )
    repeat = {**DRAFT, "repeats": str(uuid4())}
    denied(ErrorCode.NOT_FOUND, lambda: world.create("repeat-missing", draft=repeat))
    active = {**DRAFT, "repeats": str(mission_id(created))}
    rejected(RejectionCode.ILLEGAL_TRANSITION, lambda: world.create("repeat-active", draft=active))
    foreign = world.create(organization=world.org2)
    document = {**_document(world, created), "repeats": str(mission_id(foreign))}
    with psycopg.connect(world.database.runtime_url, autocommit=True) as conn:
        scope = (world.org, world.shop, mission_id(created))
        statements: list[tuple[str, tuple[object, ...]]] = [
            (
                "INSERT INTO missions (organization_id, product_id, mission_id, document) "
                "VALUES (%s, %s, %s, %s)",
                (world.org, world.shop2, uuid4(), Jsonb(document)),
            ),
            (
                "INSERT INTO mission_plans (organization_id, product_id, mission_id, "
                "plan_revision, document) VALUES (%s, %s, %s, 1, %s)",
                (world.org, world.booking, mission_id(created), Jsonb(plan())),
            ),
            (
                "INSERT INTO mission_plans (organization_id, product_id, mission_id, "
                "plan_revision, document) VALUES (%s, %s, %s, 2, %s)",
                (*scope, Jsonb(plan(2))),
            ),
            (
                "INSERT INTO mission_inbox (organization_id, product_id, source, event_id, "
                "mission_id) VALUES (%s, %s, 'worker', 'wrong-parent', %s)",
                (world.org2, world.shop2, mission_id(created)),
            ),
        ]
        for statement, values in statements:
            with pytest.raises(psycopg.errors.ForeignKeyViolation):
                conn.execute(statement, values)  # ty: ignore[invalid-argument-type]
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            conn.execute(
                "INSERT INTO missions (organization_id, product_id, mission_id, document) "
                "VALUES (%s, %s, %s, %s)",
                (world.org, world.shop, uuid4(), Jsonb(document)),
            )


def _document(world: World, result: MissionResult) -> dict[str, Any]:
    with psycopg.connect(world.database.admin_url) as conn:
        row = conn.execute(
            "SELECT document FROM missions WHERE mission_id = %s AND organization_id = %s",
            (mission_id(result), UUID(result.mission.ref.scope.organization_id)),
        ).fetchone()
    assert row is not None
    return row[0]


def test_database_rejects_unrecorded_or_skipped_revisions(world: World):
    created = world.create()
    document = _document(world, created)
    scope = (world.org, world.shop, mission_id(created))
    with psycopg.connect(world.database.runtime_url) as conn:
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(
                "UPDATE missions SET document = %s WHERE organization_id = %s "
                "AND product_id = %s AND mission_id = %s",
                (Jsonb({**document, "revision": 3}), *scope),
            )
    # A state change without history and outbox cannot commit.
    conn = psycopg.connect(world.database.runtime_url)
    try:
        conn.execute(
            "UPDATE missions SET document = %s WHERE organization_id = %s AND product_id = %s "
            "AND mission_id = %s",
            (Jsonb({**document, "revision": 2, "state": "planning"}), *scope),
        )
        with pytest.raises(psycopg.errors.IntegrityConstraintViolation):
            conn.commit()
    finally:
        conn.close()
    assert world.service.get(world.owner, world.org, world.shop, mission_id(created)) == (
        created.mission
    )


def interleave(
    monkeypatch: pytest.MonkeyPatch,
    connection: psycopg.Connection[dict[str, Any]],
    between: Callable[[], object],
) -> None:
    """Commit a competing change right after the first statement that reads missions."""

    execute = connection.execute
    pending = [between]

    def interleaved(query: Any, params: Any = None, **options: Any) -> Any:
        cursor = execute(query, params, **options)
        if pending and "FROM missions" in str(query):
            pending.pop()()
        return cursor

    monkeypatch.setattr(connection, "execute", interleaved)


def test_load_reads_state_and_plans_from_one_snapshot(world: World, monkeypatch):
    planning = world.run(world.create(), Command.BEGIN_PLANNING)
    assert planning.mission.revision == 2 and not planning.mission.plans
    submitted: list[MissionResult] = []

    def submit(target: MissionResult) -> Callable[[], object]:
        def commit() -> None:
            submitted.append(
                world.run(
                    target,
                    Command.SUBMIT_PLAN,
                    {"plan": plan()},
                    key=f"submit-{mission_id(target)}",
                )
            )

        return commit

    ref = planning.mission.ref
    scope = (UUID(ref.scope.organization_id), UUID(ref.scope.product_id), UUID(ref.mission_id))
    connect = psycopg.Connection[dict[str, Any]].connect
    with connect(world.database.runtime_url, row_factory=dict_row) as conn:
        # Control: the former two-statement read observes the commit between them.
        interleave(monkeypatch, conn, submit(planning))
        state = conn.execute(
            "SELECT document FROM missions WHERE organization_id = %s AND product_id = %s "
            "AND mission_id = %s",
            scope,
        ).fetchone()
        assert state is not None
        plans = conn.execute(
            "SELECT document FROM mission_plans WHERE organization_id = %s AND product_id = %s "
            "AND mission_id = %s ORDER BY plan_revision",
            scope,
        ).fetchall()
        with pytest.raises(ContractViolation) as error:
            decode_mission(ref, state["document"], [row["document"] for row in plans])
        assert error.value.path == "/plan_count"
        conn.rollback()

    other = world.run(world.create("snapshot-2"), Command.BEGIN_PLANNING)
    with connect(world.database.runtime_url, row_factory=dict_row) as conn:
        interleave(monkeypatch, conn, submit(other))
        tx = PostgresMissionTransaction(conn)
        loaded = tx.load(other.mission.ref)
        assert loaded == other.mission  # Revision 2 with zero plans, from one snapshot.
        assert submitted[-1].mission.revision == 3  # The competitor committed meanwhile.
        assert loaded is not None
        stale = loaded.cancel(loaded.revision, Reason(ReasonCode.OPERATOR_REQUEST))
        event = MissionEventRecord(
            uuid4(),
            loaded.ref,
            stale.mission.revision,
            "cancel",
            loaded.state,
            stale.mission.state,
            stale.mission.reason,
            ActorKind.PRINCIPAL,
            world.owner.principal_id,
            "stale-cancel",
            T0,
        )
        assert not tx.save(stale.mission, loaded, event)  # CAS rejects the stale snapshot.
        conn.rollback()
    current = world.service.get(world.owner, world.org, world.shop, mission_id(other))
    assert current.revision == 3 and [p.revision for p in current.plans] == [1]
    replayed = world.run(
        other, Command.SUBMIT_PLAN, {"plan": plan()}, key=f"submit-{mission_id(other)}"
    )
    assert replayed == submitted[-1]
    rejected(
        RejectionCode.STALE_REVISION,
        lambda: world.run(other, Command.CANCEL, {"reason": REASON}),
    )
    assert world.counts(other)["mission_history"] == 3


def test_competing_writers_and_concurrent_duplicate_requests(world: World, monkeypatch):
    result = world.run(world.create(), Command.BEGIN_PLANNING)
    save = PostgresMissionTransaction.save
    barrier = Barrier(2)

    def competing_save(self, *args):
        barrier.wait(timeout=5)
        return save(self, *args)

    def attempt(command: Command, arguments: dict[str, Any]) -> object:
        try:
            return world.run(result, command, arguments).mission.state
        except Rejected as error:
            return error.code

    with monkeypatch.context() as patch:
        patch.setattr(PostgresMissionTransaction, "save", competing_save)
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(
                pool.map(
                    lambda call: attempt(*call),
                    [(Command.SUBMIT_PLAN, {"plan": plan()}), (Command.CANCEL, {"reason": REASON})],
                )
            )
    assert outcomes.count(RejectionCode.STALE_REVISION) == 1, outcomes
    assert len([o for o in outcomes if isinstance(o, S)]) == 1
    assert world.counts(result)["mission_history"] == 3

    # Equal keys: one transaction performs, the other waits and replays its response.
    barrier = Barrier(2)
    serialize = PostgresMissionTransaction.serialize

    def together(self, key):
        barrier.wait(timeout=5)
        return serialize(self, key)

    fresh = world.create("for-concurrent-cancel")
    with monkeypatch.context() as patch:
        patch.setattr(PostgresMissionTransaction, "serialize", together)
        with ThreadPoolExecutor(max_workers=2) as pool:
            creates = list(pool.map(lambda _: world.create("concurrent-create"), range(2)))
            commands = list(
                pool.map(
                    lambda _: world.run(fresh, Command.CANCEL, {"reason": REASON}, "same"),
                    range(2),
                )
            )
    assert creates[0] == creates[1]
    assert commands[0] == commands[1] and commands[0].event_id is not None
    with psycopg.connect(world.database.admin_url) as conn:
        missions = conn.execute(
            "SELECT count(*) FROM missions WHERE organization_id = %s", (world.org,)
        ).fetchone()
    assert missions == (3,)
    assert world.counts(creates[0])["mission_history"] == 1
    assert world.counts(fresh)["mission_history"] == 2


@pytest.mark.parametrize("complete_first", [True, False])
def test_cancellation_racing_completion_keeps_the_committed_outcome(
    world: World, monkeypatch, complete_first: bool
):
    result = world.run(world.to_running(world.create()), Command.BEGIN_EVALUATION)
    order = [Command.COMPLETE, Command.CANCEL]
    if not complete_first:
        order.reverse()
    load, save = PostgresMissionTransaction.load, PostgresMissionTransaction.save
    loaded, first_done = Barrier(2), Event()

    def synchronized_load(self, ref):
        mission = load(self, ref)
        loaded.wait(timeout=5)  # Both writers hold the same snapshot.
        return mission

    def ordered_save(self, mission, previous, event):
        if event.command != order[0]:
            assert first_done.wait(timeout=5)  # The first writer has committed.
        return save(self, mission, previous, event)

    arguments = {Command.COMPLETE: {"evidence": "complete"}, Command.CANCEL: {"reason": REASON}}

    def attempt(command: Command) -> object:
        try:
            return world.run(result, command, arguments[command]).mission.state
        except Rejected as error:
            return error.code
        finally:
            if command == order[0]:
                first_done.set()

    with monkeypatch.context() as patch:
        patch.setattr(PostgresMissionTransaction, "load", synchronized_load)
        patch.setattr(PostgresMissionTransaction, "save", ordered_save)
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = dict(zip(order, pool.map(attempt, order), strict=True))
    assert outcomes[order[1]] is RejectionCode.STALE_REVISION
    current = world.service.get(world.owner, world.org, world.shop, mission_id(result))
    if complete_first:
        assert current.state is S.COMPLETED
        late = world.run(MissionResult(current, None), Command.CANCEL, {"reason": REASON})
        assert late.event_id is None and late.mission.state is S.COMPLETED
    else:
        assert current.state is S.CANCELLING
        rejected(
            RejectionCode.ILLEGAL_TRANSITION,
            lambda: world.run(MissionResult(current, None), Command.COMPLETE, arguments[order[1]]),
        )
    assert world.counts(result)["mission_history"] == current.revision


def test_duplicate_delivery_is_consumed_once_per_scope(world: World, monkeypatch):
    running = world.to_running(world.create())
    ref = (world.org, world.shop, "workflow:synthetic", "attempt-1-lost")

    def deliver(event_id: str = "attempt-1-lost") -> MissionResult | None:
        return world.service.receive(
            world.org,
            world.shop,
            "workflow:synthetic",
            event_id,
            mission_id(running),
            Command.INTERRUPT,
            running.mission.revision,
            {"detail": "acknowledgement missing"},
        )

    barrier = Barrier(2)
    serialize = PostgresMissionTransaction.serialize

    def together(self, key):
        barrier.wait(timeout=5)
        return serialize(self, key)

    with monkeypatch.context() as patch:
        patch.setattr(PostgresMissionTransaction, "serialize", together)
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lambda _: deliver(), range(2)))
    assert sum(outcome is not None for outcome in outcomes) == 1
    assert deliver() is None  # Redelivery after commit.
    history = world.service.history(world.owner, world.org, world.shop, mission_id(running))
    interrupts = [event for event in history if event.command == "interrupt"]
    assert len(interrupts) == 1 and interrupts[0].actor_id == ref[2]
    assert interrupts[0].correlation_id == ref[3] and interrupts[0].actor_kind == "source"
    assert world.counts(running)["mission_inbox"] == 1
    rejected(
        RejectionCode.INVALID_INPUT,
        lambda: world.service.receive(
            world.org, world.shop, "workflow", "x", mission_id(running), Command.APPROVE, 1, {}
        ),
    )
    rejected(
        RejectionCode.INVALID_INPUT,
        lambda: world.service.receive(
            world.org,
            world.shop,
            "workflow",
            "y",
            mission_id(running),
            "delete",  # ty: ignore[invalid-argument-type]
            1,
            {},
        ),
    )
    origin = PolicyOrigin("policy-availability", 2, "release-7", "synthetic-policy-owner")
    first = world.service.receive_policy_occurrence(world.org, world.booking, origin, DRAFT)
    assert first is not None and first.mission.origins == (origin,)
    assert world.service.receive_policy_occurrence(world.org, world.booking, origin, DRAFT) is None
    revised = PolicyOrigin("policy-availability", 3, "release-7", "synthetic-policy-owner")
    second = world.service.receive_policy_occurrence(world.org, world.booking, revised, DRAFT)
    assert second is not None and mission_id(second) != mission_id(first)
    history = world.service.history(world.owner, world.org, world.booking, mission_id(first))
    assert history[0].actor_id == "policy:policy-availability:2"


def test_interrupted_transactions_roll_back_completely(world: World, monkeypatch):
    created = world.create()
    before = world.counts(created)

    def broken(*_: object) -> None:
        raise RuntimeError("synthetic outbox fault")

    with monkeypatch.context() as patch:
        patch.setattr(PostgresMissionTransaction, "_record", broken)
        with pytest.raises(RuntimeError, match="outbox fault"):
            world.run(created, Command.BEGIN_PLANNING, key="retry-after-fault")
        with pytest.raises(RuntimeError, match="outbox fault"):
            world.create("create-after-fault")
    with monkeypatch.context() as patch:
        patch.setattr(PostgresMissionTransaction, "record_request", broken)
        with pytest.raises(RuntimeError, match="outbox fault"):
            world.run(created, Command.BEGIN_PLANNING, key="retry-after-fault")
    assert world.counts(created) == before
    assert world.service.get(world.owner, world.org, world.shop, mission_id(created)) == (
        created.mission
    )

    # Terminate the runtime backend after the CAS and before commit.
    save = PostgresMissionTransaction.save

    def killed(self, *args):
        saved = save(self, *args)
        pid = self.connection.execute("SELECT pg_backend_pid() AS pid").fetchone()["pid"]
        with psycopg.connect(world.database.admin_url, autocommit=True) as admin:
            admin.execute("SELECT pg_terminate_backend(%s)", (pid,))
        return saved

    with monkeypatch.context() as patch:
        patch.setattr(PostgresMissionTransaction, "save", killed)
        denied(
            ErrorCode.UNAVAILABLE,
            lambda: world.run(created, Command.BEGIN_PLANNING, key="retry-after-fault"),
        )
        patch.setattr(PostgresMissionTransaction, "save", save)
        running = world.to_running(world.create("inbox-fault"))
        patch.setattr(PostgresMissionTransaction, "record_consumed", broken)
        with pytest.raises(RuntimeError, match="outbox fault"):
            world.service.receive(
                world.org,
                world.shop,
                "workflow",
                "fault-1",
                mission_id(running),
                Command.PAUSE,
                running.mission.revision,
                {},
            )
    assert world.counts(created) == before
    retried = world.run(created, Command.BEGIN_PLANNING, key="retry-after-fault")
    assert retried.mission.revision == 2
    assert world.run(created, Command.BEGIN_PLANNING, key="retry-after-fault") == retried
    assert world.counts(created)["mission_history"] == 2
    delivered = world.service.receive(
        world.org,
        world.shop,
        "workflow",
        "fault-1",
        mission_id(running),
        Command.PAUSE,
        running.mission.revision,
        {},
    )
    assert delivered is not None and delivered.mission.state is S.PAUSED


def test_migration_from_registry_schema_grants_and_restricted_role(database: Database):
    with provision_database(migrate=False) as fresh:
        config = Config()
        config.set_main_option("script_location", str(Path(migrate.__file__).parent / "migrations"))
        url = make_url(fresh.migration_url).set(drivername="postgresql+psycopg")
        with create_engine(url, poolclass=NullPool).connect() as connection, connection.begin():
            config.attributes["connection"] = connection
            command.upgrade(config, "0001_registry")  # Stage the previous schema.
        organization, product = uuid4(), uuid4()
        with psycopg.connect(fresh.admin_url) as conn:
            conn.execute(
                "INSERT INTO organizations (id, key, display_name) VALUES (%s, %s, 'Synthetic')",
                (organization, "org-" + uuid4().hex[:8]),
            )
            conn.execute(
                "INSERT INTO products (id, organization_id, key, display_name) "
                "VALUES (%s, %s, 'shop', 'Shop')",
                (product, organization),
            )
        assert not PostgresStore(fresh.runtime_url).ready()
        upgrade(fresh.migration_url, fresh.runtime_role)
        upgrade(fresh.migration_url, fresh.runtime_role)  # Repeat is safe.
        assert PostgresStore(fresh.runtime_url).ready()
        with psycopg.connect(fresh.admin_url) as conn:
            assert conn.execute("SELECT version_num FROM alembic_version").fetchall() == [
                (SCHEMA_REVISION,)
            ]
            assert conn.execute(
                "SELECT id FROM products WHERE organization_id = %s", (organization,)
            ).fetchall() == [(product,)]

    world = World(database)
    created = world.create()
    world.run(created, Command.BEGIN_PLANNING)
    with psycopg.connect(database.runtime_url, autocommit=True) as conn:
        for statement in [
            "UPDATE mission_history SET revision = revision",
            "DELETE FROM mission_history",
            "UPDATE mission_plans SET plan_revision = plan_revision",
            "DELETE FROM mission_plans",
            "UPDATE mission_outbox SET revision = revision",
            "DELETE FROM mission_outbox",
            "UPDATE mission_requests SET request_key = request_key",
            "DELETE FROM mission_requests",
            "UPDATE mission_inbox SET event_id = event_id",
            "DELETE FROM mission_inbox",
            "DELETE FROM missions",
            "UPDATE missions SET organization_id = organization_id",
            "UPDATE missions SET mission_id = mission_id",
            "TRUNCATE missions CASCADE",
            "ALTER TABLE missions DISABLE TRIGGER missions_change_recorded",
            "DROP TRIGGER missions_revision_advances ON missions",
            "CREATE TABLE forbidden (id int)",
        ]:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(statement)


def test_policy_control_versions_backfill_and_principal_requests_are_insert_only(
    database: Database,
):
    with provision_database(migrate=False) as fresh:
        config = Config()
        config.set_main_option("script_location", str(Path(migrate.__file__).parent / "migrations"))
        url = make_url(fresh.migration_url).set(drivername="postgresql+psycopg")
        with create_engine(url, poolclass=NullPool).connect() as connection, connection.begin():
            config.attributes["connection"] = connection
            command.upgrade(config, "0005_recovery")  # Stage the previous schema.
        organization, product = uuid4(), uuid4()
        document = encode_policy(Policy("legacy", "owner", terms()))
        del document["version"]  # Stored before control versions existed.
        with psycopg.connect(fresh.admin_url) as conn:
            conn.execute(
                "INSERT INTO organizations (id, key, display_name) VALUES (%s, %s, 'Synthetic')",
                (organization, "org-" + uuid4().hex[:8]),
            )
            conn.execute(
                "INSERT INTO products (id, organization_id, key, display_name) "
                "VALUES (%s, %s, 'shop', 'Shop')",
                (product, organization),
            )
            conn.execute(
                "INSERT INTO mission_policies (organization_id, product_id, policy_id, document) "
                "VALUES (%s, %s, 'legacy', %s)",
                (organization, product, Jsonb(document)),
            )
        upgrade(fresh.migration_url, fresh.runtime_role)
        with psycopg.connect(fresh.runtime_url) as conn:
            row = conn.execute("SELECT document FROM mission_policies").fetchone()
            assert row is not None and row[0] == {**document, "version": 1}
            conn.execute(
                "INSERT INTO principal_requests (organization_id, product_id, principal_id, "
                "command, request_key, fingerprint) VALUES (%s, %s, 'p', 'reconcile', 'k', %s)",
                (organization, product, "0" * 64),
            )
        for statement in (
            "UPDATE principal_requests SET fingerprint = repeat('1', 64)",
            "DELETE FROM principal_requests",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with psycopg.connect(fresh.runtime_url) as conn:
                    conn.execute(statement)


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def test_native_postgres_process_restart_preserves_missions():
    """Crash and restart a private PostgreSQL cluster owned by this test."""

    binaries = os.environ.get("PASSISH_TEST_POSTGRES_BIN")
    if binaries is None:
        pytest.skip("Set PASSISH_TEST_POSTGRES_BIN to run the native restart check")
    bin_dir = Path(binaries)
    directory = Path(tempfile.mkdtemp(prefix="passish-restart-"))
    data = directory / "data"
    password = secrets.token_urlsafe(24)
    port = free_port()
    options = f"-p {port} -c listen_addresses=127.0.0.1 -c unix_socket_directories=''"

    def pg_ctl(*args: str) -> None:
        subprocess.run(
            [str(bin_dir / "pg_ctl"), "-D", str(data), "-l", str(directory / "log"), *args],
            check=True,
            capture_output=True,
            timeout=60,
        )

    try:
        subprocess.run(
            [
                str(bin_dir / "initdb"),
                "-D",
                str(data),
                "-U",
                "postgres",
                "--auth=trust",  # Replaced below before the server ever accepts connections.
                "--no-locale",
                "--encoding=UTF8",
            ],
            check=True,
            capture_output=True,
            timeout=120,
        )
        # Set the password through stdin of a single-user backend; it never touches disk
        # in plaintext. Then only SCRAM over loopback TCP is accepted.
        subprocess.run(
            [str(bin_dir / "postgres"), "--single", "-D", str(data), "postgres"],
            input=f"ALTER ROLE postgres PASSWORD '{password}';\n",
            text=True,
            check=True,
            capture_output=True,
            timeout=60,
        )
        (data / "pg_hba.conf").write_text("host all all 127.0.0.1/32 scram-sha-256\n")
        pg_ctl("-o", options, "-w", "start")
        admin = f"host=127.0.0.1 port={port} user=postgres password={password} dbname=postgres"
        with pytest.raises(psycopg.OperationalError):
            psycopg.connect(admin.replace(password, "wrong-" + password), connect_timeout=3)
        with provision_database(admin) as database:
            world = World(database)
            created = world.create("restart-key")
            running = world.to_running(created)
            assert (
                world.service.receive(
                    world.org,
                    world.shop,
                    "workflow",
                    "restart-1",
                    mission_id(running),
                    Command.INTERRUPT,
                    running.mission.revision,
                    {"detail": "worker lost"},
                )
                is not None
            )
            before = world.service.get(world.owner, world.org, world.shop, mission_id(created))
            history = world.service.history(world.owner, world.org, world.shop, mission_id(created))
            counts = world.counts(created)
            pg_ctl("-m", "immediate", "stop")  # Crash without a checkpoint.
            denied(ErrorCode.UNAVAILABLE, lambda: world.create("restart-key"))
            pg_ctl("-o", options, "-w", "start")
            restarted = world.make_service()
            assert restarted.get(world.owner, world.org, world.shop, mission_id(created)) == before
            assert (
                restarted.history(world.owner, world.org, world.shop, mission_id(created))
                == history
            )
            assert world.counts(created) == counts
            world.service = restarted
            assert world.create("restart-key") == created
            assert (
                restarted.receive(
                    world.org,
                    world.shop,
                    "workflow",
                    "restart-1",
                    mission_id(running),
                    Command.INTERRUPT,
                    running.mission.revision,
                    {"detail": "worker lost"},
                )
                is None
            )
            current = MissionResult(before, None)
            settled = world.run(current, Command.RECONCILE, {"result": "present"})
            assert settled.mission.state is S.QUEUED
            assert settled.mission.revision == before.revision + 1
    finally:
        if (data / "postmaster.pid").exists():
            pg_ctl("-m", "fast", "stop")
        shutil.rmtree(directory)
