"""Independent synthetic shop and booking target with its own PostgreSQL database.

Every submission is logged in its own committed transaction before any effect, so the
harness can count submissions separately from effects. Effects are not deduplicated by
operation key: a blind resubmission would create a second visible effect.
"""

import json
import logging
import os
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
        table, columns = TABLES[product]
        with psycopg.connect(DSN, autocommit=True) as conn:
            sid = conn.execute(
                "INSERT INTO submissions (product, operation_key, worker) VALUES (%s, %s, %s)"
                " RETURNING id",
                (product, key, worker),
            ).fetchone()[0]
            if _take_fault(conn, product, "reject_before_commit"):
                conn.execute("UPDATE submissions SET outcome = 'rejected' WHERE id = %s", (sid,))
                return self._reply(503, {"error": "rejected before commit"}, "rejected")
            with conn.transaction():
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
        table, _ = TABLES[product]
        with psycopg.connect(DSN, autocommit=True) as conn:
            if _take_fault(conn, product, "lookup_unavailable"):
                conn.execute(
                    "INSERT INTO lookups (product, operation_key, worker, outcome)"
                    " VALUES (%s, %s, %s, 'unavailable')",
                    (product, key, worker),
                )
                return self._reply(503, {"error": "lookup unavailable"})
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
        return self._reply(200, {"effect_ids": ids})

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        LOG.info("%s %s", self.address_string(), format % args)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()  # noqa: S104


if __name__ == "__main__":
    main()
