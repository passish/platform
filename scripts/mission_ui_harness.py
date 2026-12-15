"""Disposable local mission API for #48 browser verification. Not a test, not a product.

Provisions a random database and a synthetic target database on the explicitly
configured loopback server (``PASSISH_TEST_ADMIN_URL``), seeds synthetic shop and
booking scenarios through the real application services, and serves the real
FastAPI application on loopback. Two ports serve the same database: one with the
synthetic recovery target configured and one with the default fail-closed
composition. A background driver plays the planner, workers and relay, so that
approved work actually runs. Bearer tokens are random and written only to the
given file with owner-only permissions. Everything it created is dropped on exit.

    PASSISH_TEST_ADMIN_URL=... uv run --frozen python -m scripts.mission_ui_harness \\
        --port 8000 --closed-port 8001 --tokens <private file>
"""

import argparse
import json
import os
import secrets
import signal
import threading
from contextlib import ExitStack
from typing import Any
from uuid import UUID

import psycopg
import uvicorn
from passish_api.adapters.identity import Settings
from passish_api.adapters.inprocess_workflow import Journal
from passish_api.adapters.mission_views_postgres import PostgresMissionApiStore
from passish_api.application.admission import wire
from passish_api.application.admission_contract import encode_terms
from passish_api.application.mission_api import MissionApi
from passish_api.application.recovery import RecoveryService, RecoverySettings
from passish_api.application.registry import Principal
from passish_api.domain.admission import PolicyMode, PolicyStatus
from passish_api.domain.mission import Command
from passish_api.main import create_app
from psycopg import sql
from psycopg.conninfo import make_conninfo

from tests.postgres_support import provision_database
from tests.test_mission_postgres import plan
from tests.test_recovery_postgres import RecoverableTarget, Recovery, lose_response
from tests.test_runtime_postgres import World

TARGET_SCHEMA = (
    "CREATE TABLE submissions (position bigint GENERATED ALWAYS AS IDENTITY, "
    "organization_id uuid, product_id uuid, operation_key text, kind text, "
    "generation integer, submitted_at timestamptz DEFAULT clock_timestamp())",
    "CREATE TABLE effects (organization_id uuid, product_id uuid, operation_key text, "
    "kind text, generation integer)",
    "CREATE UNIQUE INDEX effects_order_once ON effects "
    "(organization_id, product_id, operation_key) WHERE kind = 'order'",
)


def awaiting_approval(world: World, product: UUID, key: str, objective: str) -> str:
    admitted = world.admit(product, key, world.work(product, objective), fresh=True)
    current = world.run(admitted, Command.BEGIN_PLANNING)
    current = world.run(current, Command.SUBMIT_PLAN, {"plan": plan()})
    return current.mission.ref.mission_id


def seed(rt: Recovery) -> dict[str, Any]:
    world = rt.world
    scenarios: dict[str, Any] = {}
    for name, product in (("shop", world.shop), ("booking", world.booking)):
        scenarios[f"{name}_approval"] = awaiting_approval(
            world, product, f"{name}-approval", f"{name.title()} regression awaiting approval"
        )
        lease = rt.to_order(product, f"{name}-interrupted")
        lose_response(rt, lease)  # Committed at the target, response lost: uncertain.
        scenarios[f"{name}_uncertain"] = lease.mission_id
    service = world.service
    api = MissionApi(service, PostgresMissionApiStore(world.database.runtime_url))
    for product, policy in ((world.booking, "booking-availability"), (world.shop, "release-check")):
        terms = encode_terms(world.terms(product, mode=PolicyMode.PREAUTHORIZED))
        created = api.put_policy(world.owner, world.org, product, policy, terms, None, "seed")
        api.set_policy_status(
            world.owner, world.org, product, policy, PolicyStatus.ENABLED, created.version, "en"
        )
    return scenarios


def drive(rt: Recovery, stop: threading.Event) -> None:
    """Plan and run approved work; uncertain work is left for reconciliation."""

    while not stop.wait(2):
        try:
            rt.relay.consume_outbox()
            for worker in ("shop", "booking"):
                rt.claim_all(worker)
            rt.relay.tick()
            rt.worker.run()
            rt.relay.observe()
        except Exception as error:  # noqa: BLE001 - keep serving; the UI shows state.
            print("driver:", type(error).__name__, flush=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--closed-port", type=int, default=8001)
    parser.add_argument("--tokens", required=True)
    args = parser.parse_args()
    admin = os.environ["PASSISH_TEST_ADMIN_URL"]
    with ExitStack() as stack:
        database = stack.enter_context(provision_database(admin))
        name = "passish_target_" + secrets.token_hex(8)
        with psycopg.connect(admin, autocommit=True) as conn:
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))

        def drop_target() -> None:
            with psycopg.connect(admin, autocommit=True) as conn:
                conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))

        stack.callback(drop_target)
        target_url = make_conninfo(admin, dbname=name)
        with psycopg.connect(target_url) as conn:
            for statement in TARGET_SCHEMA:
                conn.execute(statement)
        world = World(database)
        rt = Recovery(world, RecoverableTarget(target_url, {world.shop, world.shop2}), Journal())
        scenarios = seed(rt)
        principals = {
            "owner": world.owner,
            "reader": world.reader,
            "outsider": Principal("outsider-" + secrets.token_hex(6)),
        }
        tokens = {who: secrets.token_urlsafe(32) for who in principals}
        identities = {tokens[who]: p for who, p in principals.items()}
        descriptor = os.open(args.tokens, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w") as file:
            json.dump(
                {
                    "tokens": tokens,
                    "organization": str(world.org),
                    "shop": str(world.shop),
                    "booking": str(world.booking),
                    "scenarios": scenarios,
                },
                file,
            )
        url = database.runtime_url
        views = PostgresMissionApiStore(url)
        admission = wire(views, world.settings, world.clock)
        recovery = RecoveryService(admission, views, rt.target, RecoverySettings())
        servers = [
            uvicorn.Server(
                uvicorn.Config(
                    create_app(Settings(url, identities), missions=missions),
                    host="127.0.0.1",
                    port=port,
                    log_level="warning",
                )
            )
            for port, missions in (
                (args.port, MissionApi(admission, views, recovery)),
                (args.closed_port, MissionApi(admission, views, None)),
            )
        ]
        stop = threading.Event()
        threads = [threading.Thread(target=drive, args=(rt, stop), daemon=True)]
        threads += [threading.Thread(target=s.run, daemon=True) for s in servers[1:]]
        for thread in threads:
            thread.start()

        def shutdown(*_: object) -> None:
            stop.set()
            for server in servers:
                server.should_exit = True

        signal.signal(signal.SIGTERM, shutdown)
        print("ready", flush=True)
        servers[0].run()
        shutdown()
        for thread in threads:
            thread.join(10)
    print("cleaned", flush=True)


if __name__ == "__main__":
    main()
