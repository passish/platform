"""Opt-in local two-product runtime against PostgreSQL (#70).

Each test provisions a random Passish database with separate migration and runtime
roles and a separate synthetic target database on an explicitly configured loopback
server, seeds through the product use cases and drives ``LocalRuntime`` ticks with a
test clock. Effects are counted from the target database only. A simulated process
loss raises a ``BaseException`` instead of exiting, and the restart builds a new
runtime from the persisted journal. Nothing contacts a real target or a model.
"""

import os
import secrets
import subprocess
import sys
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import psycopg
import pytest
from fastapi.testclient import TestClient
from passish_api.adapters.environment_postgres import PostgresEnvironmentStore
from passish_api.adapters.identity import Settings
from passish_api.adapters.mission_views_postgres import PostgresMissionApiStore
from passish_api.adapters.postgres import PostgresStore
from passish_api.adapters.synthetic_targets import FaultMode, SyntheticTargets, WorkerLockHeld
from passish_api.application.admission import Lease, wire
from passish_api.application.local_runtime import plan_for
from passish_api.application.mission_api import MissionApi, MissionView, PrincipalCommand
from passish_api.application.mission_contract import encode_time
from passish_api.application.registry import Principal, RegistryService
from passish_api.application.runtime import Attempt
from passish_api.domain.assignment import WorkKind
from passish_api.domain.mission import (
    CleanupStatus,
    MissionRejected,
    MissionState,
    RejectionCode,
)
from passish_api.domain.resources import ResourceKind, Resources
from passish_api.local_runtime import (
    LIMITS,
    LocalConfig,
    LocalProduct,
    LocalRuntime,
    LocalSettings,
    LocalState,
    compose_api,
    seed,
    work_for,
)
from psycopg import sql
from psycopg.conninfo import make_conninfo

from tests.postgres_support import Database, provision_database

S = MissionState
START = datetime(2026, 12, 15, 9, 0, tzinfo=UTC)
TERMINAL = {S.COMPLETED, S.FAILED, S.CANCELLED}


class Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


class Killed(BaseException):
    """Simulated abrupt process loss; nothing after it runs in the old runtime."""


def kill(key: str) -> None:
    raise Killed(key)


class Local:
    def __init__(self, database: Database, target_url: str, journal: Path) -> None:
        self.database = database
        self.targets = SyntheticTargets(target_url)
        self.journal = journal
        self.clock = Clock()
        self.owner = Principal("owner-" + secrets.token_hex(4), True)
        views = PostgresMissionApiStore(database.runtime_url)
        self.admission = wire(views, LocalSettings().admission(), self.clock)
        self.api = MissionApi(self.admission, views)
        registry = RegistryService(PostgresStore(database.runtime_url))
        self.state = seed(self.owner, registry, self.admission, self.targets, self.clock.now)
        self.runtime = self.restart()

    def restart(self) -> LocalRuntime:
        self.runtime = LocalRuntime(
            self.database.runtime_url,
            self.targets,
            self.state,
            self.journal,
            LocalSettings(),
            self.clock,
            kill,
        )
        return self.runtime

    def ids(self, name: str) -> tuple[UUID, UUID]:
        return UUID(self.state.organization_id), UUID(self.state.products[name].product_id)

    def explicit_shop(self, key: str = "shop-regression", objective: str | None = None) -> UUID:
        org, shop = self.ids("shop")
        body = self.state.examples["shop_regression"]
        if objective is not None:  # Distinct work; identical requests coalesce.
            body = {**body, "work": {**body["work"], "objective": objective}}
        result = self.api.create(self.owner, org, shop, key, body)
        assert result.mission is not None
        return UUID(result.mission.ref.mission_id)

    def view(self, name: str, mission: UUID) -> MissionView:
        org, product = self.ids(name)
        return self.api.get(self.owner, org, product, mission)

    def approve(self, mission: UUID) -> None:
        org, shop = self.ids("shop")
        current = self.view("shop", mission).mission
        assert current.state is S.AWAITING_APPROVAL and current.plan is not None
        self.api.command(
            self.owner,
            org,
            shop,
            mission,
            f"approve-{mission}",
            PrincipalCommand.APPROVE,
            current.revision,
            {
                "plan_revision": current.plan.revision,
                "permitted_actions": ["submit_order"],
                "expires_at": encode_time(self.clock.now + timedelta(minutes=30)),
            },
        )

    def missions(self, name: str) -> list[Any]:
        org, product = self.ids(name)
        return self.api.list_missions(self.owner, org, product, [], 50, None).items

    def drive(self, until: Any, ticks: int = 40) -> None:
        for _ in range(ticks):
            if until():
                return
            self.runtime.tick()
            self.clock.advance(1)
        assert until(), "condition not reached"

    def effects(self, name: str) -> dict[str, int]:
        ledger = self.targets.ledger(self.state.scope(name))
        counts: dict[str, int] = {}
        for row in ledger["effects"]:
            counts[row["operation_key"]] = counts.get(row["operation_key"], 0) + 1
        return counts

    def submissions(self, name: str, task: str) -> int:
        ledger = self.targets.ledger(self.state.scope(name))
        return sum(1 for r in ledger["submissions"] if r["task_id"] == task)


@pytest.fixture
def database() -> Generator[Database]:
    with provision_database() as provisioned:
        yield provisioned


@pytest.fixture
def target_url(database: Database) -> Generator[str]:
    name = "passish_target_" + secrets.token_hex(8)
    with psycopg.connect(database.admin_url, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        yield make_conninfo(database.admin_url, dbname=name)
    finally:
        with psycopg.connect(database.admin_url, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


@pytest.fixture
def local(database: Database, target_url: str, tmp_path: Path) -> Local:
    return Local(database, target_url, tmp_path / "journal.json")


def state_of(local: Local, name: str, mission: UUID) -> MissionState:
    return local.view(name, mission).mission.state


def released(local: Local, name: str, mission: UUID) -> bool:
    current = local.view(name, mission).mission
    return current.terminal and current.cleanup.status is CleanupStatus.RELEASED


# -- journeys ---------------------------------------------------------------------------------


def test_explicit_shop_waits_for_approval_and_booking_policy_runs_while_shop_busy(local: Local):
    shop = local.explicit_shop()
    # Duplicate explicit input replays the same mission.
    assert local.explicit_shop() == shop
    local.drive(lambda: state_of(local, "shop", shop) is S.AWAITING_APPROVAL)
    for _ in range(3):
        local.runtime.tick()
    # No lease, assignment or effect is taken while approval is pending.
    view = local.view("shop", shop)
    assert view.mission.state is S.AWAITING_APPROVAL and view.assignments == []
    assert local.effects("shop") == {}
    assert view.mission.plan is not None
    assert [t.task_id for t in view.mission.plan.tasks] == ["seed", "order"]

    local.approve(shop)
    local.targets.arm(local.state.scope("shop"), "order", FaultMode.LOSE_RESPONSE)
    local.drive(lambda: state_of(local, "shop", shop) is S.RUNNING)
    local.targets.emit(local.state.scope("booking"), "r7")
    local.drive(lambda: bool(local.missions("booking")))
    booking = UUID(local.missions("booking")[0].ref.mission_id)
    # The shop is still busy when the booking check is admitted and planned.
    assert state_of(local, "shop", shop) not in TERMINAL
    local.drive(lambda: released(local, "shop", shop) and released(local, "booking", booking))
    shop_view, booking_view = local.view("shop", shop), local.view("booking", booking)
    assert shop_view.mission.state is S.COMPLETED
    assert booking_view.mission.state is S.COMPLETED
    assert booking_view.mission.approval is None  # Preauthorized by the enabled policy.
    # Exactly one effect per operation key, counted from target records.
    for name, view in (("shop", shop_view), ("booking", booking_view)):
        keys = {a.operation_key for a in view.assignments}
        assert local.effects(name) == dict.fromkeys(keys, 1)
    assert local.submissions("shop", "order") == 1
    # The lost response was settled by reconciliation from the target, not by the worker.
    (round_,) = shop_view.rounds
    assert (round_.result, round_.decision) == ("present", "completed")
    history = local.api.history(local.owner, *local.ids("shop"), shop, 0, 100)
    assert "interrupt" in [event.command for event in history]
    # Cleanup was confirmed by the independent inventory for both missions.
    for view in (shop_view, booking_view):
        assert view.mission.cleanup.status is CleanupStatus.RELEASED
        assert (view.mission.cleanup.confirmation_ref or "").startswith("lease:")
    assert all(not v for v in _inventory(local).values())
    assert all(a.reserved == Resources() for a in _accounts(local, "shop"))


def test_duplicate_release_event_delivery_replays_without_a_second_mission(local: Local):
    scope = local.state.scope("booking")
    local.targets.emit(scope, "r7")
    local.drive(lambda: bool(local.missions("booking")))
    local.drive(lambda: local.missions("booking")[0].state in TERMINAL)
    # Redeliver every event from the start, as after a lost offset.
    with psycopg.connect(local.targets.database_url) as conn:
        conn.execute("DELETE FROM event_offsets")
    for _ in range(3):
        local.runtime.tick()
        local.clock.advance(1)
    assert len(local.missions("booking")) == 1


def test_exit_after_commit_restart_after_lease_expiry_reconciles_once(local: Local):
    shop = local.explicit_shop()
    local.drive(lambda: state_of(local, "shop", shop) is S.AWAITING_APPROVAL)
    local.approve(shop)
    local.targets.arm(local.state.scope("shop"), "order", FaultMode.EXIT_AFTER_COMMIT)
    with pytest.raises(Killed):
        for _ in range(30):
            local.runtime.tick()
            local.clock.advance(1)
    order = next(a for a in local.view("shop", shop).assignments if a.task_id == "order")
    assert local.effects("shop")[order.operation_key] == 1
    # The worker stays down beyond its claim; the restarted one fences and reconciles.
    local.clock.advance(LocalSettings().lease_for.total_seconds() + 5)
    local.restart()
    local.drive(lambda: released(local, "shop", shop))
    view = local.view("shop", shop)
    assert view.mission.state is S.COMPLETED
    assert local.effects("shop")[order.operation_key] == 1
    assert local.submissions("shop", "order") == 1
    assert [(r.result, r.decision) for r in view.rounds] == [("present", "completed")]
    commands = [e.command for e in local.api.history(local.owner, *local.ids("shop"), shop, 0, 100)]
    assert "interrupt" in commands and commands[-1] == "record_cleanup"


def test_exit_after_commit_restart_within_lease_replays_and_attaches(local: Local):
    shop = local.explicit_shop()
    local.drive(lambda: state_of(local, "shop", shop) is S.AWAITING_APPROVAL)
    local.approve(shop)
    local.targets.arm(local.state.scope("shop"), "order", FaultMode.EXIT_AFTER_COMMIT)
    with pytest.raises(Killed):
        for _ in range(30):
            local.runtime.tick()
            local.clock.advance(1)
    local.restart()
    local.drive(lambda: state_of(local, "shop", shop) in TERMINAL)
    view = local.view("shop", shop)
    assert view.mission.state is S.COMPLETED
    order = next(a for a in view.assignments if a.task_id == "order")
    assert local.effects("shop")[order.operation_key] == 1
    assert local.submissions("shop", "order") == 1
    assert view.rounds == []  # The replayed activity found the committed order by lookup.
    assert local.runtime.engine.journal.activity_runs  # Restored from the persisted journal.


def test_timeline_and_reconcile_are_served_by_the_real_api(local: Local):
    token = secrets.token_urlsafe(32)
    settings = Settings(local.database.runtime_url, {token: local.owner})
    config = LocalConfig(local.targets.database_url, local.database.runtime_url, settings)
    client = TestClient(compose_api(config))
    org, shop_id = local.ids("shop")
    base = f"/api/v1/organizations/{org}/products/{shop_id}"
    headers = {"Authorization": f"Bearer {token}"}
    created = client.post(
        f"{base}/missions",
        json={"request_key": "ui-shop", **local.state.examples["shop_regression"]},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    shop = UUID(created.json()["mission"]["mission_id"])
    local.drive(lambda: state_of(local, "shop", shop) is S.AWAITING_APPROVAL)
    local.approve(shop)
    local.drive(lambda: state_of(local, "shop", shop) in TERMINAL)
    history = client.get(f"{base}/missions/{shop}/history", headers=headers)
    assert history.status_code == 200
    states = [e["to_state"] for e in history.json()["items"]]
    assert states[0] == "created" and "completed" in states
    # Recovery is configured in this composition: nothing is uncertain, so it is refused
    # as an illegal transition rather than as an unconfigured target.
    assert client.get(f"{base}/missions/{shop}", headers=headers).status_code == 200
    revision = local.view("shop", shop).mission.revision
    refused = client.post(
        f"{base}/missions/{shop}/reconcile",
        json={"request_key": "r1", "expected_revision": revision},
        headers=headers,
    )
    assert refused.status_code == 409
    assert refused.json()["error"]["details"]["reason"] == "illegal_transition"


def test_second_shop_mission_claims_only_on_its_own_ready_lease(local: Local):
    first, second = (
        local.explicit_shop("shop-a"),
        local.explicit_shop("shop-b", "Second checkout regression"),
    )
    local.drive(
        lambda: all(state_of(local, "shop", m) is S.AWAITING_APPROVAL for m in (first, second))
    )
    local.approve(first)
    local.approve(second)
    local.targets.emit(local.state.scope("booking"), "r7")
    claims: list[tuple[str, str, str | None]] = []
    _record_claims(local, claims)
    local.drive(lambda: bool(local.missions("booking")))
    booking = UUID(local.missions("booking")[0].ref.mission_id)
    done = [("shop", first), ("shop", second), ("booking", booking)]
    local.drive(lambda: all(released(local, n, m) for n, m in done), ticks=120)
    # Every claim was made by the mission holding its environment's live, ready lease.
    assert claims and all(mission == holder for _, mission, holder in claims)
    order = [mission for _, mission, _ in claims]
    for mission in (first, second, booking):
        assert str(mission) in order
    # Booking progressed independently while the second shop mission was still waiting.
    assert order.index(str(booking)) < order.index(str(second))
    for name, mission in done:
        view = local.view(name, mission)
        assert view.mission.state is S.COMPLETED
        keys = {a.operation_key for a in view.assignments}
        assert {k: local.effects(name)[k] for k in keys} == dict.fromkeys(keys, 1)
    first_lease, second_lease = (_leases(local, m)[0] for m in (first, second))
    assert {first_lease["generation"], second_lease["generation"]} == {1, 2}
    assert all(not v for v in _inventory(local).values())


def test_restart_between_release_and_report_confirms_cleanup_once(local: Local):
    shop = local.explicit_shop()
    local.drive(lambda: state_of(local, "shop", shop) is S.AWAITING_APPROVAL)
    local.approve(shop)
    steward = local.runtime.environments
    original = steward.report

    def lost_report(scope: Any, lease: Any) -> bool:
        if lease.mission_id == str(shop) and lease.state.value == "released":
            raise Killed("after release, before report")
        return original(scope, lease)

    steward.report = lost_report
    with pytest.raises(Killed):
        local.drive(lambda: False, ticks=60)
    view = local.view("shop", shop)
    assert view.mission.state is S.COMPLETED
    assert view.mission.cleanup.status is CleanupStatus.PENDING
    (lease,) = _leases(local, shop)
    assert lease["state"] == "released"
    # Another mission takes the environment before the restart, exactly as the steward
    # would lease it, so the environment's current lease is no longer the shop's.
    successor = local.explicit_shop("shop-successor", "Successor checkout regression")
    org, product = local.ids("shop")
    environment = UUID(local.state.products["shop"].environment_id)
    local.restart()
    taken = local.runtime.environments.environments.acquire(
        org,
        product,
        successor,
        environment,
        f"{successor}:environment",
        "local-runtime",
        LocalSettings().lease_ttl,
        Resources.of({ResourceKind.WORKER_SLOTS: 1}),
    )
    assert taken.mission_id == str(successor)
    local.drive(lambda: released(local, "shop", shop))
    view = local.view("shop", shop)
    assert view.mission.cleanup.confirmation_ref == f"lease:{lease['lease_id']}:1"
    # One release and one inventory confirmation for the shop lease, across both runs.
    assert _log(local, lease["lease_id"]).count("environment.releasing") == 1
    assert _log(local, lease["lease_id"]).count("environment.cleanup_confirmed") == 1
    for _ in range(3):
        local.runtime.tick()
        local.clock.advance(1)
    history = local.api.history(local.owner, org, product, shop, 0, 100)
    assert [e.command for e in history].count("record_cleanup") == 2  # Pending, then released.
    # The successor then proceeds on its own lease.
    local.approve(successor)
    local.drive(lambda: released(local, "shop", successor), ticks=60)
    assert local.view("shop", successor).mission.state is S.COMPLETED


def test_cleanup_report_retries_a_stale_revision(local: Local):
    shop = local.explicit_shop()
    local.drive(lambda: state_of(local, "shop", shop) is S.AWAITING_APPROVAL)
    local.approve(shop)
    steward = local.runtime.environments
    original = steward.receive
    refused: list[str] = []

    def stale_once(ref: Any, event_id: str, command: Any, revision: int, arguments: Any) -> Any:
        if event_id.endswith(":released:") and not refused:
            refused.append(event_id)
            raise MissionRejected(RejectionCode.STALE_REVISION, "another command won")
        return original(ref, event_id, command, revision, arguments)

    steward.receive = stale_once
    local.drive(lambda: released(local, "shop", shop), ticks=60)
    assert len(refused) == 1
    (lease,) = _leases(local, shop)
    assert _log(local, lease["lease_id"]).count("environment.releasing") == 1


def test_booking_reader_fixture_is_a_separate_operator_step(local: Local):
    """The #71 tool, run as the guide shows, scopes a separate reader to booking."""

    org, booking = local.ids("booking")
    _, shop_id = local.ids("shop")
    env = {**os.environ, "PASSISH_DATABASE_URL": local.database.migration_url}
    base = [sys.executable, "-m", "passish_api.access"]
    who = ["--organization", str(org), "--principal", "booking-reader"]
    # The runtime and the seed write no membership for the reader.
    with psycopg.connect(local.database.runtime_url) as conn:
        rows = conn.execute(
            "SELECT principal_id FROM memberships WHERE organization_id = %s", (org,)
        ).fetchall()
    assert [r[0] for r in rows] == [local.owner.principal_id]
    for command in (["restrict", *who], ["grant", *who, "--product", str(booking)]):
        subprocess.run([*base, *command], check=True, env=env, capture_output=True)
    token = secrets.token_urlsafe(32)
    reader = Principal("booking-reader", False)
    settings = Settings(local.database.runtime_url, {token: reader})
    config = LocalConfig(local.targets.database_url, local.database.runtime_url, settings)
    client = TestClient(compose_api(config))
    headers = {"Authorization": f"Bearer {token}"}
    prefix = f"/api/v1/organizations/{org}/products"
    assert client.get(f"{prefix}/{booking}/missions", headers=headers).status_code == 200
    assert client.get(f"{prefix}/{shop_id}/missions", headers=headers).status_code == 404
    # Revoking the last grant narrows the reader to nothing.
    subprocess.run(
        [*base, "revoke", *who, "--product", str(booking)], check=True, env=env, capture_output=True
    )
    assert client.get(f"{prefix}/{booking}/missions", headers=headers).status_code == 404


# -- targets, keys and configuration -----------------------------------------------------------


def test_targets_use_the_full_operation_key_across_plan_revisions(local: Local):
    scope = local.state.scope("shop")
    deadline = START + timedelta(hours=1)
    mission = "00000000-0000-4000-8000-000000000001"
    first, second = (
        Attempt("x", "i", scope, mission, "a", f"{mission}:{rev}:order", 1, 1, "w", deadline)
        for rev in (1, 2)
    )
    local.targets.submit(first)
    assert local.targets.lookup(first) and not local.targets.lookup(second)
    local.targets.submit(second)  # A new plan revision is a distinct operation.
    assert local.effects("shop") == {first.operation_key: 1, second.operation_key: 1}
    # A retry of the same key on the fencing shop never commits a second effect.
    with pytest.raises(Exception, match="refused duplicate"):
        local.targets.submit(first)
    assert local.effects("shop")[first.operation_key] == 1
    assert local.submissions("shop", "order") == 3


def test_single_worker_lock(local: Local):
    with local.targets.worker_lock():
        with pytest.raises(WorkerLockHeld), local.targets.worker_lock():
            pass
    with local.targets.worker_lock():
        pass


def test_plan_is_deterministic():
    environment = "00000000-0000-4000-8000-0000000000e1"
    product = LocalProduct("shop", "p", environment, "r7", True, "submit_order", "w")
    work = work_for(product, "Checkout regression", WorkKind.REGRESSION)
    plan = plan_for(work)
    assert plan == plan_for(work)
    tasks = [(t.task_id, sorted(t.actions)) for t in plan.tasks]
    assert tasks == [("seed", []), ("order", ["submit_order"])]
    assert [(e.before, e.after) for e in plan.edges] == [("seed", "order")]
    assert all(t.max_attempts == LIMITS.max_attempts_per_task for t in plan.tasks)


def test_local_configuration_fails_closed(monkeypatch: pytest.MonkeyPatch):
    for name in ("PASSISH_ENVIRONMENT", "PASSISH_LOCAL_TARGET_URL", "PASSISH_DATABASE_URL"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(RuntimeError, match="PASSISH_ENVIRONMENT=local"):
        LocalConfig.from_environment(False, False)
    monkeypatch.setenv("PASSISH_ENVIRONMENT", "local")
    with pytest.raises(RuntimeError, match="TARGET_URL"):
        LocalConfig.from_environment(False, False)
    monkeypatch.setenv("PASSISH_LOCAL_TARGET_URL", "postgresql://127.0.0.1/t")
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        LocalConfig.from_environment(True, False)
    monkeypatch.setenv("PASSISH_DATABASE_URL", "postgresql://127.0.0.1/t")
    with pytest.raises(RuntimeError, match="separate database"):
        LocalConfig.from_environment(True, False)


def test_default_application_does_not_load_the_local_runtime():
    code = (
        "import sys, passish_api.main as m; "
        "assert 'passish_api.local_runtime' not in sys.modules; "
        "assert 'passish_api.adapters.synthetic_targets' not in sys.modules"
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("PASSISH_")}
    subprocess.run([sys.executable, "-c", code], check=True, env=env)


def test_state_file_is_private_and_round_trips(local: Local, tmp_path: Path):
    path = tmp_path / "state.json"
    local.state.save(path)
    assert path.stat().st_mode & 0o777 == 0o600
    assert LocalState.load(path) == local.state
    with pytest.raises(FileExistsError):
        local.state.save(path)


# -- helpers ----------------------------------------------------------------------------------


def _record_claims(local: Local, claims: list[tuple[str, str, str | None]]) -> None:
    """Record each claim with the mission holding a live, ready lease at that moment."""

    admission = local.runtime.admission
    original = admission.claim
    leases = PostgresEnvironmentStore(local.database.runtime_url)
    environments = {p.product_id: p.environment_id for p in local.state.products.values()}

    def claim(organization_id: UUID, worker_id: str) -> Lease | None:
        lease = original(organization_id, worker_id)
        if lease is not None:
            environment = environments[lease.scope.product_id]
            with leases.transaction() as tx:
                current = tx.current_lease(lease.scope, environment, lock=False)
            holder = None
            if current is not None and current.state.value == "ready":
                holder = current.mission_id
            claims.append((lease.scope.product_id, lease.mission_id, holder))
        return lease

    admission.claim = claim


def _leases(local: Local, mission: UUID) -> list[dict[str, Any]]:
    with psycopg.connect(local.database.runtime_url) as conn:
        rows = conn.execute(
            "SELECT document FROM environment_leases WHERE mission_id = %s "
            "ORDER BY generation DESC",
            (mission,),
        ).fetchall()
    return [row[0] for row in rows]


def _log(local: Local, lease_id: str) -> list[str]:
    with psycopg.connect(local.database.runtime_url) as conn:
        rows = conn.execute(
            "SELECT event_type FROM environment_log WHERE lease_id = %s ORDER BY 1",
            (UUID(lease_id),),
        ).fetchall()
    return [row[0] for row in rows]


def _inventory(local: Local) -> dict[str, int]:
    with psycopg.connect(local.targets.database_url) as conn:
        rows = conn.execute("SELECT product_id, count(*) FROM environments GROUP BY 1").fetchall()
    return {str(r[0]): int(r[1]) for r in rows}


def _accounts(local: Local, name: str) -> list[Any]:
    org, product = local.ids(name)
    status = local.api.status(local.owner, org, product)
    return [a for a in status.accounts.values() if a is not None]
