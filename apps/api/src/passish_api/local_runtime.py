"""Opt-in local two-product mission runtime (#70): composition root and command line.

This module is a second composition root beside ``main.py``. It is never imported by
the default application, which keeps starting unconfigured and failing closed. It wires
the existing admission, runtime relay, recovery and environment use cases to
deterministic synthetic shop and booking targets, a deterministic planner and
evaluator and a trusted local release-event source, for local acceptance only.

    python -m passish_api.local_runtime seed --state FILE --owner PRINCIPAL
    python -m passish_api.local_runtime api --state FILE --port PORT
    python -m passish_api.local_runtime worker --state FILE --journal FILE
    python -m passish_api.local_runtime emit --state FILE --product booking
    python -m passish_api.local_runtime fault --state FILE --product shop --task order \\
        --mode exit-after-commit
    python -m passish_api.local_runtime ledger --state FILE

Every command requires ``PASSISH_ENVIRONMENT=local`` and ``PASSISH_LOCAL_TARGET_URL``,
a dedicated disposable target database. ``seed``, ``api`` and ``worker`` also need the
runtime-role ``PASSISH_DATABASE_URL``; ``seed`` and ``api`` need
``PASSISH_LOCAL_IDENTITIES``. The API binds loopback only and exposes no worker
operations. See ``docs/local-runtime.md``.
"""

import argparse
import json
import os
import secrets
import signal
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

from fastapi import FastAPI

from passish_api.adapters.environment_postgres import PostgresEnvironmentStore
from passish_api.adapters.identity import Settings
from passish_api.adapters.inprocess_workflow import InProcessWorker
from passish_api.adapters.journal_file import PersistentEngine, load_journal
from passish_api.adapters.mission_views_postgres import PostgresMissionApiStore
from passish_api.adapters.postgres import PostgresStore
from passish_api.adapters.synthetic_targets import (
    FaultMode,
    InterruptAfterCommit,
    SyntheticTargets,
    WorkerLockHeld,
)
from passish_api.application.admission import AdmissionService, AdmissionSettings, Worker, wire
from passish_api.application.admission_contract import encode_work
from passish_api.application.environment import EnvironmentService, EnvironmentSettings
from passish_api.application.local_runtime import (
    EnvironmentSteward,
    Evaluator,
    LeaseHolder,
    LeaseSettings,
    Planner,
    ReleaseSource,
)
from passish_api.application.mission import utc_now
from passish_api.application.mission_api import MissionApi
from passish_api.application.recovery import RecoveryService, RecoverySettings
from passish_api.application.registration_contract import Registration
from passish_api.application.registry import Principal, RegistryService
from passish_api.application.runtime import (
    AttemptExecutor,
    RelaySettings,
    RuntimeRelay,
    WorkflowDelivery,
)
from passish_api.domain.admission import (
    PolicyMode,
    PolicyStatus,
    PolicyTerms,
    TriggerKind,
    WorkSpec,
)
from passish_api.domain.assignment import PriorityClass, WorkKind
from passish_api.domain.mission import MissionLimits, MissionScope
from passish_api.domain.registry import EntityKind
from passish_api.domain.resources import BudgetLevel, ResourceKind, Resources

INTERRUPT_EXIT = 75  # EX_TEMPFAIL: a controlled interruption, restart the worker.
STATE_FORMAT = 1
POLICY_ID = "booking-availability"


def _resources(worker: int, browser: int) -> Resources:
    return Resources.of({ResourceKind.WORKER_SLOTS: worker, ResourceKind.BROWSER_SLOTS: browser})


@dataclass(frozen=True)
class LocalSettings:
    """Local placeholders chosen for quick feedback, not measured values.

    ``lease_for`` bounds how long a stopped worker's claim blocks recovery: a worker
    restarted within it resumes the engine instance; after it the assignment is fenced
    as uncertain and reconciled from target records.
    """

    lease_for: timedelta = timedelta(seconds=20)
    tick: float = 1.0
    revisit_after: timedelta = timedelta(seconds=10)
    lease_ttl: timedelta = timedelta(minutes=10)
    claims_per_tick: int = 4

    def admission(self) -> AdmissionSettings:
        return AdmissionSettings(lease_for=self.lease_for)

    def recovery(self) -> RecoverySettings:
        return RecoverySettings(reconciler="local-reconciler", revisit_after=self.revisit_after)


# -- local state -------------------------------------------------------------------------------


@dataclass(frozen=True)
class LocalProduct:
    name: str
    product_id: str
    environment_id: str
    target_revision: str
    fencing: bool
    action: str
    worker_id: str


@dataclass(frozen=True)
class LocalState:
    """Identifiers written by ``seed``; synthetic, no credentials."""

    organization_id: str
    products: dict[str, LocalProduct]
    policy_id: str = POLICY_ID
    examples: dict[str, Any] = field(default_factory=dict)

    def scope(self, name: str) -> MissionScope:
        return MissionScope(self.organization_id, self.products[name].product_id)

    @property
    def scopes(self) -> frozenset[MissionScope]:
        return frozenset(self.scope(name) for name in self.products)

    def to_json(self) -> dict[str, Any]:
        return {
            "format": STATE_FORMAT,
            "organization_id": self.organization_id,
            "products": {name: vars(p) for name, p in sorted(self.products.items())},
            "policy_id": self.policy_id,
            "examples": self.examples,
        }

    @classmethod
    def load(cls, path: Path) -> "LocalState":
        data = json.loads(path.read_text())
        if data.get("format") != STATE_FORMAT:
            raise RuntimeError("Unsupported local state format")
        products = {name: LocalProduct(**p) for name, p in data["products"].items()}
        return cls(data["organization_id"], products, data["policy_id"], data["examples"])

    def save(self, path: Path) -> None:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w") as file:
            json.dump(self.to_json(), file, indent=2, sort_keys=True)


# -- configuration ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LocalConfig:
    target_url: str = field(repr=False)
    database_url: str | None = field(default=None, repr=False)
    settings: Settings | None = field(default=None, repr=False)

    @classmethod
    def from_environment(cls, database: bool, identities: bool) -> "LocalConfig":
        if os.environ.get("PASSISH_ENVIRONMENT") != "local":
            raise RuntimeError("The local runtime requires PASSISH_ENVIRONMENT=local")
        target = os.environ.get("PASSISH_LOCAL_TARGET_URL")
        if target is None or target == "":
            raise RuntimeError("The local runtime requires PASSISH_LOCAL_TARGET_URL")
        database_url = os.environ.get("PASSISH_DATABASE_URL") or None
        if database and database_url is None:
            raise RuntimeError("This command requires PASSISH_DATABASE_URL")
        if database_url is not None and database_url == target:
            raise RuntimeError("Target records must live in a separate database")
        settings = Settings.from_environment() if identities else None
        return cls(target, database_url, settings)


# -- seed ------------------------------------------------------------------------------------

LIMITS = MissionLimits(3, 4, 9, 3, 3, 2, timedelta(hours=1))
PRODUCTS = (
    # name, fencing target, admitted action
    ("shop", True, "submit_order"),
    ("booking", False, "reserve_slot"),
)
TARGET_REVISION = "r7"


def work_for(product: LocalProduct, objective: str, kind: WorkKind) -> WorkSpec:
    return WorkSpec(
        objective,
        product.target_revision,
        product.environment_id,
        "browser-default",
        frozenset({f"{product.name}_record"}),
        frozenset({product.action}),
        frozenset({"browser"}),
        kind,
        PriorityClass.STANDARD,
        _resources(1, 1),
        _resources(3, 3),
        LIMITS,
    )


def seed(
    principal: Principal,
    registry: RegistryService,
    admission: AdmissionService,
    targets: SyntheticTargets,
    now: datetime,
) -> LocalState:
    """Register the synthetic organization through the same use cases as the API."""

    targets.install()
    org = registry.create_organization(
        principal,
        Registration(f"synthetic-local-{secrets.token_hex(4)}", "Synthetic local"),
        "local-seed",
    ).entity_id
    products = {}
    for name, fencing, action in PRODUCTS:
        product = registry.register(
            principal,
            EntityKind.PRODUCT,
            org,
            None,
            Registration(name, name.title()),
            f"seed-{name}",
        ).entity_id
        environment = registry.register(
            principal,
            EntityKind.ENVIRONMENT,
            org,
            product,
            Registration("staging", "Staging"),
            f"seed-{name}-staging",
        ).entity_id
        worker_id = f"local-{name}-worker"
        local = LocalProduct(
            name, str(product), str(environment), TARGET_REVISION, fencing, action, worker_id
        )
        admission.configure_budget(
            principal, org, product, BudgetLevel.PRODUCT, _resources(4, 4), _resources(1, 1)
        )
        admission.register_worker(
            principal,
            org,
            product,
            Worker(worker_id, frozenset({str(product)}), frozenset({"browser"}), True),
        )
        targets.register(MissionScope(str(org), str(product)), name, fencing, TARGET_REVISION)
        products[name] = local
    shop, booking = products["shop"], products["booking"]
    admission.configure_budget(
        principal,
        org,
        UUID(shop.product_id),
        BudgetLevel.ORGANIZATION,
        _resources(6, 6),
        _resources(2, 2),
    )
    terms = PolicyTerms(
        PolicyMode.PREAUTHORIZED,
        frozenset({TriggerKind.RELEASE_EVENT}),
        work_for(booking, "Booking availability check on release", WorkKind.EXPLORATION),
        timedelta(0),
        2,
        timedelta(hours=1),
        _resources(10, 10),
        now + timedelta(days=30),
    )
    created = admission.put_policy(
        principal, org, UUID(booking.product_id), POLICY_ID, terms, None, "seed-policy"
    )
    admission.set_policy_status(
        principal,
        org,
        UUID(booking.product_id),
        POLICY_ID,
        PolicyStatus.ENABLED,
        created.version,
        "seed-policy-enable",
    )
    explicit = work_for(shop, "Checkout regression on synthetic release r7", WorkKind.REGRESSION)
    examples = {"shop_regression": {"work": encode_work(explicit), "fresh": False}}
    return LocalState(str(org), products, POLICY_ID, examples)


# -- composition -------------------------------------------------------------------------------


def compose_api(config: LocalConfig, local: LocalSettings = LocalSettings()) -> FastAPI:
    """The real application with the synthetic recovery target configured."""

    from passish_api.main import create_app  # The default root stays free of this module.

    assert config.database_url is not None and config.settings is not None
    views = PostgresMissionApiStore(config.database_url)
    admission = wire(views, local.admission())
    targets = SyntheticTargets(config.target_url)
    recovery = RecoveryService(admission, views, targets, local.recovery())
    return create_app(config.settings, missions=MissionApi(admission, views, recovery))


def _exit_now(key: str) -> None:
    print(f"worker interrupted after commit of {key}; exiting", file=sys.stderr, flush=True)
    os._exit(INTERRUPT_EXIT)  # Simulates abrupt loss: no cleanup, no acknowledgement.


class LocalRuntime:
    """One worker process: event source, actors, relay, engine and recovery."""

    def __init__(
        self,
        database_url: str,
        targets: SyntheticTargets,
        state: LocalState,
        journal: Path,
        local: LocalSettings = LocalSettings(),
        clock: Callable[[], datetime] = utc_now,
        on_interrupt: Callable[[str], None] = _exit_now,
    ) -> None:
        views = PostgresMissionApiStore(database_url)
        leases = PostgresEnvironmentStore(database_url)
        self.state = state
        self.local = local
        self.on_interrupt = on_interrupt
        self.admission = admission = wire(views, local.admission(), clock)
        # Claims and the dispatch recheck also require the mission's own ready lease.
        admission.readiness_holder = LeaseHolder(leases)
        missions = admission.missions
        self.engine = PersistentEngine(load_journal(journal), journal)
        delivery = WorkflowDelivery(views, {self.engine.name: self.engine}, self.engine.name, clock)
        self.recovery = RecoveryService(admission, views, targets, local.recovery())
        self.relay = RuntimeRelay(
            admission,
            views,
            delivery,
            RelaySettings(interval_s=local.tick),
            clock,
            self.recovery,
        )
        executor = AttemptExecutor(admission, views, targets)
        self.worker = InProcessWorker(self.engine.journal, executor.execute)
        scopes = state.scopes
        environments = EnvironmentService(
            leases, targets, targets, admission, EnvironmentSettings(), clock
        )
        lease_settings = LeaseSettings(
            ttl=local.lease_ttl, cleanup_estimate=Resources.of({ResourceKind.WORKER_SLOTS: 1})
        )
        self.events = ReleaseSource(targets, views, admission, scopes)
        self.planner = Planner(views, missions, scopes)
        self.environments = EnvironmentSteward(
            views, missions, scopes, environments, leases, lease_settings
        )
        self.evaluator = Evaluator(views, missions, scopes, targets)

    def _claim(self) -> int:
        claimed = 0
        organization = UUID(self.state.organization_id)
        for product in self.state.products.values():
            for _ in range(self.local.claims_per_tick):
                if self.admission.claim(organization, product.worker_id) is None:
                    break
                claimed += 1
        return claimed

    def _execute(self) -> int:
        try:
            completed = self.worker.run()
        except InterruptAfterCommit as interrupt:
            # Abrupt loss: this pass is not persisted, as after a real process exit.
            self.on_interrupt(str(interrupt))
            raise
        except Exception:
            self.engine.save()
            raise
        self.engine.save()
        return completed

    def tick(self) -> dict[str, int]:
        """One bounded pass. A failing step is reported and the next steps still run."""

        steps: list[tuple[str, Callable[[], int]]] = [
            ("events", lambda: len(self.events.poll())),
            ("planned", self.planner.consume),
            ("environments", self.environments.consume),
            ("claimed", self._claim),
            ("relay", lambda: sum(vars(self.relay.tick()).values())),
            ("executed", self._execute),
            ("observed", self.relay.observe),
            ("evaluated", self.evaluator.consume),
            ("cleanup", self.environments.sweep),
        ]
        report = {}
        for name, step in steps:
            try:
                report[name] = step()
            except InterruptAfterCommit:
                raise
            except Exception as error:  # noqa: BLE001 - keep serving; state shows the rest.
                print(f"local runtime: {name} failed: {type(error).__name__}", file=sys.stderr)
                report[name] = -1
        return report

    def run(self, stop: threading.Event) -> None:
        while not stop.is_set():
            self.tick()
            stop.wait(self.local.tick)


# -- command line ------------------------------------------------------------------------------


def _scope(state: LocalState, name: str) -> MissionScope:
    if name not in state.products:
        raise SystemExit(f"unknown product {name!r}; expected one of {sorted(state.products)}")
    return state.scope(name)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m passish_api.local_runtime")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("seed", "api", "worker", "emit", "fault", "ledger"):
        command = commands.add_parser(name)
        command.add_argument("--state", type=Path, required=True)
        if name == "seed":
            command.add_argument("--owner", required=True, help="configured principal_id")
        if name == "api":
            command.add_argument("--port", type=int, required=True)
        if name == "worker":
            command.add_argument("--journal", type=Path, required=True)
        if name in ("emit", "fault"):
            command.add_argument("--product", required=True)
        if name == "fault":
            command.add_argument("--task", required=True)
            command.add_argument("--mode", choices=[m.value for m in FaultMode], required=True)
    args = parser.parse_args(argv)
    database = args.command in ("seed", "api", "worker")
    config = LocalConfig.from_environment(database, args.command in ("seed", "api"))
    targets = SyntheticTargets(config.target_url)
    if args.command == "seed":
        if args.state.exists():
            raise SystemExit("state file exists; seed a fresh database with a new state file")
        assert config.settings is not None and config.database_url is not None
        owner = next(
            (p for p in config.settings.identities.values() if p.principal_id == args.owner), None
        )
        if owner is None or not owner.can_create_organizations:
            raise SystemExit(
                "--owner must name a configured principal that can create organizations"
            )
        registry = RegistryService(PostgresStore(config.database_url))
        admission = wire(PostgresMissionApiStore(config.database_url))
        state = seed(owner, registry, admission, targets, utc_now())
        state.save(args.state)
        print(json.dumps({"seeded": state.organization_id}))
        return
    state = LocalState.load(args.state)
    if args.command == "api":
        import uvicorn

        uvicorn.run(compose_api(config), host="127.0.0.1", port=args.port, log_level="warning")
    elif args.command == "worker":
        assert config.database_url is not None
        stop = threading.Event()
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, lambda *_: stop.set())
        try:
            with targets.worker_lock():
                runtime = LocalRuntime(config.database_url, targets, state, args.journal)
                print("local worker running", file=sys.stderr, flush=True)
                runtime.run(stop)
        except WorkerLockHeld:
            raise SystemExit("another local worker holds the runtime lock") from None
    elif args.command == "emit":
        scope = _scope(state, args.product)
        revision = state.products[args.product].target_revision
        print(json.dumps({"release_event": targets.emit(scope, revision)}))
    elif args.command == "fault":
        scope = _scope(state, args.product)
        print(json.dumps({"fault": targets.arm(scope, args.task, FaultMode(args.mode))}))
    else:
        ledger = {name: targets.ledger(state.scope(name)) for name in sorted(state.products)}
        print(json.dumps(ledger, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
