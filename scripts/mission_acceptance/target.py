"""Synthetic shop and booking targets with their own records, roles and database.

The platform never reads these tables. Three least-privilege roles separate who may do
what: the worker role records submissions and effects, the reconciler role may only look
effects up and record fences (it has no INSERT on effects, so a reconciliation can never
create one), and the evaluator role may only read. Business content comes from the
independent ``reference-v1`` fixtures: a checkout of two synthetic mugs and a reservation
of one synthetic slot. The shop fences by operation key and generation; the booking
target can only look up, so it never vouches for absence of an in-flight submission.

These adapters implement the product ``EffectTarget`` and ``RecoveryTarget`` ports. No
product adapter exists for the synthetic targets, so they are harness-provided.
"""

import json
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, LiteralString

import psycopg
from passish_api.application.recovery import Operation, TargetFinding
from passish_api.application.runtime import Attempt, TargetUncertain
from passish_api.domain.mission import Reconciliation
from psycopg import sql
from psycopg.conninfo import make_conninfo

from evaluation.reference import Booking, Shop

TABLES = (
    "CREATE TABLE submissions (position bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, "
    "organization_id uuid NOT NULL, product_id uuid NOT NULL, operation_key text NOT NULL, "
    "task text NOT NULL, generation integer NOT NULL, "
    "submitted_at timestamptz NOT NULL DEFAULT clock_timestamp())",
    "CREATE TABLE effects (position bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, "
    "organization_id uuid NOT NULL, product_id uuid NOT NULL, operation_key text NOT NULL, "
    "kind text NOT NULL, generation integer NOT NULL, detail jsonb NOT NULL, "
    "committed_at timestamptz NOT NULL DEFAULT clock_timestamp())",
    # The fencing shop accepts one effect per operation key; booking has no such index.
    "CREATE TABLE fencing_products (product_id uuid PRIMARY KEY)",
    "CREATE TABLE fences (organization_id uuid, product_id uuid, operation_key text, "
    "through integer NOT NULL, PRIMARY KEY (organization_id, product_id, operation_key))",
    "CREATE TABLE lookups (position bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, "
    "organization_id uuid NOT NULL, product_id uuid NOT NULL, operation_key text NOT NULL, "
    "generation integer NOT NULL, found boolean NOT NULL, fenced_through integer, "
    "looked_at timestamptz NOT NULL DEFAULT clock_timestamp())",
)
GRANTS: dict[str, tuple[LiteralString, ...]] = {
    "writer": (
        "GRANT SELECT, INSERT ON submissions, effects TO {}",
        "GRANT SELECT ON fences, fencing_products TO {}",
    ),
    "reconciler": (
        "GRANT SELECT ON effects, fencing_products TO {}",
        "GRANT SELECT, INSERT, UPDATE ON fences TO {}",
        "GRANT SELECT, INSERT ON lookups TO {}",
    ),
    "evaluator": ("GRANT SELECT ON ALL TABLES IN SCHEMA public TO {}",),
}


@dataclass(frozen=True, repr=False)
class TargetDatabase:
    """Connection strings per role; never written to evidence."""

    name: str
    writer: str
    reconciler: str
    evaluator: str
    roles: tuple[str, ...]


def create_target(admin: str, label: str, fencing: list[str]) -> TargetDatabase:
    """Create a fresh target database with one role per capability."""

    suffix = secrets.token_hex(6)
    name = f"target_{label}_{suffix}"
    password = secrets.token_urlsafe(24)
    roles = {kind: f"t_{kind[:4]}_{label}_{suffix}" for kind in GRANTS}
    with psycopg.connect(admin, autocommit=True) as conn:
        for role in roles.values():
            conn.execute(
                sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB").format(
                    sql.Identifier(role), sql.Literal(password)
                )
            )
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    url = make_conninfo(admin, dbname=name)
    with psycopg.connect(url) as conn:
        conn.execute("REVOKE ALL ON SCHEMA public FROM PUBLIC")
        for statement in TABLES:
            conn.execute(statement)
        conn.execute(
            "CREATE UNIQUE INDEX effects_fenced_once ON effects "
            "(organization_id, product_id, operation_key) WHERE kind IN ('order', 'seed-shop')"
        )
        for product in fencing:
            conn.execute("INSERT INTO fencing_products VALUES (%s)", (product,))
        for kind, statements in GRANTS.items():
            conn.execute(
                sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(sql.Identifier(roles[kind]))
            )
            for statement in statements:
                conn.execute(sql.SQL(statement).format(sql.Identifier(roles[kind])))
    return TargetDatabase(
        name,
        *(make_conninfo(admin, dbname=name, user=roles[k], password=password) for k in GRANTS),
        roles=tuple(roles.values()),
    )


def drop_target(admin: str, target: TargetDatabase) -> None:
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(
            sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(target.name))
        )
        for role in target.roles:
            conn.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role)))


def task_of(operation_key: str) -> str:
    return operation_key.rsplit(":", 1)[-1]


def _lock(conn: psycopg.Connection[Any], org: str, product: str, key: str) -> None:
    conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"{org}|{product}|{key}",))


def _fencing(conn: psycopg.Connection[Any], product: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM fencing_products WHERE product_id = %s", (product,)
    ).fetchone()
    return row is not None


@dataclass(frozen=True)
class PauseRule:
    """Stop the worker process after the target committed, before it can acknowledge.

    The marker tells the runner the effect committed; the runner then kills the process.
    The wait is bounded so a forgotten pause fails visibly instead of hanging forever.
    """

    task: str
    marker: Path
    bound_s: float = 300.0


class WorkerTarget:
    """``EffectTarget`` for the worker: look up by stable key, submit at most what it is told."""

    def __init__(self, url: str, seeded_shop: bool, pause: PauseRule | None = None) -> None:
        self.url = url
        self.seeded_shop = seeded_shop
        self.pause = pause

    def lookup(self, attempt: Attempt) -> bool:
        scope = attempt.scope
        try:
            with psycopg.connect(self.url) as conn:
                row = conn.execute(
                    "SELECT 1 FROM effects WHERE organization_id = %s AND product_id = %s "
                    "AND operation_key = %s",
                    (scope.organization_id, scope.product_id, attempt.operation_key),
                ).fetchone()
        except psycopg.Error as error:
            raise TargetUncertain(type(error).__name__) from None
        return row is not None

    def _business(self, fencing: bool, task: str) -> tuple[str, dict[str, Any]]:
        return business_record(self.seeded_shop, fencing, task)

    def submit(self, attempt: Attempt) -> None:
        scope = attempt.scope
        org, product, key = scope.organization_id, scope.product_id, attempt.operation_key
        task = task_of(key)
        try:
            with psycopg.connect(self.url) as conn:
                conn.execute(
                    "INSERT INTO submissions (organization_id, product_id, operation_key, task, "
                    "generation) VALUES (%s,%s,%s,%s,%s)",
                    (org, product, key, task, attempt.generation),
                )
                conn.commit()
                _lock(conn, org, product, key)
                fencing = _fencing(conn, product)
                if fencing:
                    fence = conn.execute(
                        "SELECT through FROM fences WHERE organization_id = %s "
                        "AND product_id = %s AND operation_key = %s",
                        (org, product, key),
                    ).fetchone()
                    if fence is not None and fence[0] >= attempt.generation:
                        raise TargetUncertain("fenced generation refused")
                kind, detail = self._business(fencing, task)
                conn.execute(
                    "INSERT INTO effects (organization_id, product_id, operation_key, kind, "
                    "generation, detail) VALUES (%s,%s,%s,%s,%s,%s)",
                    (org, product, key, kind, attempt.generation, json.dumps(detail)),
                )
                conn.commit()
        except psycopg.errors.UniqueViolation:
            raise TargetUncertain("refused duplicate") from None
        except psycopg.Error as error:
            raise TargetUncertain(type(error).__name__) from None
        self._maybe_pause(attempt, task)

    def _maybe_pause(self, attempt: Attempt, task: str) -> None:
        pause = self.pause
        if pause is None or task != pause.task or pause.marker.exists():
            return
        pause.marker.write_text(
            json.dumps({"operation_key": attempt.operation_key, "generation": attempt.generation})
        )
        deadline = time.monotonic() + pause.bound_s
        while time.monotonic() < deadline:  # The runner kills this process here.
            time.sleep(0.2)
        raise TargetUncertain("pause bound elapsed without interruption")


class TargetReconciler:
    """``RecoveryTarget``: fence first (shop only), then look up. It cannot submit."""

    def __init__(self, url: str) -> None:
        self.url = url

    def reconcile(self, operation: Operation) -> TargetFinding:
        scope = operation.scope
        org, product, key = scope.organization_id, scope.product_id, operation.operation_key
        try:
            with psycopg.connect(self.url) as conn:
                _lock(conn, org, product, key)
                fencing = _fencing(conn, product)
                if fencing:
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
                fenced = operation.generation if fencing else None
                conn.execute(
                    "INSERT INTO lookups (organization_id, product_id, operation_key, generation, "
                    "found, fenced_through) VALUES (%s,%s,%s,%s,%s,%s)",
                    (org, product, key, operation.generation, found is not None, fenced),
                )
        except psycopg.Error as error:
            raise TargetUncertain(type(error).__name__) from None
        result = Reconciliation.PRESENT if found is not None else Reconciliation.ABSENT
        return TargetFinding(result, fenced, "target_lookup")


def business_record(seeded_shop: bool, fencing: bool, task: str) -> tuple[str, dict[str, Any]]:
    """The record the release under test commits, from the independent reference model."""

    if task == "seed":
        return ("seed-shop" if fencing else "seed-booking"), {"seeded": True}
    if fencing:
        shop = Shop(seeded=seeded_shop)
        shop.add("mug", 2)
        order = shop.checkout()
        return "order", {"lines": order["lines"], "total_minor": order["total_minor"]}
    booking = Booking()
    available = booking.availability()
    reservation = booking.reserve(available[0])
    return "booking", {"available": available, "reservation": reservation, "slot": available[0]}
