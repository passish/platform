"""Independent #50 acceptance of the merged local mission runtime (#70) with #71 access.

Runs the shipped composition, ``python -m passish_api.local_runtime`` (``seed``, ``api``,
``worker``, ``emit``, ``fault``), on a private loopback PostgreSQL server with separate
migration, runtime, target, platform-reader and target-evaluator roles. Nothing in the
product is replaced. The harness only starts processes, arms the documented faults,
seeds memberships the product has no transport for, and judges outcomes from raw target
records with its own read-only role. Workflow, engine and assignment status are never
the verdict.

    uv run --frozen python -m scripts.accept_local_runtime \\
        --postgres-bin "$PASSISH_POSTGRES_BIN" --evidence /outside/repo/local.json [--hold --web]

With ``--hold`` the stack stays up for browser checks until a ``finish`` file appears in
the private run directory; ``hold.json`` there (mode 0600) carries the synthetic tokens.
"""

import argparse
import json
import os
import secrets
import signal
import subprocess
import sys
import time
import traceback
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, LiteralString
from uuid import uuid4

import psycopg
from psycopg import sql

from scripts.accept_missions import (
    ROOT,
    Checks,
    Client,
    Stack,
    _ordered,
    free_port,
    port_open,
    run,
    strip,
    wait_for,
)
from scripts.mission_acceptance import evaluator, verdict

NAMES = ("owner", "second_owner", "org_reader", "booking_reader", "outsider")
CLAIM_LEASE_S = 20  # The local runtime's documented claim lease.
TASKS = {"shop": "order", "booking": "booking"}


class LocalAcceptance:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.checks = Checks()
        self.stack = Stack(args.postgres_bin)
        self.report: dict[str, Any] = {"phases": {}}
        self.missions: dict[str, dict[str, str]] = {}

    # -- setup ------------------------------------------------------------------------------

    def setup(self) -> None:
        stack = self.stack
        self.admin = stack.postgres()
        suffix = secrets.token_hex(4)
        password = secrets.token_urlsafe(24)
        roles = {k: f"acc_{k}_{suffix}" for k in ("mig", "rt", "tgt", "preader", "teval")}
        port = stack.ports["postgres"]
        with psycopg.connect(self.admin, autocommit=True) as conn:
            for role in roles.values():
                conn.execute(
                    sql.SQL(
                        "CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE"
                    ).format(sql.Identifier(role), sql.Literal(password))
                )
            for database, owner in (("platform", "mig"), ("target", "tgt")):
                conn.execute(
                    sql.SQL("CREATE DATABASE {} OWNER {}").format(
                        sql.Identifier(database), sql.Identifier(roles[owner])
                    )
                )

        def url(role: str, database: str) -> str:
            return f"postgresql://{roles[role]}:{password}@127.0.0.1:{port}/{database}"

        self.migration_url = url("mig", "platform")
        self.runtime_url = url("rt", "platform")
        self.target_url = url("tgt", "target")
        self.reader_url = url("preader", "platform")
        self.evaluator_url = url("teval", "target")
        self.roles = roles
        run(
            [sys.executable, "-m", "passish_api.migrate", "--runtime-role", roles["rt"]],
            env={**os.environ, "PASSISH_DATABASE_URL": self.migration_url},
        )
        self._grant_select(stack.admin_url("platform"), roles["preader"])
        self.principals = {n: f"synthetic-{n.replace('_', '-')}-{suffix}" for n in NAMES}
        self.tokens = {n: secrets.token_urlsafe(32) for n in NAMES}
        identities = {
            self.tokens[n]: {
                "principal_id": self.principals[n],
                "can_create_organizations": n in ("owner", "outsider"),
            }
            for n in NAMES
        }
        self.env = {
            **os.environ,
            "PASSISH_ENVIRONMENT": "local",
            "PASSISH_DATABASE_URL": self.runtime_url,
            "PASSISH_LOCAL_TARGET_URL": self.target_url,
            "PASSISH_LOCAL_IDENTITIES": json.dumps(identities),
        }
        self.state_file = stack.directory / "state.json"
        out = self.local("seed", "--owner", self.principals["owner"])
        self.state = json.loads(self.state_file.read_text())
        self.org = self.state["organization_id"]
        self.products = {k: v["product_id"] for k, v in self.state["products"].items()}
        self._grant_select(stack.admin_url("target"), roles["teval"])
        # Operator step without a transport: org-wide memberships, as in the baseline.
        with psycopg.connect(stack.admin_url("platform")) as conn:
            for name, role in (("second_owner", "owner"), ("org_reader", "reader")):
                conn.execute(
                    "INSERT INTO memberships VALUES (%s,%s,%s)",
                    (self.org, self.principals[name], role),
                )
        stack.ports["api"] = free_port()
        stack.start("api", self.command("api", "--port", str(stack.ports["api"])), self.env)
        self.api = Client(f"http://127.0.0.1:{stack.ports['api']}", self.tokens)
        wait_for(lambda: port_open(stack.ports["api"]), 30, "local api listening")
        self.worker = self.start_worker("worker-1")
        self.report["versions"] = {
            "python": sys.version.split()[0],
            "postgres": run([str(stack.bin / "postgres"), "--version"]).strip(),
            "uv": run(["uv", "--version"]).split()[1],
            "bun": run(["bun", "--version"]).strip(),
        }
        self.checks.add(
            "seed",
            "Shipped seed registered one organization with shop and booking through the"
            " application services",
            json.loads(out)["seeded"] == self.org and set(self.products) == {"shop", "booking"},
            {"products": sorted(self.products)},
        )

    @staticmethod
    def _grant_select(admin_url: str, role: str) -> None:
        with psycopg.connect(admin_url, autocommit=True) as conn:
            for statement in (
                "GRANT USAGE ON SCHEMA public TO {}",
                "GRANT SELECT ON ALL TABLES IN SCHEMA public TO {}",
            ):
                conn.execute(sql.SQL(statement).format(sql.Identifier(role)))

    def command(self, *args: str) -> list[str]:
        base = [sys.executable, "-m", "passish_api.local_runtime", args[0]]
        return [*base, "--state", str(self.state_file), *args[1:]]

    def local(self, *args: str) -> str:
        return run(self.command(*args), env=self.env)

    def start_worker(self, name: str) -> subprocess.Popen[bytes]:
        journal = str(self.stack.directory / "journal.json")
        return self.stack.start(name, self.command("worker", "--journal", journal), self.env)

    def access(self, *args: str) -> dict[str, Any]:
        env = {**os.environ, "PASSISH_DATABASE_URL": self.migration_url}
        command = [sys.executable, "-m", "passish_api.access", *args]
        return json.loads(run([*command, "--organization", self.org], env=env))

    # -- helpers ----------------------------------------------------------------------------

    def path(self, kind: str, suffix: str = "") -> str:
        return f"/organizations/{self.org}/products/{self.products[kind]}{suffix}"

    def mission(self, label: str, actor: str = "owner") -> dict[str, Any]:
        m = self.missions[label]
        status, body = self.api.rest(
            "GET", self.path(m["kind"], f"/missions/{m['mission_id']}"), actor=actor
        )
        assert status == 200, (label, status)
        return body

    def wait_state(self, label: str, states: set[str], bound_s: float = 90) -> dict[str, Any]:
        return wait_for(
            lambda: (
                (body := self.mission(label))
                and body["mission"]["state"]["state"] in states
                and body
            ),
            bound_s,
            f"{label} to reach {sorted(states)}",
            step=0.5,
        )

    def approve(self, label: str, revision: int) -> tuple[int, Any]:
        m = self.missions[label]
        body = {
            "request_key": "approve-" + uuid4().hex[:8],
            "expected_revision": revision,
            "plan_revision": 1,
            "permitted_actions": ["submit_order"],
            "expires_at": evaluator_time(1800),
        }
        return self.api.rest(
            "POST", self.path("shop", f"/missions/{m['mission_id']}/approve"), body
        )

    def target(self) -> dict[str, list[dict[str, Any]]]:
        """Raw target records, read with the evaluator's own SELECT-only role."""

        queries: dict[str, LiteralString] = {
            "submissions": "SELECT product_id, operation_key, task_id, generation"
            " FROM submissions ORDER BY position",
            "effects": "SELECT product_id, operation_key, task_id, generation, fenced"
            " FROM effects ORDER BY position",
            "fences": "SELECT product_id, operation_key, through FROM fences",
            "faults": "SELECT product_id, task_id, mode, consumed_at IS NOT NULL AS consumed,"
            " operation_key FROM faults ORDER BY fault_id",
            "release_events": "SELECT product_id, target_revision FROM release_events"
            " ORDER BY position",
            "environments": "SELECT product_id, lease_id FROM environments",
        }
        out: dict[str, list[dict[str, Any]]] = {}
        with psycopg.connect(self.evaluator_url) as conn:
            for name, query in queries.items():
                cursor = conn.execute(query)
                cols = [c.name for c in cursor.description or ()]
                out[name] = [
                    {k: (str(v) if k == "product_id" else v) for k, v in zip(cols, r, strict=True)}
                    for r in cursor.fetchall()
                ]
        return out

    def keyed(self, records: list[dict[str, Any]], label: str) -> list[dict[str, Any]]:
        mission = self.missions[label]["mission_id"]
        return [r for r in records if r["operation_key"].startswith(mission + ":")]

    # -- explicit shop with exit after commit ----------------------------------------------

    def explicit_shop(self) -> None:
        c, checks = self.api, self.checks
        example = self.state["examples"]["shop_regression"]
        status, preview = c.rest(
            "POST", self.path("shop", "/mission-previews"), {"request_key": "p-1", **example}
        )
        _, listed = c.rest("GET", self.path("shop", "/missions"))
        checks.add(
            "preview",
            "Preview admits, reserves and dispatches nothing",
            status == 200 and listed["items"] == [],
            {"outcome": preview.get("outcome"), "blocked": preview.get("blocked")},
        )
        body = {"request_key": "shop-1", **example}
        status, created = c.rest("POST", self.path("shop", "/missions"), body)
        again, replay = c.rest("POST", self.path("shop", "/missions"), body)
        self.missions["shop"] = {"kind": "shop", "mission_id": created["mission"]["mission_id"]}
        waiting = self.wait_state("shop", {"awaiting_approval"})
        ledger = self.target()
        checks.add(
            "explicit_gate",
            "Explicit shop request waits for approval with no hold and no target submission;"
            " the replayed request returns the same mission",
            status == 201
            and again in (200, 201)
            and replay["mission"]["mission_id"] == created["mission"]["mission_id"]
            and not waiting["holds"]
            and not self.keyed(ledger["submissions"], "shop"),
            {"replay_status": again, "holds": len(waiting["holds"])},
        )
        self.local("fault", "--product", "shop", "--task", "order", "--mode", "exit-after-commit")
        approved, _ = self.approve("shop", waiting["mission"]["state"]["revision"])
        code = self.worker.wait(120)
        ledger = self.target()
        orders = [e for e in self.keyed(ledger["effects"], "shop") if e["task_id"] == "order"]
        state = self.mission("shop")["mission"]["state"]["state"]
        checks.add(
            "exit_after_commit",
            "Approved order committed at the target and the worker exited 75 before any"
            " acknowledgement; the mission is not complete",
            approved == 200 and code == 75 and len(orders) == 1 and state == "running",
            {"exit": code, "order_effects": len(orders), "mission": state},
        )
        self.report["phases"]["interrupt"] = {"exit": code}

    def busy_booking_and_recover(self) -> None:
        c, checks = self.api, self.checks
        # Policy booking emitted while the shop is busy and its worker is down.
        self.local("emit", "--product", "booking")
        time.sleep(CLAIM_LEASE_S + 5)
        self.worker = self.start_worker("worker-2")
        self.wait_state("shop", {"completed"}, 120)

        def booking() -> str | None:
            _, page = c.rest("GET", self.path("booking", "/missions"))
            return str(page["items"][0]["mission_id"]) if page["items"] else None

        self.missions["booking"] = {
            "kind": "booking",
            "mission_id": wait_for(booking, 60, "booking mission"),
        }
        done = self.wait_state("booking", {"completed"}, 120)
        shop = self.mission("shop")
        rounds = shop["recovery"]["rounds"]
        checks.add(
            "recover_after_exit",
            "After the claim lease the restarted worker fenced the uncertain order, found it in"
            " target records and completed the shop mission; the policy booking completed",
            bool(rounds)
            and rounds[0].get("result") == "present"
            and rounds[0].get("decision") == "completed"
            and done["mission"]["state"]["state"] == "completed",
            {k: rounds[0].get(k) for k in ("result", "proof", "decision")} if rounds else {},
        )

    def lose_response(self) -> None:
        c, checks = self.api, self.checks
        example = self.state["examples"]["shop_regression"]
        body = {"request_key": "shop-2", **example, "fresh": True}
        _, created = c.rest("POST", self.path("shop", "/missions"), body)
        self.missions["shop_lost"] = {
            "kind": "shop",
            "mission_id": created["mission"]["mission_id"],
        }
        waiting = self.wait_state("shop_lost", {"awaiting_approval"}, 120)
        self.local("fault", "--product", "shop", "--task", "order", "--mode", "lose-response")
        self.approve("shop_lost", waiting["mission"]["state"]["revision"])
        done = self.wait_state("shop_lost", {"completed"}, 120)
        rounds = done["recovery"]["rounds"]
        checks.add(
            "lose_response",
            "A lost response left the order uncertain; it was reconciled from target records"
            " without a restart and completed once",
            bool(rounds) and rounds[0].get("result") == "present" and self.worker.poll() is None,
            {k: rounds[0].get(k) for k in ("result", "proof", "decision")} if rounds else {},
        )

    # -- independent evaluation -------------------------------------------------------------

    def evaluate(self) -> None:
        checks = self.checks
        wait_for(self._cleanup_settled, 90, "cleanup recorded", step=1)
        ledger = self.target()
        verdicts: dict[str, Any] = {}
        for label, m in self.missions.items():
            effects = self.keyed(ledger["effects"], label)
            submissions = self.keyed(ledger["submissions"], label)
            tasks = {"seed", TASKS[m["kind"]]}
            per_key = {t: sum(1 for e in effects if e["task_id"] == t) for t in sorted(tasks)}
            verdicts[label] = {
                "effects_per_task": per_key,
                "submissions_per_task": {
                    t: sum(1 for s in submissions if s["task_id"] == t) for t in sorted(tasks)
                },
                "full_key_format": all(
                    e["operation_key"] == f"{m['mission_id']}:1:{e['task_id']}" for e in effects
                ),
                "effect_once": all(v == 1 for v in per_key.values()),
            }
        expectations = [
            evaluator.Expectation(
                label, m["kind"], self.org, self.products[m["kind"]], m["mission_id"]
            )
            for label, m in self.missions.items()
        ]
        claims = evaluator.platform_claims(self.reader_url, expectations)
        faults = ledger["faults"]
        self.report["evaluation"] = {
            "target": verdicts,
            "platform_claims": claims,
            "faults": [{k: f[k] for k in ("task_id", "mode", "consumed")} for f in faults],
            "release_events": len(ledger["release_events"]),
            "environments_left": len(ledger["environments"]),
            "target_counts": {k: len(v) for k, v in ledger.items()},
        }
        checks.add(
            "effects_once",
            "Every task of every mission has exactly one committed effect under its full"
            " mission:plan_revision:task key in target records",
            all(v["effect_once"] and v["full_key_format"] for v in verdicts.values()),
            {k: v["effects_per_task"] for k, v in verdicts.items()},
        )
        checks.add(
            "no_blind_resubmission",
            "No business action was submitted twice (exit-after-commit and lost response included)",
            all(
                v["submissions_per_task"][TASKS[self.missions[k]["kind"]]] == 1
                for k, v in verdicts.items()
            ),
            {k: v["submissions_per_task"] for k, v in verdicts.items()},
        )
        checks.add(
            "faults_consumed_once",
            "Both armed faults were consumed once, each by a shop order key",
            len(faults) == 2
            and all(f["consumed"] and f["operation_key"].endswith(":order") for f in faults),
            self.report["evaluation"]["faults"],
        )
        checks.add(
            "one_completion_cleanup",
            "One completion per mission, cleanup released, no active hold, no synthetic"
            " environment resource left",
            all(
                c["completions"] == 1
                and c["cleanup"] == "released"
                and c["active_reservations"] == 0
                for c in claims.values()
            )
            and not ledger["environments"],
            {
                k: [c["completions"], c["cleanup"], c["active_reservations"]]
                for k, c in claims.items()
            },
        )
        events = claims["shop"]["events"]
        wanted = ["mission.approve", "mission.interrupt", "mission.reconcile", "mission.complete"]
        checks.add(
            "timeline",
            "The shop timeline records approval, interruption, reconciliation, completion"
            " and cleanup in order",
            _ordered(events, wanted) and "mission.record_cleanup" in events,
            events,
        )

    def _cleanup_settled(self) -> bool:
        expectations = [
            evaluator.Expectation(
                label, m["kind"], self.org, self.products[m["kind"]], m["mission_id"]
            )
            for label, m in self.missions.items()
        ]
        claims = evaluator.platform_claims(self.reader_url, expectations)
        return all(c["cleanup"] == "released" for c in claims.values())

    # -- transports and access --------------------------------------------------------------

    def parity(self) -> None:
        c = self.api
        m = self.missions["shop"]
        ids = {"organization_id": self.org, "product_id": self.products["shop"]}
        _, rest_get = c.rest("GET", self.path("shop", f"/missions/{m['mission_id']}"))
        failed, mcp_get = c.mcp("get_mission", {**ids, "mission_id": m["mission_id"]})
        _, rest_list = c.rest("GET", self.path("shop", "/missions"))
        failed_list, mcp_list = c.mcp("list_missions", ids)
        self.checks.add(
            "rest_mcp_parity",
            "REST and MCP return the same mission and list for the same state",
            not failed
            and not failed_list
            and strip(rest_get) == strip(mcp_get)
            and strip(rest_list) == strip(mcp_list),
        )

    def session_products(self, actor: str) -> Any:
        status, body = self.api.rest("GET", "/session", actor=actor)
        if status != 200:
            return status
        grants = [o for o in body.get("organizations", []) if o["organization_id"] == self.org]
        return grants[0].get("product_ids", "absent") if grants else "no-organization"

    def reads(self, actor: str) -> dict[str, Any]:
        c = self.api
        booking = self.missions["booking"]["mission_id"]
        shop = self.missions["shop"]["mission_id"]
        out: dict[str, Any] = {
            "booking_get": c.rest("GET", self.path("booking", f"/missions/{booking}"), actor=actor)[
                0
            ],
            "shop_get": c.rest("GET", self.path("shop", f"/missions/{shop}"), actor=actor)[0],
            "shop_list": c.rest("GET", self.path("shop", "/missions"), actor=actor)[0],
            "booking_cancel": c.rest(
                "POST",
                self.path("booking", f"/missions/{booking}/cancel"),
                {"request_key": "c-" + uuid4().hex[:6], "expected_revision": 1},
                actor=actor,
            )[0],
        }
        failed, body = c.mcp(
            "get_mission",
            {"organization_id": self.org, "product_id": self.products["shop"], "mission_id": shop},
            actor=actor,
        )
        out["mcp_shop_error"] = (body or {}).get("error", {}).get("code") if failed else None
        status, product_status = c.rest("GET", self.path("booking", "/operations"), actor=actor)
        if status == 200:
            out["org_budget_withheld"] = product_status["budget"]["organization"] is None and (
                "organization_budget_restricted" in product_status.get("unavailable", [])
            )
        return out

    def access_checks(self) -> None:
        checks = self.checks
        reader = self.principals["booking_reader"]
        booking = self.products["booking"]
        restricted = self.access("restrict", "--principal", reader)
        zero = {"session": self.session_products("booking_reader"), **self.reads("booking_reader")}
        granted_tool = self.access("grant", "--principal", reader, "--product", booking)
        granted = {
            "session": self.session_products("booking_reader"),
            **self.reads("booking_reader"),
        }
        revoked_tool = self.access("revoke", "--principal", reader, "--product", booking)
        revoked = {
            "session": self.session_products("booking_reader"),
            **self.reads("booking_reader"),
        }
        self.access("grant", "--principal", reader, "--product", booking)  # For the browser.
        self.report["access"] = {"zero": zero, "granted": granted, "revoked": revoked}
        checks.add(
            "booking_reader_zero",
            "Restricted with no grant: session lists no products and every read is not found",
            restricted["role"] == "product_reader"
            and zero["session"] == []
            and zero["booking_get"] == 404
            and zero["shop_get"] == 404,
            zero,
        )
        checks.add(
            "booking_reader_granted",
            "Booking grant: booking reads succeed, booking changes are forbidden, shop is not"
            " found on REST and MCP, and the organization budget is withheld",
            granted_tool["product_ids"] == [booking]
            and granted["session"] == [booking]
            and granted["booking_get"] == 200
            and granted["booking_cancel"] == 403
            and granted["shop_get"] == 404
            and granted["shop_list"] == 404
            and granted["mcp_shop_error"] == "not_found"
            and granted.get("org_budget_withheld") is True,
            granted,
        )
        checks.add(
            "booking_reader_revoked",
            "After revocation the next request sees no products and booking is not found",
            revoked_tool["product_ids"] == []
            and revoked["session"] == []
            and revoked["booking_get"] == 404,
            revoked,
        )
        org_reader = self.reads("org_reader")
        outsider = self.reads("outsider")
        checks.add(
            "org_wide_roles_unchanged",
            "The organization reader still reads both products and cannot change; an outsider"
            " sees not found",
            org_reader["booking_get"] == 200
            and org_reader["shop_get"] == 200
            and org_reader["booking_cancel"] == 403
            and outsider["shop_get"] == 404
            and outsider["booking_get"] == 404,
            {"org_reader": org_reader, "outsider": outsider},
        )

    # -- hold and teardown ------------------------------------------------------------------

    def hold(self) -> None:
        if self.args.web:
            self.stack.ports["web"] = free_port()
            self.stack.start(
                "web",
                [
                    "bun",
                    "--bun",
                    "vite",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(self.stack.ports["web"]),
                    "--strictPort",
                ],
                {**os.environ, "PASSISH_API_PROXY": self.api.base},
                cwd=ROOT / "apps/web",
            )
            wait_for(lambda: port_open(self.stack.ports["web"]), 60, "web ready")
        info = {
            "web": f"http://127.0.0.1:{self.stack.ports.get('web')}",
            "api": self.api.base,
            "organization": self.org,
            "products": self.products,
            "missions": self.missions,
            "principals": self.principals,
            "migration_url_file": "migration.url",
            "tokens": self.tokens,
        }
        directory = self.stack.directory
        for name, content in (
            ("hold.json", json.dumps(info)),
            ("migration.url", self.migration_url),
        ):
            descriptor = os.open(directory / name, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(descriptor, "w") as handle:
                handle.write(content)
        print("HOLD", directory, flush=True)
        wait_for((directory / "finish").exists, self.args.hold_s, "finish file", step=1)

    def teardown(self) -> dict[str, Any]:
        for name, process in self.stack.processes.items():
            if name.startswith("worker") and process.poll() is None:
                process.send_signal(signal.SIGTERM)
        report = self.stack.stop_all()
        report["private_directory_removed"] = self.stack.remove()
        return report


def evaluator_time(seconds: int) -> str:
    stamp = datetime.now(UTC).replace(microsecond=0).timestamp() + seconds
    return datetime.fromtimestamp(stamp, UTC).isoformat().replace("+00:00", "Z")


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--postgres-bin", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--hold", action="store_true")
    parser.add_argument("--hold-s", type=float, default=3600)
    parser.add_argument("--web", action="store_true")
    args = parser.parse_args()
    acceptance = LocalAcceptance(args)
    report = acceptance.report
    report["source"] = {
        "head": run(["git", "rev-parse", "HEAD"]).strip(),
        "product_tree": run(["git", "rev-parse", "HEAD:apps"]).strip(),
        "uncommitted_product_changes": run(["git", "status", "--porcelain", "--", "apps"]).strip()
        != "",
    }
    report["date"] = datetime.now(UTC).date().isoformat()
    error = None
    try:
        acceptance.setup()
        acceptance.explicit_shop()
        acceptance.busy_booking_and_recover()
        acceptance.lose_response()
        acceptance.evaluate()
        acceptance.parity()
        acceptance.access_checks()
        if args.hold:
            acceptance.hold()
    except Exception as failure:  # noqa: BLE001 - recorded; teardown still runs.
        error = f"{type(failure).__name__}: {failure}"[:300]
        print("ERROR", error, flush=True)
        traceback.print_exc()
    finally:
        report["teardown"] = acceptance.teardown()
    report["error"] = error
    report["checks"] = acceptance.checks.items
    found = verdict.problems(
        acceptance.checks.items,
        verdict.REQUIRED_LOCAL,
        error,
        {"stack_cleaned": verdict.stack_cleaned(report["teardown"])},
    )
    report["summary"] = {
        "passed": sum(c["passed"] for c in acceptance.checks.items),
        "failed": [c["id"] for c in acceptance.checks.items if not c["passed"]],
        "problems": found,
    }
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.evidence.write_text(json.dumps(report, indent=2, sort_keys=True, default=str) + "\n")
    print(json.dumps(report["summary"]), flush=True)
    return verdict.exit_code(found)


if __name__ == "__main__":
    sys.exit(main())
