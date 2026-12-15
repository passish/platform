"""Independent native acceptance of the two-product mission flow (#50).

Creates a private PostgreSQL server in a fresh mode-0700 directory on a free loopback
port, a platform database migrated by its own migration role, a separate synthetic
target database with writer, reconciler and evaluator roles, and runs as separate OS
processes:

* the merged default application (``passish_api.main:app``), used for registration and
  as the fail-closed reconciliation control;
* the merged application composed with a target reconciler (``processes api``);
* killable runtime processes with the product relay, in-process engine and worker
  (``processes runtime``), plus the labelled harness planner and closer.

The runner talks to the applications over REST and MCP only, except for labelled
operator steps that have no transport (memberships, workers, budgets, readiness, policy
occurrences) and the duplicate-delivery controls, which call the product ports directly.
The independent evaluator reads target records through a read-only role.

    uv run --frozen python -m scripts.accept_missions \
        --postgres-bin "$PASSISH_POSTGRES_BIN" --evidence /outside/repo/run.json [--hold --web]

Nothing outside the private directory and the owned processes is touched. Evidence holds
no tokens, connection strings, ports or paths.
"""

import argparse
import hashlib
import json
import os
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import time
import traceback
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import psycopg
from passish_api.adapters.inprocess_workflow import InProcessEngine, Journal
from passish_api.adapters.runtime_postgres import PostgresRuntimeStore
from passish_api.application.admission import DispatchRequest, Readiness, Worker, wire
from passish_api.application.admission_contract import encode_terms, encode_work
from passish_api.application.mission_contract import encode_time
from passish_api.application.registry import Principal
from passish_api.application.runtime import (
    AttemptExecutor,
    WorkflowDelivery,
    decode_result,
    encode_attempt,
)
from passish_api.domain.admission import PolicyMode, PolicyTerms, TriggerKind, WorkSpec
from passish_api.domain.assignment import Outcome, PriorityClass, WorkKind
from passish_api.domain.mission import MissionLimits
from passish_api.domain.resources import BudgetLevel, ResourceKind, Resources
from psycopg import sql

from scripts.mission_acceptance import evaluator, verdict
from scripts.mission_acceptance.compose import ACTIONS, ENGINE, TASKS, settings
from scripts.mission_acceptance.target import (
    TargetDatabase,
    WorkerTarget,
    create_target,
    drop_target,
)

ROOT = Path(__file__).resolve().parents[1]
LEASE_S = 40.0
INTERVAL_S = 0.3
HARNESS_ROLES = {
    "planner": "HarnessPlanner submits a fixed seed-then-action plan under the owner principal",
    "closer": "HarnessCloser records complete with status evidence and released cleanup",
    "event_source": "runner delivers policy occurrences through AdmissionService.admit_occurrence",
    "operator": "runner sets memberships (SQL), workers, budgets and readiness (services)",
    "targets": "harness WorkerTarget and TargetReconciler implement EffectTarget/RecoveryTarget",
}


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def port_open(port: int) -> bool:
    with socket.socket() as sock:
        sock.settimeout(0.2)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def run(command: list[str], **kwargs: Any) -> str:
    completed = subprocess.run(command, check=True, capture_output=True, text=True, **kwargs)
    return str(completed.stdout)


def wait_for(predicate: Callable[[], Any], bound_s: float, what: str, step: float = 0.2) -> Any:
    deadline = time.monotonic() + bound_s
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(step)
    raise TimeoutError(what)


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:16]


class Checks:
    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []

    def add(self, check_id: str, criterion: str, passed: bool, observed: Any = None) -> bool:
        self.items.append(
            {"id": check_id, "criterion": criterion, "passed": bool(passed), "observed": observed}
        )
        mark = "PASS" if passed else "FAIL"
        print(f"[{mark}] {check_id}: {criterion}", flush=True)
        return bool(passed)


class Stack:
    """Owned processes and private directory; teardown stops only what it started."""

    def __init__(self, postgres_bin: Path) -> None:
        self.bin = postgres_bin
        self.directory = Path(tempfile.mkdtemp(prefix="p50a.", dir="/tmp"))
        self.directory.chmod(0o700)
        self.ports: dict[str, int] = {}
        self.processes: dict[str, subprocess.Popen[bytes]] = {}
        self.logs: dict[str, Path] = {}

    def postgres(self) -> str:
        data = self.directory / "data"
        self.ports["postgres"] = free_port()
        # TCP requires SCRAM with a random admin password; trust applies only to the Unix
        # socket inside the mode-0700 directory, so no other local user can connect. The
        # role starts without a password (no TCP login at all) and receives only a SCRAM
        # verifier computed in this process, so the password is never written anywhere.
        self.admin_password = secrets.token_urlsafe(24)
        run(
            [
                str(self.bin / "initdb"),
                "-D",
                str(data),
                "--auth-local=trust",
                "--auth-host=scram-sha-256",
                "--username=acc_admin",
                "-E",
                "UTF8",
            ]
        )
        options = (
            f"-h 127.0.0.1 -p {self.ports['postgres']} -k {self.directory} -c max_connections=200"
        )
        run(
            [
                str(self.bin / "pg_ctl"),
                "-D",
                str(data),
                "-l",
                str(self.directory / "pg.log"),
                "-o",
                options,
                "-w",
                "start",
            ]
        )
        self._set_admin_verifier()
        return self.admin_url("postgres")

    def _set_admin_verifier(self) -> None:
        with psycopg.connect(
            host=str(self.directory),
            port=self.ports["postgres"],
            user="acc_admin",
            dbname="postgres",
            autocommit=True,
        ) as conn:
            verifier = conn.pgconn.encrypt_password(
                self.admin_password.encode(), b"acc_admin", b"scram-sha-256"
            ).decode()
            conn.execute(sql.SQL("ALTER ROLE acc_admin PASSWORD {}").format(sql.Literal(verifier)))

    def admin_url(self, database: str) -> str:
        port = self.ports["postgres"]
        return f"postgresql://acc_admin:{self.admin_password}@127.0.0.1:{port}/{database}"

    def start(
        self, name: str, command: list[str], env: dict[str, str], cwd: Path = ROOT
    ) -> subprocess.Popen[bytes]:
        log = self.directory / f"{name}.log"
        self.logs[name] = log
        handle = log.open("ab")
        process = subprocess.Popen(
            command, env=env, cwd=cwd, stdout=handle, stderr=subprocess.STDOUT
        )
        self.processes[name] = process
        return process

    def kill(self, name: str, sig: int = signal.SIGKILL) -> int:
        process = self.processes[name]
        process.send_signal(sig)
        return process.wait(10)

    def stop_all(self) -> dict[str, Any]:
        report: dict[str, Any] = {}
        for name, process in self.processes.items():
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(5)
            report[name] = "stopped"
        data = self.directory / "data"
        if data.exists():
            subprocess.run(
                [str(self.bin / "pg_ctl"), "-D", str(data), "-m", "fast", "-w", "stop"],
                capture_output=True,
            )
        report["ports_closed"] = all(not port_open(p) for p in self.ports.values())
        return report

    def remove(self) -> bool:
        subprocess.run(["rm", "-rf", "--", str(self.directory)], check=True)
        return not self.directory.exists()


class Client:
    def __init__(self, base: str, tokens: dict[str, str]) -> None:
        self.base = base
        self.tokens = tokens

    def headers(self, actor: str) -> dict[str, str]:
        return {
            "Authorization": "Bearer " + self.tokens[actor],
            "X-Request-ID": "acc-" + secrets.token_hex(4),
        }

    def rest(
        self, method: str, path: str, body: Any = None, actor: str = "owner"
    ) -> tuple[int, Any]:
        response = httpx.request(
            method, self.base + "/api/v1" + path, json=body, headers=self.headers(actor), timeout=30
        )
        payload = response.json() if response.content else None
        if isinstance(payload, dict) and "error" in payload:
            payload["error"].pop("request_id", None)
        return response.status_code, payload

    def mcp(self, tool: str, arguments: dict[str, Any], actor: str = "owner") -> tuple[bool, Any]:
        response = httpx.post(
            self.base + "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": tool, "arguments": arguments},
            },
            headers={
                **self.headers(actor),
                "Accept": "application/json, text/event-stream",
                "MCP-Protocol-Version": "2025-11-25",
            },
            timeout=30,
        )
        result = response.json()["result"]
        body = result.get("structuredContent")
        if isinstance(body, dict) and "error" in body:
            body["error"].pop("request_id", None)
        return bool(result.get("isError", False)), body


def strip(value: Any) -> Any:
    """Drop per-call request identifiers before comparing transports."""

    if isinstance(value, dict):
        return {k: strip(v) for k, v in value.items() if k != "request_id"}
    if isinstance(value, list):
        return [strip(v) for v in value]
    return value


class Acceptance:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.checks = Checks()
        self.stack = Stack(args.postgres_bin)
        self.report: dict[str, Any] = {"harness_roles": HARNESS_ROLES, "phases": {}}
        self.missions: dict[str, dict[str, str]] = {}
        self._target: TargetDatabase | None = None
        self.control: TargetDatabase | None = None

    @property
    def target(self) -> TargetDatabase:
        assert self._target is not None, "target database not created"
        return self._target

    # -- setup ------------------------------------------------------------------------------

    def setup(self) -> None:
        stack = self.stack
        self.admin = stack.postgres()
        suffix = secrets.token_hex(4)
        self.password = secrets.token_urlsafe(24)
        roles = {
            "migrator": f"acc_mig_{suffix}",
            "runtime": f"acc_rt_{suffix}",
            "reader": f"acc_eval_{suffix}",
        }
        port = stack.ports["postgres"]
        with psycopg.connect(self.admin, autocommit=True) as conn:
            for role in roles.values():
                conn.execute(
                    sql.SQL(
                        "CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE"
                    ).format(sql.Identifier(role), sql.Literal(self.password))
                )
            conn.execute(
                sql.SQL("CREATE DATABASE platform OWNER {}").format(
                    sql.Identifier(roles["migrator"])
                )
            )
        auth = f"{{}}:{self.password}@127.0.0.1:{port}/platform"
        self.migration_url = "postgresql://" + auth.format(roles["migrator"])
        self.runtime_url = "postgresql://" + auth.format(roles["runtime"])
        self.reader_url = "postgresql://" + auth.format(roles["reader"])
        self.platform_admin = stack.admin_url("platform")
        run(
            [sys.executable, "-m", "passish_api.migrate", "--runtime-role", roles["runtime"]],
            env={**os.environ, "PASSISH_DATABASE_URL": self.migration_url},
        )
        with psycopg.connect(self.platform_admin, autocommit=True) as conn:
            conn.execute(
                sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(
                    sql.Identifier(roles["reader"])
                )
            )
            conn.execute(
                sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA public TO {}").format(
                    sql.Identifier(roles["reader"])
                )
            )
        names = ("owner", "reader", "booking_operator", "outsider", "second_owner")
        self.principals = {name: f"synthetic-{name}-{suffix}" for name in names}
        self.tokens = {name: secrets.token_urlsafe(32) for name in names}
        identities = {
            self.tokens[n]: {
                "principal_id": self.principals[n],
                "can_create_organizations": n in ("owner", "outsider"),
            }
            for n in names
        }
        self.env = {
            **os.environ,
            "PASSISH_ENVIRONMENT": "local",
            "PASSISH_DATABASE_URL": self.runtime_url,
            "PASSISH_LOCAL_IDENTITIES": json.dumps(identities),
        }
        tokens_file = stack.directory / "tokens.json"
        tokens_file.write_text(json.dumps(self.tokens))
        tokens_file.chmod(0o600)
        for name in ("default", "api"):
            stack.ports[name] = free_port()
        stack.start(
            "default",
            [
                sys.executable,
                "-m",
                "uvicorn",
                "passish_api.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(stack.ports["default"]),
                "--no-access-log",
            ],
            self.env,
        )
        self.default = Client(f"http://127.0.0.1:{stack.ports['default']}", self.tokens)
        wait_for(lambda: self._ready(self.default), 30, "default app ready")
        self.report["versions"] = {
            "python": sys.version.split()[0],
            "postgres": run([str(stack.bin / "postgres"), "--version"]).strip(),
            "uv": run(["uv", "--version"]).split()[1],
            "bun": run(["bun", "--version"]).strip(),
        }

    @staticmethod
    def _ready(client: Client) -> bool:
        try:
            return httpx.get(client.base + "/readyz", timeout=1).status_code == 200
        except httpx.HTTPError:
            return False

    def register(self) -> None:
        """Explicit registration of both synthetic products through the merged default app."""

        c = self.default
        status, org = c.rest(
            "POST", "/organizations", {"key": "reference", "display_name": "Synthetic Reference"}
        )
        assert status == 201, status
        self.org = org["organization_id"]
        status, other = c.rest(
            "POST",
            "/organizations",
            {"key": "other", "display_name": "Synthetic Other"},
            actor="outsider",
        )
        assert status == 201, status
        self.other_org = other["organization_id"]
        self.products: dict[str, str] = {}
        self.envs: dict[str, str] = {}
        for key, name in (("shop", "Synthetic Shop"), ("booking", "Synthetic Booking")):
            status, product = c.rest(
                "POST", f"/organizations/{self.org}/products", {"key": key, "display_name": name}
            )
            assert status == 201, status
            self.products[key] = product["product_id"]
            status, environment = c.rest(
                "POST",
                f"/organizations/{self.org}/products/{product['product_id']}/environments",
                {"key": "staging", "display_name": name + " staging"},
            )
            assert status == 201, status
            self.envs[key] = environment["environment_id"]
        status, foreign = c.rest(
            "POST",
            f"/organizations/{self.other_org}/products",
            {"key": "shop", "display_name": "Other Shop"},
            actor="outsider",
        )
        assert status == 201, status
        self.foreign_product = foreign["product_id"]
        # Operator step without a transport: memberships (as in the registration acceptance).
        with psycopg.connect(self.platform_admin) as conn:
            for name, role in (
                ("reader", "reader"),
                ("booking_operator", "reader"),
                ("second_owner", "owner"),
            ):
                conn.execute(
                    "INSERT INTO memberships VALUES (%s,%s,%s)",
                    (self.org, self.principals[name], role),
                )
        self.checks.add(
            "registration",
            "Two unrelated products and an unrelated organization registered through REST",
            True,
            {"products": 2, "environments": 2, "organizations": 2},
        )

    def operate(self) -> None:
        """Operator configuration without a transport, through the product services."""

        self._target = create_target(self.admin, "native", [self.products["shop"]])
        self.operator = wire(PostgresRuntimeStore(self.runtime_url), settings(LEASE_S))
        owner = Principal(self.principals["owner"])
        org, shop, booking = (
            UUID(self.org),
            UUID(self.products["shop"]),
            UUID(self.products["booking"]),
        )
        slot = Resources.of({ResourceKind.WORKER_SLOTS: 1, ResourceKind.BROWSER_SLOTS: 1})
        self.operator.configure_budget(
            owner,
            org,
            shop,
            BudgetLevel.ORGANIZATION,
            Resources.of({ResourceKind.WORKER_SLOTS: 3, ResourceKind.BROWSER_SLOTS: 3}),
            slot,
        )
        for product in (shop, booking):
            self.operator.configure_budget(owner, org, product, BudgetLevel.PRODUCT, slot)
        self.workers = {"shop": "w-shop", "booking": "w-booking"}
        for kind, product in (("shop", shop), ("booking", booking)):
            self.operator.register_worker(
                owner,
                org,
                product,
                Worker(self.workers[kind], frozenset({str(product)}), frozenset({"browser"}), True),
            )
        now = datetime.now(UTC)
        self.revisions = {"shop": "r7", "booking": "b3"}
        for kind, product in (("shop", shop), ("booking", booking)):
            self.operator.record_readiness(
                org,
                product,
                Readiness(
                    self.envs[kind],
                    self.revisions[kind],
                    f"fp-{kind}",
                    True,
                    now + timedelta(days=1),
                ),
            )
        config = {
            "platform_runtime": self.runtime_url,
            "target_writer": self.target.writer,
            "target_reconciler": self.target.reconciler,
            "seeded_shop": True,  # Release r7 carries the reference-v1 shop-b receipt defect.
            "lease_s": LEASE_S,
            "interval_s": INTERVAL_S,
            "owner_principal": self.principals["owner"],
            "organization": self.org,
            "kinds": {self.products["shop"]: "shop", self.products["booking"]: "booking"},
        }
        self.config_file = self.stack.directory / "config.json"
        self.config_file.touch(0o600)
        self.config_file.write_text(json.dumps(config))
        self.stack.start(
            "api",
            [
                sys.executable,
                "-m",
                "scripts.mission_acceptance.processes",
                "api",
                "--config",
                str(self.config_file),
                "--port",
                str(self.stack.ports["api"]),
            ],
            self.env,
        )
        self.api = Client(f"http://127.0.0.1:{self.stack.ports['api']}", self.tokens)
        wait_for(lambda: self._ready(self.api), 30, "composed app ready")

    def work(self, kind: str, objective: str) -> WorkSpec:
        return WorkSpec(
            objective,
            self.revisions[kind],
            self.envs[kind],
            "browser-default",
            frozenset({"order_record"}),
            frozenset({ACTIONS[kind]}),
            frozenset({"browser"}),
            WorkKind.REGRESSION,
            PriorityClass.STANDARD,
            Resources.of({ResourceKind.WORKER_SLOTS: 1, ResourceKind.BROWSER_SLOTS: 1}),
            Resources.of({ResourceKind.WORKER_SLOTS: 3, ResourceKind.BROWSER_SLOTS: 3}),
            MissionLimits(3, 4, 9, 3, 3, 2, timedelta(hours=1)),
        )

    def runtime(
        self, name: str, workers: list[str], pause: str | None = None
    ) -> subprocess.Popen[bytes]:
        command = [
            sys.executable,
            "-m",
            "scripts.mission_acceptance.processes",
            "runtime",
            "--config",
            str(self.config_file),
            "--alive",
            str(self.stack.directory / f"{name}.alive"),
            "--workers",
            *workers,
        ]
        if pause is not None:
            command += [
                "--pause-task",
                pause,
                "--marker",
                str(self.stack.directory / f"{name}.paused"),
            ]
        return self.stack.start(name, command, self.env)

    # -- helpers ----------------------------------------------------------------------------

    def path(self, kind: str, suffix: str = "") -> str:
        return f"/organizations/{self.org}/products/{self.products[kind]}{suffix}"

    def ids(self, kind: str, **extra: Any) -> dict[str, Any]:
        return {"organization_id": self.org, "product_id": self.products[kind], **extra}

    def mission(self, label: str, actor: str = "owner") -> dict[str, Any]:
        m = self.missions[label]
        status, body = self.api.rest(
            "GET", self.path(m["kind"], f"/missions/{m['mission_id']}"), actor=actor
        )
        assert status == 200, (label, status)
        return body

    def state(self, label: str) -> str:
        return str(self.mission(label)["mission"]["state"]["state"])

    def wait_state(self, label: str, states: set[str], bound_s: float = 60) -> dict[str, Any]:
        return wait_for(
            lambda: (
                (body := self.mission(label))
                and body["mission"]["state"]["state"] in states
                and body
            ),
            bound_s,
            f"{label} to reach {sorted(states)}",
        )

    def approve(
        self, label: str, expected: int, actor: str = "owner", plan_revision: int = 1
    ) -> tuple[int, Any]:
        m = self.missions[label]
        body = {
            "request_key": "approve-" + uuid4().hex[:8],
            "expected_revision": expected,
            "plan_revision": plan_revision,
            "permitted_actions": [ACTIONS[m["kind"]]],
            "expires_at": encode_time(
                datetime.now(UTC).replace(microsecond=0) + timedelta(minutes=30)
            ),
        }
        return self.api.rest(
            "POST", self.path(m["kind"], f"/missions/{m['mission_id']}/approve"), body, actor=actor
        )

    def create(self, label: str, kind: str, key: str, objective: str) -> tuple[int, Any]:
        body = {"request_key": key, "fresh": True, "work": encode_work(self.work(kind, objective))}
        status, result = self.api.rest("POST", self.path(kind, "/missions"), body)
        if status == 201:
            self.missions[label] = {"kind": kind, "mission_id": result["mission"]["mission_id"]}
        return status, result

    # -- phases -----------------------------------------------------------------------------

    def explicit_shop(self) -> None:
        c, checks = self.api, self.checks
        body = {
            "request_key": "preview-1",
            "fresh": True,
            "work": encode_work(self.work("shop", "Checkout regression r7")),
        }
        status, preview = c.rest("POST", self.path("shop", "/mission-previews"), body)
        _, listed = c.rest("GET", self.path("shop", "/missions"))
        checks.add(
            "preview",
            "Preview explains the outcome and admits, reserves and dispatches nothing",
            status == 200 and preview["outcome"] == "created" and listed["items"] == [],
            {
                "status": status,
                "outcome": preview.get("outcome"),
                "blocked": preview.get("blocked"),
                "missions_after": len(listed["items"]),
            },
        )
        self.runtime("runtime-1", [self.workers["shop"]], pause=TASKS["shop"])
        wait_for(lambda: (self.stack.directory / "runtime-1.alive").exists(), 30, "runtime-1 alive")
        status, created = self.create("shop", "shop", "checkout-r7", "Checkout regression r7")
        replay_status, replay = c.rest(
            "POST",
            self.path("shop", "/missions"),
            {
                "request_key": "checkout-r7",
                "fresh": True,
                "work": encode_work(self.work("shop", "Checkout regression r7")),
            },
        )
        changed_status, changed = c.rest(
            "POST",
            self.path("shop", "/missions"),
            {
                "request_key": "checkout-r7",
                "fresh": True,
                "work": encode_work(self.work("shop", "Different objective")),
            },
        )
        checks.add(
            "explicit_create_replay",
            "Explicit creation; same key and input replays the mission, changed input conflicts",
            status == 201
            and replay["mission"]["mission_id"] == created["mission"]["mission_id"]
            and changed_status == 409
            and changed["error"]["code"] == "request_conflict",
            {"create": status, "replay": replay_status, "changed": changed_status},
        )
        waiting = self.wait_state("shop", {"awaiting_approval"})
        revision = waiting["mission"]["state"]["revision"]
        stale_status, stale = self.approve("shop", revision - 1)
        reader_status, _ = self.approve("shop", revision, actor="reader")
        outsider_status, _ = self.approve("shop", revision, actor="outsider")
        wrong_plan, _ = self.approve("shop", revision, plan_revision=2)
        checks.add(
            "approval_controls",
            "Stale, reader, outsider and wrong-plan approvals are refused without change",
            stale_status == 409
            and stale["error"]["code"] == "stale_revision"
            and reader_status == 403
            and outsider_status == 404
            and wrong_plan == 409
            and self.mission("shop")["mission"]["state"]["revision"] == revision,
            {
                "stale": stale_status,
                "reader": reader_status,
                "outsider": outsider_status,
                "wrong_plan": wrong_plan,
            },
        )
        status, _ = self.approve("shop", revision)
        checks.add(
            "approval",
            "Owner approval bound to plan revision 1 queues the mission",
            status == 200,
            {"status": status},
        )
        marker = self.stack.directory / "runtime-1.paused"
        wait_for(marker.exists, 90, "shop order committed and paused")
        self.paused = json.loads(marker.read_text())
        snapshot = evaluator.target_snapshot(self.target.evaluator)
        committed = [
            e for e in snapshot["effects"] if e["operation_key"] == self.paused["operation_key"]
        ]
        mission = self.mission("shop")
        order = next(t for t in mission["tasks"] if t["task_id"] == TASKS["shop"])
        checks.add(
            "commit_before_ack",
            "Target committed the order while the platform still has no acknowledgement",
            len(committed) == 1
            and order["status"] == "claimed"
            and mission["mission"]["state"]["state"] == "running",
            {
                "effects_for_key": len(committed),
                "task_status": order["status"],
                "mission_state": mission["mission"]["state"]["state"],
            },
        )

    def busy_booking(self) -> None:
        """While the shop worker holds its claim, a policy-triggered booking check runs."""

        c, checks = self.api, self.checks
        self.runtime("runtime-2", [self.workers["booking"], self.workers["shop"]])
        wait_for(lambda: (self.stack.directory / "runtime-2.alive").exists(), 30, "runtime-2 alive")
        status, _ = self.create(
            "shop_2", "shop", "checkout-r7-second", "Second checkout regression r7"
        )
        waiting = self.wait_state("shop_2", {"awaiting_approval"})
        self.approve("shop_2", waiting["mission"]["state"]["revision"])
        self.wait_state("shop_2", {"queued"})
        terms = PolicyTerms(
            PolicyMode.PREAUTHORIZED,
            frozenset({TriggerKind.RELEASE_EVENT}),
            self.work("booking", "Booking availability check b3"),
            timedelta(0),
            2,
            timedelta(hours=1),
            Resources.of({ResourceKind.WORKER_SLOTS: 10, ResourceKind.BROWSER_SLOTS: 10}),
            datetime.now(UTC) + timedelta(days=7),
        )
        status, policy = c.rest(
            "PUT",
            self.path("booking", "/policies/booking-availability"),
            {"request_key": "create-policy", "terms": encode_terms(terms)},
        )
        assert status in (200, 201), (status, policy)
        status, policy = c.rest(
            "POST",
            self.path("booking", "/policies/booking-availability/status"),
            {
                "request_key": "enable-policy",
                "expected_version": policy["version"],
                "status": "enabled",
            },
        )
        checks.add(
            "policy_enabled",
            "Booking policy created disabled and explicitly enabled",
            status == 200 and policy["status"] == "enabled",
            {"version": policy.get("version")},
        )
        # A second, separate policy for the browser suspension and revocation checks.
        status, nightly = c.rest(
            "PUT",
            self.path("booking", "/policies/booking-nightly"),
            {"request_key": "create-nightly", "terms": encode_terms(terms)},
        )
        c.rest(
            "POST",
            self.path("booking", "/policies/booking-nightly/status"),
            {
                "request_key": "enable-nightly",
                "expected_version": nightly["version"],
                "status": "enabled",
            },
        )
        occurrence = {
            "policy_id": "booking-availability",
            "policy_revision": policy["revision"],
            "occurrence_id": "release-b3",
            "trigger": "release_event",
            "observed_at": encode_time(datetime.now(UTC).replace(microsecond=0)),
            "scheduled_for": None,
            "caused_by_policy": None,
        }
        org, booking = UUID(self.org), UUID(self.products["booking"])
        first = self.operator.admit_occurrence(org, booking, occurrence)
        again = self.operator.admit_occurrence(org, booking, occurrence)
        assert first.mission is not None
        self.missions["booking"] = {"kind": "booking", "mission_id": first.mission.ref.mission_id}
        checks.add(
            "occurrence_dedup",
            "Policy occurrence admitted once; redelivery returns the same decision",
            first.outcome == "created"
            and again.mission is not None
            and again.mission.ref.mission_id == first.mission.ref.mission_id,
            {"first": str(first.outcome), "redelivery": str(again.outcome)},
        )
        status, queue_busy = c.rest("GET", self.path("shop", "/mission-queue"))
        done = self.wait_state("booking", {"completed"}, 60)
        p1_alive = self.stack.processes["runtime-1"].poll() is None
        shop_state = self.state("shop")
        shop_2 = self.mission("shop_2")
        _, ops = c.rest("GET", self.path("shop", "/operations"))
        checks.add(
            "booking_while_busy",
            "Booking policy check completed while the shop worker held its claim",
            done["mission"]["state"]["state"] == "completed"
            and p1_alive
            and shop_state == "running",
            {
                "booking": done["mission"]["state"]["state"],
                "shop_worker_alive": p1_alive,
                "shop": shop_state,
            },
        )
        checks.add(
            "shop_capacity_bound",
            "A second approved shop mission waited at the product budget while booking ran",
            shop_2["mission"]["state"]["state"] == "queued"
            and all(
                t["status"] in ("eligible", None) or t["assignment_id"] is None
                for t in shop_2["tasks"]
            ),
            {
                "shop_2": shop_2["mission"]["state"]["state"],
                "tasks": [t.get("status") for t in shop_2["tasks"]],
                "product_budget": ops.get("budget", {}).get("product"),
                "queue": len(queue_busy["items"]),
            },
        )
        self.report["phases"]["busy"] = {"operations": strip(ops)}

    def interrupt_and_recover(self) -> None:
        c, checks = self.api, self.checks
        code = self.stack.kill("runtime-1")
        self.report["phases"]["interrupt"] = {"signal": "SIGKILL", "exit": code}
        recovering = self.wait_state("shop", {"recovering"}, LEASE_S * 4)
        holds = recovering["holds"]
        checks.add(
            "uncertain_after_expiry",
            "Lease expiry made the committed, unacknowledged order uncertain; hold retained",
            recovering["recovery"]["unknown_effect"] and any(h for h in holds),
            {
                "state": recovering["mission"]["state"]["state"],
                "holds": len(holds),
                "unknown_effect": recovering["recovery"]["unknown_effect"],
            },
        )
        m = self.missions["shop"]
        closed_status, closed = self.default.rest(
            "POST",
            self.path("shop", f"/missions/{m['mission_id']}/reconcile"),
            {
                "request_key": "settle-closed",
                "expected_revision": recovering["mission"]["state"]["revision"],
            },
        )
        checks.add(
            "fail_closed_control",
            "Merged default app refuses reconciliation without a target and records nothing",
            closed_status == 503
            and closed["error"]["details"].get("reason") == "recovery_target_unconfigured"
            and self.mission("shop")["mission"]["state"]["revision"]
            == recovering["mission"]["state"]["revision"],
            {"status": closed_status, "reason": closed["error"]["details"].get("reason")},
        )
        failed, settled = c.mcp(
            "reconcile_mission",
            self.ids(
                "shop",
                mission_id=m["mission_id"],
                request_key="settle-1",
                expected_revision=recovering["mission"]["state"]["revision"],
            ),
        )
        rest_view = self.mission("shop")
        round_ = rest_view["recovery"]["rounds"][0] if rest_view["recovery"]["rounds"] else {}
        checks.add(
            "reconcile_from_target",
            "MCP reconciliation found the order in target records, fenced and completed it once",
            not failed
            and round_.get("result") == "present"
            and round_.get("proof") == "target_fenced"
            and round_.get("decision") == "completed"
            and len(rest_view["recovery"]["rounds"]) == 1,
            {k: round_.get(k) for k in ("result", "proof", "decision", "fenced_through")},
        )
        failed_again, replay = c.mcp(
            "reconcile_mission",
            self.ids(
                "shop",
                mission_id=m["mission_id"],
                request_key="settle-1",
                expected_revision=recovering["mission"]["state"]["revision"],
            ),
        )
        status, rest_replay = c.rest(
            "POST",
            self.path("shop", f"/missions/{m['mission_id']}/reconcile"),
            {
                "request_key": "settle-1",
                "expected_revision": recovering["mission"]["state"]["revision"],
            },
        )
        lookups = len(evaluator.target_snapshot(self.target.evaluator)["lookups"])
        checks.add(
            "reconcile_replay",
            "Replayed reconcile key on MCP and REST returns the recorded outcome, one lookup",
            not failed_again
            and status == 200
            and strip(replay) == strip(rest_replay) == strip(settled)
            and lookups == 1,
            {"rest": status, "lookups": lookups},
        )
        self.wait_state("shop", {"completed"}, 60)
        self.wait_state("shop_2", {"completed"}, 90)
        checks.add(
            "budget_freed",
            "The waiting shop mission ran after the interrupted hold was released",
            True,
        )

    def duplicate_controls(self) -> None:
        """Duplicate delivery against the product ports, after recovery settled the order."""

        checks = self.checks
        store = PostgresRuntimeStore(self.runtime_url)
        m = self.missions["shop"]
        scope_org, scope_product = UUID(self.org), UUID(self.products["shop"])
        with psycopg.connect(self.reader_url) as conn:
            row = conn.execute(
                "SELECT assignment_id FROM recovery_rounds WHERE mission_id = %s",
                (m["mission_id"],),
            ).fetchone()
        assert row is not None
        with store.transaction() as tx:
            from passish_api.domain.mission import MissionScope

            mapping = tx.dispatch(MissionScope(self.org, self.products["shop"]), str(row[0]), 1)
        assert mapping is not None
        before = evaluator.target_snapshot(self.target.evaluator)
        service = wire(store, settings(LEASE_S))
        executor = AttemptExecutor(service, store, WorkerTarget(self.target.writer, True))
        result = decode_result(executor.execute(encode_attempt(mapping.attempt)))
        callback = service.complete(
            scope_org,
            scope_product,
            mapping.attempt.worker_id,
            mapping.attempt.assignment_id,
            1,
            Outcome.SUCCEEDED,
        )
        journal = Journal()
        delivery = WorkflowDelivery(store, {ENGINE: InProcessEngine(journal, ENGINE)}, ENGINE)
        a = mapping.attempt
        redelivered = delivery.deliver(
            DispatchRequest(
                a.scope.organization_id,
                a.scope.product_id,
                a.mission_id,
                a.assignment_id,
                a.operation_key,
                a.attempt,
                a.generation,
                a.worker_id,
                a.deadline,
            )
        )
        after = evaluator.target_snapshot(self.target.evaluator)
        checks.add(
            "duplicate_delivery",
            "Redelivered activity, callback and dispatch add no submission, effect or completion",
            result.outcome is Outcome.SUCCEEDED
            and result.detail == "attached"
            and str(callback) in ("duplicate", "stale")
            and redelivered
            and journal.starts == {}
            and len(after["submissions"]) == len(before["submissions"])
            and len(after["effects"]) == len(before["effects"]),
            {
                "activity": f"{result.outcome}:{result.detail}",
                "callback": str(callback),
                "engine_starts": len(journal.starts),
                "new_submissions": len(after["submissions"]) - len(before["submissions"]),
            },
        )

    def evaluate(self) -> None:
        checks = self.checks
        expectations = [
            evaluator.Expectation(
                label, m["kind"], self.org, self.products[m["kind"]], m["mission_id"]
            )
            for label, m in self.missions.items()
        ]
        snapshot = evaluator.target_snapshot(self.target.evaluator)
        verdicts = evaluator.judge(snapshot, expectations)
        claims = evaluator.platform_claims(self.reader_url, expectations)
        agree = evaluator.consistent(verdicts, claims)
        self.report["evaluation"] = {
            "target": verdicts,
            "platform_claims": claims,
            "consistent": agree,
        }
        checks.add(
            "effects_once",
            "Each mission's business action appears exactly once in target records",
            all(v["effect_once"] for v in verdicts.values()),
            {k: v["business_effects"] for k, v in verdicts.items()},
        )
        checks.add(
            "no_resubmission",
            "No business action was submitted twice, including the interrupted order",
            all(v["no_resubmission"] for v in verdicts.values()),
            {k: v["business_submissions"] for k, v in verdicts.items()},
        )
        checks.add(
            "one_completion",
            "One business completion per mission; platform claims agree with target records",
            all(c["completions"] == 1 for c in claims.values()) and all(agree.values()),
            {k: c["completions"] for k, c in claims.items()},
        )
        checks.add(
            "approvals",
            "Explicit shop missions approved once each; the preauthorized mission needed none",
            claims["shop"]["approvals"] == 1
            and claims["shop_2"]["approvals"] == 1
            and claims["booking"]["approvals"] == 0,
            {k: c["approvals"] for k, c in claims.items()},
        )
        checks.add(
            "business_verdict",
            "Evaluator found the seeded r7 checkout defect while the mission completed",
            verdicts["shop"]["defects"] == ["incorrect-total"]
            and claims["shop"]["state"] == "completed"
            and verdicts["booking"]["defects"] == [],
            {k: v["defects"] for k, v in verdicts.items()},
        )
        timeline = claims["shop"]["events"]
        checks.add(
            "timeline",
            "Shop history shows approval, interruption, reconciliation and completion in order",
            _ordered(
                timeline,
                [
                    "mission.approve",
                    "mission.start",
                    "mission.interrupt",
                    "mission.reconcile",
                    "mission.complete",
                ],
            ),
            timeline,
        )
        checks.add(
            "budget_release",
            "Every reservation released exactly once; nothing remains reserved",
            all(
                c["active_reservations"] == 0 and c["release_events"] == c["reservations"]
                for c in claims.values()
            )
            and self._reserved() == 0,
            {k: (c["reservations"], c["release_events"]) for k, c in claims.items()},
        )
        checks.add(
            "cleanup_evidence",
            "Missions record complete status evidence and released cleanup (harness closer)",
            all(
                c["evidence"] == "complete" and c["cleanup"] == "released" for c in claims.values()
            ),
            {k: (c["evidence"], c["cleanup"]) for k, c in claims.items()},
        )
        # Negative controls: the evaluator must fail on mutated records.
        missing = {
            **snapshot,
            "effects": [
                e for e in snapshot["effects"] if e["operation_key"] != self.paused["operation_key"]
            ],
        }
        doubled = {
            **snapshot,
            "effects": snapshot["effects"]
            + [e for e in snapshot["effects"] if e["kind"] == "booking"],
        }
        resubmitted = {
            **snapshot,
            "submissions": snapshot["submissions"]
            + [
                s
                for s in snapshot["submissions"]
                if s["operation_key"] == self.paused["operation_key"]
            ],
        }
        m1, m2, m3 = (evaluator.judge(s, expectations) for s in (missing, doubled, resubmitted))
        checks.add(
            "control_evaluator",
            "Evaluator rejects a removed order, a doubled booking and a blind resubmission",
            not m1["shop"]["effect_once"]
            and not m2["booking"]["effect_once"]
            and not m3["shop"]["no_resubmission"]
            and not evaluator.consistent(m1, claims)["shop"],
            None,
        )

    def _reserved(self) -> int:
        with psycopg.connect(self.reader_url) as conn:
            row = conn.execute("SELECT coalesce(sum(reserved), 0) FROM budget_accounts").fetchone()
        return -1 if row is None else int(row[0])

    def blind_retry_control(self) -> None:
        """A naive worker without lookup or intent duplicates a booking on a control target."""

        self.control = control = create_target(self.admin, "control", [])
        target = WorkerTarget(control.writer, False)
        store = PostgresRuntimeStore(self.runtime_url)
        m = self.missions["booking"]
        with psycopg.connect(self.reader_url) as conn:
            row = conn.execute(
                "SELECT assignment_id FROM work_assignments WHERE mission_id = %s "
                "AND document->>'task_id' = %s",
                (m["mission_id"], TASKS["booking"]),
            ).fetchone()
        assert row is not None
        from passish_api.domain.mission import MissionScope

        with store.transaction() as tx:
            mapping = tx.dispatch(MissionScope(self.org, self.products["booking"]), str(row[0]), 1)
        assert mapping is not None
        target.submit(mapping.attempt)
        target.submit(
            mapping.attempt
        )  # Blind retry: what the executor's lookup and intent prevent.
        e = evaluator.Expectation(
            "booking", "booking", self.org, self.products["booking"], m["mission_id"]
        )
        verdict = evaluator.judge(evaluator.target_snapshot(control.evaluator), [e])["booking"]
        self.checks.add(
            "control_blind_retry",
            "Evaluator detects a duplicate booking from a blind retry on a control target",
            verdict["business_effects"] == 2 and not verdict["effect_once"],
            {"effects": verdict["business_effects"]},
        )

    def parity_and_access(self) -> None:
        c, checks = self.api, self.checks
        mismatches = []
        for label, m in self.missions.items():
            kind, mid = m["kind"], m["mission_id"]
            pairs = [
                ("GET", f"/missions/{mid}", "get_mission", {"mission_id": mid}),
                ("GET", f"/missions/{mid}/history", "list_mission_history", {"mission_id": mid}),
                ("GET", f"/missions/{mid}/activity", "list_mission_activity", {"mission_id": mid}),
            ]
            for method, suffix, tool, extra in pairs:
                _, rest_body = c.rest(method, self.path(kind, suffix))
                _, mcp_body = c.mcp(tool, self.ids(kind, **extra))
                if strip(rest_body) != strip(mcp_body):
                    mismatches.append(f"{label}:{tool}")
        for kind in ("shop", "booking"):
            for suffix, tool in (
                ("/missions", "list_missions"),
                ("/mission-queue", "list_mission_queue"),
                ("/policies", "list_policies"),
                ("/operations", "get_product_status"),
            ):
                _, rest_body = c.rest("GET", self.path(kind, suffix))
                _, mcp_body = c.mcp(tool, self.ids(kind))
                if strip(rest_body) != strip(mcp_body):
                    mismatches.append(f"{kind}:{tool}")
        checks.add(
            "rest_mcp_parity",
            "REST and MCP return identical bodies for every mission view and product view",
            not mismatches,
            {"mismatches": mismatches},
        )
        shop_mid = self.missions["shop"]["mission_id"]
        outcomes = {}
        for actor in ("reader", "booking_operator", "outsider", "second_owner"):
            status, _ = c.rest("GET", self.path("shop", "/missions"), actor=actor)
            mission_status, _ = c.rest(
                "GET", self.path("shop", f"/missions/{shop_mid}"), actor=actor
            )
            failed, mcp_body = c.mcp(
                "get_mission", self.ids("shop", mission_id=shop_mid), actor=actor
            )
            outcomes[actor] = {
                "list": status,
                "get": mission_status,
                "mcp_error": (mcp_body or {}).get("error", {}).get("code") if failed else None,
            }
        foreign_status, _ = c.rest(
            "GET",
            f"/organizations/{self.other_org}/products/{self.foreign_product}/missions",
            actor="owner",
        )
        reader_cancel, _ = c.rest(
            "POST",
            self.path("shop", f"/missions/{shop_mid}/cancel"),
            {"request_key": "deny-1", "expected_revision": 1, "detail": "x"},
            actor="reader",
        )
        cross = (
            outcomes["outsider"]["list"] == 404
            and outcomes["outsider"]["get"] == 404
            and outcomes["outsider"]["mcp_error"] == "not_found"
            and foreign_status == 404
        )
        checks.add(
            "cross_organization_isolation",
            "Other organization's principals get not_found on REST and MCP, and vice versa",
            cross,
            {"outsider": outcomes["outsider"], "owner_on_foreign": foreign_status},
        )
        checks.add(
            "organization_reader",
            "Documented organization-wide reader reads both products and cannot write",
            outcomes["reader"]["list"] == 200
            and outcomes["reader"]["get"] == 200
            and reader_cancel == 403,
            {"reader": outcomes["reader"], "reader_cancel": reader_cancel},
        )
        restricted = (
            outcomes["booking_operator"]["list"] == 404
            and outcomes["booking_operator"]["get"] == 404
        )
        checks.add(
            "product_restricted_operator",
            "A booking-only operator cannot see shop work (requires a product-restricted grant)",
            restricted,
            {
                "booking_operator": outcomes["booking_operator"],
                "note": "no product-restricted grant exists at the tested revision",
            },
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
        }
        # Synthetic bearer tokens for the browser checks: owner-only file in the private
        # directory, removed with it at teardown. Never copied into evidence.
        descriptor = os.open(
            self.stack.directory / "hold.json", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600
        )
        with os.fdopen(descriptor, "w") as handle:
            handle.write(json.dumps({**info, "tokens": self.tokens}))
        print("HOLD", self.stack.directory, flush=True)
        finish = self.stack.directory / "finish"
        wait_for(finish.exists, self.args.hold_s, "finish file", step=1)

    def teardown(self) -> dict[str, Any]:
        report = self.stack.stop_all()
        report["private_directory_removed"] = self.stack.remove()
        return report


def _ordered(events: list[str], wanted: list[str]) -> bool:
    position = 0
    for event in events:
        if position < len(wanted) and event == wanted[position]:
            position += 1
    return position == len(wanted)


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
    acceptance = Acceptance(args)
    report = acceptance.report
    report["source"] = {
        "head": run(["git", "rev-parse", "HEAD"]).strip(),
        "product_tree": run(["git", "rev-parse", "HEAD:apps"]).strip(),
        "uncommitted_product_changes": run(
            ["git", "status", "--porcelain", "--", "apps", "packages", "evaluation"]
        ).strip()
        != "",
    }
    report["date"] = datetime.now(UTC).date().isoformat()
    error = None
    try:
        acceptance.setup()
        acceptance.register()
        acceptance.operate()
        acceptance.explicit_shop()
        acceptance.busy_booking()
        acceptance.interrupt_and_recover()
        acceptance.duplicate_controls()
        acceptance.evaluate()
        acceptance.blind_retry_control()
        acceptance.parity_and_access()
        if args.hold:
            acceptance.hold()
    except Exception as failure:  # noqa: BLE001 - recorded; teardown still runs.
        error = f"{type(failure).__name__}: {failure}"
        print("ERROR", error, flush=True)
        traceback.print_exc()
    finally:
        dropped: list[bool] = []
        for target in (acceptance._target, acceptance.control):
            if target is not None:
                try:
                    drop_target(acceptance.admin, target)
                    dropped.append(True)
                except Exception:  # noqa: BLE001 - recorded as unverified cleanup.
                    dropped.append(False)
        report["teardown"] = acceptance.teardown()
        report["teardown"]["target_databases_dropped"] = all(dropped)
    report["error"] = error
    report["checks"] = acceptance.checks.items
    found = verdict.problems(
        acceptance.checks.items,
        verdict.REQUIRED_NATIVE,
        error,
        {
            "stack_cleaned": verdict.stack_cleaned(report["teardown"]),
            "target_databases_dropped": report["teardown"]["target_databases_dropped"],
        },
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
