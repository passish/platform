"""Independent synthetic shop and booking target with its own PostgreSQL database.

Every submission is logged in its own committed transaction before any effect, so the
harness can count submissions separately from effects. Effects are not deduplicated by
operation key: a blind resubmission would create a second visible effect.
"""

import json
import logging
import os
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import psycopg
from psycopg import sql

DSN = os.environ.get("TARGET_DSN", "")
TABLES = {
    "shop": ("shop_orders", ("sku", "quantity")),
    "booking": ("booking_reservations", ("slot", "guests")),
}
LOG = logging.getLogger("target")


def _fence(conn: psycopg.Connection, product: str, key: str, token: int | None) -> tuple[bool, int]:
    """Lock the key's fence row. Return (fencing enabled, highest token before this call).

    Must run inside the caller's transaction so the check and the effect are atomic.
    """
    row = conn.execute("SELECT fencing FROM target_config WHERE product = %s", (product,))
    enabled = bool((row.fetchone() or [False])[0])
    if not enabled:
        return False, 0
    conn.execute(
        "INSERT INTO fences (product, operation_key, token) VALUES (%s, %s, 0)"
        " ON CONFLICT DO NOTHING",
        (product, key),
    )
    highest = conn.execute(
        "SELECT token FROM fences WHERE product = %s AND operation_key = %s FOR UPDATE",
        (product, key),
    ).fetchone()[0]
    if token is not None and token > highest:
        conn.execute(
            "UPDATE fences SET token = %s WHERE product = %s AND operation_key = %s",
            (token, product, key),
        )
    return True, highest


HOLD_LIMIT_SECONDS = 300


def _hold(conn: psycopg.Connection, product: str, key: str, sid: int, worker: str) -> None:
    """Wait inside a submission if the harness planned a hold for this key (used once).

    The wait happens after the submission is logged and before any fencing check or effect,
    so the effect, if any, is decided only when the harness releases the hold.
    """
    row = conn.execute(
        "UPDATE holds SET used = true, submission_id = %s, held_worker = %s,"
        " held_at = clock_timestamp() WHERE product = %s AND operation_key = %s AND NOT used"
        " RETURNING product",
        (sid, worker, product, key),
    ).fetchone()
    if row is None:
        return
    LOG.info("holding submission %s for %s %s", sid, product, key)
    deadline = time.monotonic() + HOLD_LIMIT_SECONDS
    while time.monotonic() < deadline:
        released = conn.execute(
            "SELECT released FROM holds WHERE product = %s AND operation_key = %s",
            (product, key),
        ).fetchone()[0]
        if released:
            break
        time.sleep(0.2)
    conn.execute(
        "UPDATE holds SET resumed_at = clock_timestamp() WHERE product = %s AND operation_key = %s",
        (product, key),
    )
    LOG.info("resuming held submission %s", sid)


def _take_fault(conn: psycopg.Connection, product: str, kind: str) -> bool:
    row = conn.execute(
        "UPDATE faults SET remaining = remaining - 1"
        " WHERE product = %s AND kind = %s AND remaining > 0 RETURNING remaining",
        (product, kind),
    ).fetchone()
    return row is not None


class Handler(BaseHTTPRequestHandler):
    def _reply(self, code: int, body: dict[str, object], outcome: str = "") -> None:
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        if outcome:
            self.send_header("X-Outcome", outcome)
        self.end_headers()
        self.wfile.write(data)

    def _product(self) -> str | None:
        parts = urllib.parse.urlparse(self.path).path.strip("/").split("/")
        if len(parts) == 2 and parts[1] == "effects" and parts[0] in TABLES:
            return parts[0]
        return None

    def do_POST(self) -> None:  # noqa: N802 - http.server API
        product = self._product()
        if product is None:
            return self._reply(404, {"error": "unknown product"})
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
        key, worker = str(body["operation_key"]), self.headers.get("X-Worker", "?")
        token = int(self.headers["X-Fence"]) if self.headers.get("X-Fence") else None
        table, columns = TABLES[product]
        with psycopg.connect(DSN, autocommit=True) as conn:
            sid = conn.execute(
                "INSERT INTO submissions (product, operation_key, worker) VALUES (%s, %s, %s)"
                " RETURNING id",
                (product, key, worker),
            ).fetchone()[0]
            _hold(conn, product, key, sid, worker)
            if _take_fault(conn, product, "reject_before_commit"):
                conn.execute("UPDATE submissions SET outcome = 'rejected' WHERE id = %s", (sid,))
                return self._reply(503, {"error": "rejected before commit"}, "rejected")
            with conn.transaction():
                fencing, highest = _fence(conn, product, key, token)
                if fencing and (token is None or token < highest):
                    conn.execute("UPDATE submissions SET outcome = 'fenced' WHERE id = %s", (sid,))
                    return self._reply(409, {"error": "stale fencing token"}, "fenced")
                effect_id = conn.execute(
                    sql.SQL(
                        "INSERT INTO {} (operation_key, {}, {}) VALUES (%s, %s, %s) RETURNING id"
                    ).format(*map(sql.Identifier, (table, *columns))),
                    (key, body[columns[0]], body[columns[1]]),
                ).fetchone()[0]
                conn.execute("UPDATE submissions SET outcome = 'committed' WHERE id = %s", (sid,))
        LOG.info("committed %s %s effect=%s worker=%s", product, key, effect_id, worker)
        return self._reply(201, {"effect_id": effect_id})

    def do_GET(self) -> None:  # noqa: N802 - http.server API
        product = self._product()
        if product is None:
            return self._reply(404, {"error": "unknown product"})
        query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        key, worker = query.get("operation_key", [""])[0], self.headers.get("X-Worker", "?")
        token = int(self.headers["X-Fence"]) if self.headers.get("X-Fence") else None
        table, _ = TABLES[product]
        with psycopg.connect(DSN, autocommit=True) as conn, conn.transaction():
            if _take_fault(conn, product, "lookup_unavailable"):
                conn.execute(
                    "INSERT INTO lookups (product, operation_key, worker, outcome)"
                    " VALUES (%s, %s, %s, 'unavailable')",
                    (product, key, worker),
                )
                return self._reply(503, {"error": "lookup unavailable"})
            # Register the caller's token before reading, so any older holder is refused.
            fencing, _ = _fence(conn, product, key, token)
            ids = [
                r[0]
                for r in conn.execute(
                    sql.SQL("SELECT id FROM {} WHERE operation_key = %s ORDER BY id").format(
                        sql.Identifier(table)
                    ),
                    (key,),
                ).fetchall()
            ]
            conn.execute(
                "INSERT INTO lookups (product, operation_key, worker, outcome)"
                " VALUES (%s, %s, %s, %s)",
                (product, key, worker, f"found:{len(ids)}"),
            )
        return self._reply(200, {"effect_ids": ids, "fenced": fencing and token is not None})

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        LOG.info("%s %s", self.address_string(), format % args)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()  # noqa: S104


if __name__ == "__main__":
    main()
