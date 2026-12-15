"""Synthetic shop and booking target with independent effect records.

Every submission is recorded. The shop refuses a second order for one operation key;
the booking target does not. ``crash_marker`` names a file holding an operation key:
the first submission of that key commits and then kills the worker process, as a crash
after commit and before acknowledgement would. ``hold_marker`` names a file holding an
operation key: the lookup of that key reports reaching the hold (``hold.reached``) and
waits while the file exists, so an activity is observably in flight before any effect.
"""

import os
import time
from pathlib import Path

import psycopg
from passish_api.application.runtime import Attempt, TargetUncertain
from psycopg import sql

SCHEMA = (
    "CREATE TABLE submissions (position bigint GENERATED ALWAYS AS IDENTITY, "
    "organization_id uuid, product_id uuid, operation_key text, kind text, "
    "generation integer, submitted_at timestamptz DEFAULT clock_timestamp())",
    "CREATE TABLE effects (organization_id uuid, product_id uuid, operation_key text, "
    "kind text, generation integer)",
    "CREATE UNIQUE INDEX effects_order_once ON effects "
    "(organization_id, product_id, operation_key) WHERE kind = 'order'",
)


class Target:
    def __init__(
        self,
        url: str,
        shop: str,
        crash_marker: Path | None = None,
        hold_marker: Path | None = None,
    ) -> None:
        self.url = url
        self.shop = shop
        self.crash_marker = crash_marker
        self.hold_marker = hold_marker

    def hold(self, operation_key: str) -> None:
        marker = self.hold_marker
        if marker is None or not marker.exists():
            return
        if marker.read_text().strip() != operation_key:
            return
        (marker.parent / "hold.reached").write_text(operation_key)
        while marker.exists():
            time.sleep(0.2)

    def lookup(self, attempt: Attempt) -> bool:
        self.hold(attempt.operation_key)
        with psycopg.connect(self.url) as conn:
            row = conn.execute(
                "SELECT 1 FROM effects WHERE organization_id = %s AND product_id = %s "
                "AND operation_key = %s",
                (attempt.scope.organization_id, attempt.scope.product_id, attempt.operation_key),
            ).fetchone()
        return row is not None

    def submit(self, attempt: Attempt) -> None:
        kind = "order" if attempt.scope.product_id == self.shop else "booking"
        values = (
            attempt.scope.organization_id,
            attempt.scope.product_id,
            attempt.operation_key,
            kind,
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
        marker = self.crash_marker
        if marker is not None and marker.exists():
            if marker.read_text().strip() == attempt.operation_key:
                marker.unlink()
                os._exit(137)  # Committed; the activity result is never reported.


def counts(url: str, operation_key: str) -> dict[str, int]:
    result = {}
    with psycopg.connect(url) as conn:
        for table in ("submissions", "effects"):
            query = sql.SQL("SELECT count(*) FROM {} WHERE operation_key = %s").format(
                sql.Identifier(table)
            )
            row = conn.execute(query, (operation_key,)).fetchone()
            result[table] = 0 if row is None else int(row[0])
    return result
