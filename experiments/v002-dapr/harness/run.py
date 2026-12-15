"""Host harness for the isolated V002 Dapr Workflow prototype.

Requires only Podman and the Python standard library on the host. All runtime containers
join one ``--internal`` network (no gateway), are created with ``--pull=never`` and carry
the ``v002dapr.run=<run-id>`` label plus a ``v002dapr-<run-id>-`` name. Cleanup is scoped
to that one run (see ``resources.py``): resources of other runs, or anything else on the
host, are never listed for removal. A run refuses to start if its names already exist.

Usage:
  python3 harness/run.py stage
  python3 harness/run.py run [--suite baseline|settlement|takeover] [--keep] [--only NAME...]
                             [--app-image IMAGE]
  python3 harness/run.py inventory --run-id RUN_ID     # read-only
  python3 harness/run.py down --run-id RUN_ID          # explicit, one run only
"""

import argparse
import json
import signal
import socket
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from resources import LABEL, ResourceError, inventory, name_prefix, name_taken, preflight
from resources import teardown as scoped_teardown

ROOT = Path(__file__).resolve().parents[1]
P = "v002dapr"
APP_IMAGE = f"localhost/{P}-app:dev"
CAPTURE_IMAGE = f"localhost/{P}-capture:dev"
DAPR = "1.19.3"
IMAGES = {
    "daprd": "docker.io/daprio/daprd:" + DAPR,
    "placement": "docker.io/daprio/placement:" + DAPR,
    "scheduler": "docker.io/daprio/scheduler:" + DAPR,
    "postgres": "docker.io/library/postgres:19.0-alpine3.25",
    "python": "docker.io/library/python:3.15.3-slim-trixie",
    "alpine": "docker.io/library/alpine:3.25.0",
}
PG_ENV = ["-e", "POSTGRES_USER=v002", "-e", "POSTGRES_PASSWORD=v002-local-only"]
LEDGER_DSN = "host=v002dapr-statedb dbname=passish user=v002 password=v002-local-only"
TARGET_DSN = "host=v002dapr-targetdb dbname=target user=v002 password=v002-local-only"
APP_ID = "v002worker"


def sh(*args: str, check: bool = True, timeout: float = 120) -> str:
    proc = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    if check and proc.returncode != 0:
        raise RuntimeError(f"{' '.join(args[:4])}...: {proc.stderr.strip()[:800]}")
    return proc.stdout.strip()


def podman(*args: str, check: bool = True, timeout: float = 120) -> str:
    return sh("podman", *args, check=check, timeout=timeout)


PROBLEMS: list[str] = []  # non-fatal harness problems, surfaced in summary.json


def problem(text: str) -> None:
    PROBLEMS.append(text)
    print(json.dumps({"at": now(), "event": "harness_problem", "detail": text}), flush=True)


def logs_of(container: str) -> str:
    """Container stdout and stderr together (Python logging writes to stderr)."""
    proc = subprocess.run(["podman", "logs", container], capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        problem(f"podman logs {container} failed: {proc.stderr.strip()[:200]}")
        return f"[harness] podman logs failed (rc={proc.returncode})\n"
    return proc.stdout + proc.stderr


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@dataclass
class Env:
    run_id: str
    out: Path
    pods: list[str] = field(default_factory=list)
    captures: dict[str, Any] = field(default_factory=dict)
    subnet: str = ""
    timeline: list[dict[str, Any]] = field(default_factory=list)
    dead: set[str] = field(default_factory=set)
    passes: int = 0

    def n(self, service: str) -> str:
        """Run-scoped resource name; the in-network alias stays ``v002dapr-<service>``."""
        return f"{name_prefix(self.run_id)}{service}"

    @property
    def net(self) -> str:
        return self.n("net")

    def worker_id(self, pod: str) -> str:
        return pod.removeprefix(name_prefix(self.run_id))

    def note(self, event: str, **data: object) -> None:
        entry = {"at": now(), "event": event, **data}
        self.timeline.append(entry)
        print(json.dumps(entry, default=str), flush=True)

    # --- infrastructure -------------------------------------------------------------
    def run(self, service: str, image: str, *args: str, opts: tuple[str, ...] = ()) -> None:
        podman(
            "run",
            "-d",
            "--pull=never",
            "--name",
            self.n(service),
            "--label",
            f"{LABEL}={self.run_id}",
            "--network",
            f"{self.net}:alias={P}-{service}",
            *opts,
            image,
            *args,
        )

    def up(self) -> None:
        podman("network", "create", "--internal", "--label", f"{LABEL}={self.run_id}", self.net)
        sql = str(ROOT / "sql")
        self.run(
            "statedb",
            IMAGES["postgres"],
            opts=(
                *PG_ENV,
                "-v",
                f"{sql}:/sql:ro,Z",
                "-v",
                f"{sql}/statedb-init.sh:/docker-entrypoint-initdb.d/10-init.sh:ro,Z",
            ),
        )
        self.run(
            "targetdb",
            IMAGES["postgres"],
            opts=(
                *PG_ENV,
                "-e",
                "POSTGRES_DB=target",
                "-v",
                f"{sql}/target.sql:/docker-entrypoint-initdb.d/10-target.sql:ro,Z",
            ),
        )
        for db in ("statedb", "targetdb"):
            self.wait_pg(self.n(db))
        self.run(
            "target",
            APP_IMAGE,
            "python",
            "-m",
            "target_service",
            opts=("-e", f"TARGET_DSN={TARGET_DSN}"),
        )
        self.run(
            "placement",
            IMAGES["placement"],
            "--port",
            "50005",
            "--mode",
            "standalone",
            "--healthz-port",
            "8081",
            "--enable-metrics=false",
            opts=("--entrypoint", "/placement"),
        )
        podman("volume", "create", "--label", f"{LABEL}={self.run_id}", self.n("scheduler-data"))
        self.run(
            "scheduler",
            IMAGES["scheduler"],
            "--port",
            "50006",
            "--mode",
            "standalone",
            "--etcd-data-dir",
            "/data",
            "--healthz-port",
            "8082",
            "--enable-metrics=false",
            opts=("--entrypoint", "/scheduler", "-v", f"{self.n('scheduler-data')}:/data:U"),
        )
        self.start_worker()

    def wait_pg(self, name: str) -> None:
        for _ in range(60):
            if podman("exec", name, "pg_isready", "-U", "v002", check=False).endswith(
                "accepting connections"
            ):
                # The entrypoint restarts postgres after init scripts; confirm stability.
                time.sleep(2)
                if podman("exec", name, "pg_isready", "-U", "v002", check=False).endswith(
                    "accepting connections"
                ):
                    return
            time.sleep(1)
        raise TimeoutError(name)

    @property
    def live(self) -> list[str]:
        return [p for p in self.pods if p not in self.dead]

    @property
    def app(self) -> str:
        return f"{self.live[-1]}-app"

    def pod_ip(self, pod: str) -> str:
        fmt = f'{{{{(index .NetworkSettings.Networks "{self.net}").IPAddress}}}}'
        return podman("inspect", f"{pod}-infra", "--format", fmt)

    def reconcile(self, org: str, product: str) -> dict[str, Any]:
        """Run one independent reconciler pass in its own run-scoped container."""
        self.passes += 1
        name = self.n(f"reconciler-{self.passes}")
        if name_taken(name):
            raise ResourceError(f"name {name!r} already exists; refusing to run reconciler")
        before = target_totals(self)
        cmd = [
            "podman",
            "run",
            "--rm",
            "--pull=never",
            "--name",
            name,
            "--label",
            f"{LABEL}={self.run_id}",
            "--network",
            self.net,
            "-e",
            f"LEDGER_DSN={LEDGER_DSN}",
            "-e",
            f"TARGET_URL=http://{P}-target:8080",
            APP_IMAGE,
            "python",
            "-m",
            "v002dapr.reconciler",
            "--org",
            org,
            "--product",
            product,
            "--dapr-host",
            self.pod_ip(self.live[-1]),
            "--pass-id",
            f"pass-{self.passes}",
        ]
        started = time.time()
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        lines = proc.stdout.strip().splitlines()
        try:
            result = json.loads(lines[-1]) if lines else {}
        except json.JSONDecodeError:
            result = {"unparsed": proc.stdout[-500:]}
        if proc.returncode != 0:
            result["rc"] = proc.returncode
            result["stderr"] = sanitize(proc.stderr[-800:])
            problem(f"reconciler pass {self.passes} rc={proc.returncode}")
        after = target_totals(self)
        result["seconds"] = round(time.time() - started, 1)
        result["target_delta"] = {k: after[k] - before[k] for k in after}
        self.note("reconcile", org=org, product=product, result=result)
        return result

    def start_worker(self) -> str:
        worker = f"w{len(self.pods) + 1}"
        pod = self.n(worker)
        for name in (pod, f"{pod}-infra", f"{pod}-cap", f"{pod}-daprd", f"{pod}-app"):
            if name_taken(name):
                raise ResourceError(f"name {name!r} already exists; refusing to create worker")
        podman(
            "pod",
            "create",
            "--name",
            pod,
            "--infra-name",
            f"{pod}-infra",
            "--label",
            f"{LABEL}={self.run_id}",
            "--network",
            self.net,
        )
        common = ("--pod", pod, "--label", f"{LABEL}={self.run_id}", "--pull=never")
        podman(
            "run",
            "-d",
            "--name",
            f"{pod}-cap",
            *common,
            "--cap-add",
            "NET_RAW,NET_ADMIN",
            CAPTURE_IMAGE,
            "tcpdump",
            "-i",
            "any",
            "-nn",
            "-U",
            "-w",
            "/tmp/c.pcap",
        )
        podman(
            "run",
            "-d",
            "--name",
            f"{pod}-daprd",
            *common,
            "-v",
            f"{ROOT / 'components'}:/components:ro,Z",
            "--entrypoint",
            "/daprd",
            IMAGES["daprd"],
            "--app-id",
            APP_ID,
            "--mode",
            "standalone",
            "--resources-path",
            "/components",
            "--placement-host-address",
            f"{P}-placement:50005",
            "--scheduler-host-address",
            f"{P}-scheduler:50006",
            "--dapr-grpc-port",
            "50001",
            "--dapr-http-port",
            "3500",
            # Settlement suite: the independent reconciler container queries engine status
            # over the internal network. The network stays --internal.
            "--dapr-listen-addresses",
            "0.0.0.0",
            "--enable-metrics=false",
            "--log-level",
            "info",
        )
        podman(
            "run",
            "-d",
            "--name",
            f"{pod}-app",
            *common,
            "-e",
            f"WORKER_ID={worker}",
            "-e",
            f"LEDGER_DSN={LEDGER_DSN}",
            "-e",
            f"TARGET_URL=http://{P}-target:8080",
            APP_IMAGE,
            "python",
            "-m",
            "v002dapr.worker",
        )
        self.pods.append(pod)
        self.wait_log(f"{pod}-app", "ready=True", 90)
        self.note("worker_started", pod=worker)
        return pod

    def wait_log(self, container: str, needle: str, timeout: float) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if needle in logs_of(container):
                return
            time.sleep(1)
        raise TimeoutError(f"{container}: {needle}")

    def kill_worker(self, pod: str | None = None) -> None:
        pod = pod or self.live[-1]
        self.save_logs(pod)
        self.captures[self.worker_id(pod)] = capture_read(self, f"{pod}-cap")
        if not pod.startswith(name_prefix(self.run_id)):
            raise ResourceError(f"refusing to kill {pod!r}: not owned by run {self.run_id}")
        podman("pod", "kill", "--signal", "KILL", pod)
        podman("pod", "rm", "-f", "-t", "0", pod)
        self.dead.add(pod)
        self.note("worker_killed", pod=self.worker_id(pod), signal="SIGKILL")

    def save_logs(self, pod: str) -> None:
        for part in ("app", "daprd"):
            logs = logs_of(f"{pod}-{part}")
            (self.out / "logs").mkdir(exist_ok=True)
            name = f"{P}-{self.worker_id(pod)}-{part}.log"  # same file names as before
            (self.out / "logs" / name).write_text(sanitize(logs))

    # --- data access ---------------------------------------------------------------
    def sql(self, db: str, query: str) -> list[list[str]]:
        container, name = {
            "ledger": (self.n("statedb"), "passish"),
            "dapr": (self.n("statedb"), "dapr"),
            "target": (self.n("targetdb"), "target"),
        }[db]
        proc = subprocess.run(
            [
                "podman",
                "exec",
                container,
                "psql",
                "-U",
                "v002",
                "-d",
                name,
                "-At",
                "-F",
                "\t",
                "-v",
                "ON_ERROR_STOP=1",
                "-c",
                query,
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"psql: {proc.stderr.strip()[:500]}")
        return [line.split("\t") for line in proc.stdout.split("\n") if line]

    def ctl(self, *args: str, timeout: float = 120) -> dict[str, Any]:
        out = podman(
            "exec",
            "-e",
            f"LEDGER_DSN={LEDGER_DSN}",
            self.app,
            "python",
            "-m",
            "v002dapr.ctl",
            *args,
            timeout=timeout,
        )
        result = json.loads(out.splitlines()[-1])
        self.note("ctl", args=list(args), result=result)
        return result

    def wait_fired(self, mission: str, point: str, timeout: float = 60) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            rows = self.sql(
                "ledger",
                f"SELECT count(*) FROM chaos_fired WHERE instance_id='{mission}'"
                f" AND point='{point}'",
            )
            if int(rows[0][0]) > 0:
                self.note("chaos_fired", mission=mission, point=point)
                return
            time.sleep(0.5)
        raise TimeoutError(f"chaos {point} not reached")

    def wait_status(
        self, mission: str, want: set[str], timeout: float = 90, custom: str | None = None
    ) -> dict[str, Any]:
        deadline = time.time() + timeout
        state: dict[str, Any] = {}
        while time.time() < deadline:
            state = self.ctl("status", "--id", mission)
            if state.get("status") in want and (
                custom is None or custom in str(state.get("custom_status"))
            ):
                return state
            time.sleep(1.5)
        return {**state, "timed_out_waiting_for": sorted(want), "custom": custom}

    def observe(self, mission: str, key: str) -> dict[str, Any]:
        product = key.split(":")[0]
        table = "shop_orders" if product == "shop" else "booking_reservations"

        def q(db: str, query: str) -> list[list[str]]:
            return self.sql(db, query)

        subs = q(
            "target",
            f"SELECT outcome, worker FROM submissions WHERE operation_key='{key}' ORDER BY id",
        )
        return {
            "target_submissions": len(subs),
            "target_submission_outcomes": [s[0] for s in subs],
            "target_submission_workers": [s[1] for s in subs],
            "target_effects": int(
                q("target", f"SELECT count(*) FROM {table} WHERE operation_key='{key}'")[0][0]
            ),
            "target_lookups": [
                r[0]
                for r in q(
                    "target", f"SELECT outcome FROM lookups WHERE operation_key='{key}' ORDER BY id"
                )
            ],
            "ledger_operation": dict(
                zip(
                    ["state", "attempts", "generation", "effect_id", "cancel_requested", "reason"],
                    (
                        q(
                            "ledger",
                            "SELECT state, attempts, generation, effect_id, cancel_requested,"
                            f" coalesce(reason,'') FROM operations WHERE operation_key='{key}'",
                        )
                        or [[None] * 6]
                    )[0],
                    strict=True,
                )
            ),
            "ledger_attempts": q(
                "ledger",
                "SELECT generation, worker, kind, outcome FROM attempts"
                f" WHERE operation_key='{key}' ORDER BY id",
            ),
            "evidence_records": int(
                q("ledger", f"SELECT count(*) FROM evidence WHERE operation_key='{key}'")[0][0]
            ),
            "evidence_writes": int(
                q("ledger", f"SELECT count(*) FROM evidence_writes WHERE operation_key='{key}'")[0][
                    0
                ]
            ),
            "completions": q(
                "ledger",
                f"SELECT outcome, worker FROM completions WHERE operation_key='{key}' ORDER BY id",
            ),
            "stale_rejections": q(
                "ledger",
                "SELECT generation, worker, detail FROM"
                f" stale_rejections WHERE operation_key='{key}'",
            ),
            "chaos_fired": q(
                "ledger",
                "SELECT point, worker FROM chaos_fired WHERE instance_id IN (SELECT instance_id"
                f" FROM operations WHERE operation_key='{key}' UNION SELECT '{mission}')"
                " ORDER BY id",
            ),
            "business_completions": q(
                "ledger",
                "SELECT org, outcome, settled_by FROM business_completions"
                f" WHERE operation_key='{key}'",
            ),
            "completion_attempts": q(
                "ledger",
                "SELECT outcome, actor, accepted FROM completion_attempts c"
                " WHERE (org, product, mission_id) IN (SELECT org, product, mission_id"
                f" FROM operations WHERE operation_key='{key}') ORDER BY id",
            ),
            "reconciliations": q(
                "ledger",
                "SELECT pass_id, engine_status, from_state, to_state, action FROM"
                f" reconciliations WHERE operation_key='{key}' ORDER BY id",
            ),
            # Database clock on both sides: first interruption to business completion.
            "recovery_seconds": (
                q(
                    "ledger",
                    "SELECT round(extract(epoch FROM b.at - min(c.at))::numeric, 1)"
                    " FROM business_completions b JOIN operations o USING (operation_key)"
                    " JOIN chaos_fired c ON c.instance_id = o.instance_id"
                    f" WHERE b.operation_key='{key}'"
                    " GROUP BY b.at",
                )
                or [[None]]
            )[0][0],
        }


def sanitize(text: str) -> str:
    home = str(Path.home())
    return text.replace(home, "~").replace(str(ROOT), "<experiment>")


# --- scenarios -------------------------------------------------------------------------
PAYLOAD = {
    "shop": {"sku": "SKU-SYN-001", "quantity": 1},
    "booking": {"slot": "2027-01-10T10:00Z", "guests": 2},
}


def spec(env: Env, name: str, product: str, **extra: object) -> dict[str, Any]:
    mission = f"{env.run_id}-{name}"
    return {
        "mission_id": mission,
        "operation_key": f"{product}:{mission}",
        "org": "org-synthetic",
        "product": product,
        "target_fencing": product == "shop",  # mirrors target_config in sql/target.sql
        "payload": PAYLOAD[product],
        "max_attempts": 3,
        **extra,
    }


def target_totals(env: Env) -> dict[str, int]:
    row = env.sql(
        "target",
        "SELECT (SELECT count(*) FROM submissions), (SELECT count(*) FROM shop_orders)"
        " + (SELECT count(*) FROM booking_reservations)",
    )[0]
    return {"submissions": int(row[0]), "effects": int(row[1])}


def schedule(env: Env, s: dict[str, Any]) -> dict[str, Any]:
    return env.ctl("schedule", "--spec", json.dumps(s))


def chaos(env: Env, s: dict[str, Any], point: str) -> None:
    env.sql("ledger", f"INSERT INTO chaos VALUES ('{iid(s)}', '{point}', 1, NULL)")


def fault(env: Env, product: str, kind: str, remaining: int) -> None:
    env.sql(
        "target",
        f"INSERT INTO faults VALUES ('{product}', '{kind}', {remaining})"
        " ON CONFLICT (product, kind) DO UPDATE SET remaining = EXCLUDED.remaining",
    )


def iid(s: dict[str, Any]) -> str:
    """Engine instance ID of a spec; the baseline and settlement suites use the mission ID."""
    return str(s.get("instance_id") or s["mission_id"])


def finish(env: Env, s: dict[str, Any], timeout: float = 120) -> dict[str, Any]:
    status = env.wait_status(iid(s), {"COMPLETED", "FAILED", "TERMINATED"}, timeout)
    return {"workflow": status, **env.observe(s["mission_id"], s["operation_key"])}


def expect_single_effect(obs: dict[str, Any], outcome: str = "committed") -> dict[str, bool]:
    return {
        "workflow_completed": obs["workflow"].get("status") == "COMPLETED",
        "exactly_one_target_submission": obs["target_submissions"] == 1,
        "exactly_one_target_effect": obs["target_effects"] == 1,
        "exactly_one_completion": len(obs["completions"]) == 1,
        "completion_outcome": [c[0] for c in obs["completions"]] == [outcome],
        "one_evidence_record": obs["evidence_records"] == 1,
        "ledger_committed": obs["ledger_operation"]["state"] == "committed",
    }


def crash_case(point: str, product: str = "shop") -> Callable[[Env, str], dict[str, Any]]:
    def scenario(env: Env, name: str) -> dict[str, Any]:
        s = spec(env, name, product)
        chaos(env, s, point)
        schedule(env, s)
        env.wait_fired(s["mission_id"], point)
        env.kill_worker()
        env.start_worker()
        obs = finish(env, s)
        checks = expect_single_effect(obs)
        checks["fresh_worker_finished"] = all(
            c[1] != env.worker_id(env.pods[-2]) for c in obs["completions"]
        )
        if point == "after_commit_before_ack":
            checks["reconciled_by_lookup"] = any(
                x.startswith("found:1") for x in obs["target_lookups"]
            )
        if point == "during_evidence":
            checks["evidence_resumed_after_partial_write"] = obs["evidence_writes"] == 2
        return {"observations": obs, "checks": checks}

    return scenario


def control(product: str) -> Callable[[Env, str], dict[str, Any]]:
    def scenario(env: Env, name: str) -> dict[str, Any]:
        s = spec(env, name, product)
        schedule(env, s)
        obs = finish(env, s)
        checks = expect_single_effect(obs)
        checks["no_lookup_needed"] = obs["target_lookups"] == []
        return {"observations": obs, "checks": checks}

    return scenario


def duplicate_delivery(env: Env, name: str) -> dict[str, Any]:
    s = spec(env, name, "booking", gate=True)
    first = schedule(env, s)
    env.wait_status(s["mission_id"], {"RUNNING"}, custom="awaiting go")
    second = schedule(env, s)
    for _ in range(2):
        env.ctl("raise", "--id", s["mission_id"], "--event", "go")
    env.ctl("raise", "--id", s["mission_id"], "--event", "reconcile")
    obs = finish(env, s)
    third = schedule(env, s)
    env.wait_status(s["mission_id"], {"RUNNING"}, custom="awaiting go")
    env.ctl("raise", "--id", s["mission_id"], "--event", "go")
    deadline = time.time() + 60
    while (
        time.time() < deadline
        and len(env.observe(s["mission_id"], s["operation_key"])["completions"]) < 2
    ):
        time.sleep(1)
    rerun = env.ctl("status", "--id", s["mission_id"])
    obs = {
        **obs,
        "first_schedule": first,
        "second_schedule_while_running": second,
        "third_schedule_after_completion": third,
        "rerun_workflow": rerun,
        "after_reschedule": env.observe(s["mission_id"], s["operation_key"]),
    }
    checks = expect_single_effect(obs)
    checks["no_new_submission_after_reschedule"] = (
        obs["after_reschedule"]["target_submissions"] == 1
    )
    checks["no_new_effect_after_reschedule"] = obs["after_reschedule"]["target_effects"] == 1
    # Dapr accepts the same instance ID once the earlier run is terminal. The ledger, not
    # the engine instance ID, must stop the re-run from mutating the target again.
    checks["rerun_completed_from_ledger_without_submit"] = [
        c[0] for c in obs["after_reschedule"]["completions"]
    ] == ["committed", "committed"]
    return {"observations": obs, "checks": checks}


def uncertain_scoped_recovery(env: Env, name: str) -> dict[str, Any]:
    shop, booking = spec(env, name + "-shop", "shop"), spec(env, name + "-booking", "booking")
    fault(env, "shop", "lookup_unavailable", 1)
    fault(env, "booking", "lookup_unavailable", 2)
    for s in (shop, booking):
        chaos(env, s, "after_commit_before_ack")
        schedule(env, s)
        env.wait_fired(s["mission_id"], "after_commit_before_ack")
    env.kill_worker()
    env.start_worker()
    blocked = {
        s["product"]: env.wait_status(s["mission_id"], {"RUNNING"}, custom="blocked")
        for s in (shop, booking)
    }
    cross_scope = env.ctl("recover", "--product", "shop", "--id", booking["mission_id"])
    shop_recovery = env.ctl("recover", "--product", "shop")
    shop_obs = finish(env, shop)
    booking_mid = {
        "workflow": env.ctl("status", "--id", booking["mission_id"]),
        **env.observe(booking["mission_id"], booking["operation_key"]),
    }
    booking_retry_inconclusive = env.ctl("recover", "--product", "booking")
    still_blocked = env.wait_status(booking["mission_id"], {"RUNNING"}, custom="blocked")
    booking_still = env.observe(booking["mission_id"], booking["operation_key"])
    booking_recovery = env.ctl("recover", "--product", "booking")
    booking_obs = finish(env, booking)
    obs = {
        "blocked_before_recovery": blocked,
        "cross_scope_attempt": cross_scope,
        "shop_recovery": shop_recovery,
        "shop": shop_obs,
        "booking_after_shop_recovery": booking_mid,
        "booking_inconclusive_recovery": booking_retry_inconclusive,
        "booking_still_blocked": {"workflow": still_blocked, **booking_still},
        "booking_recovery": booking_recovery,
        "booking": booking_obs,
    }
    checks = {
        "both_blocked_visibly": all(
            "blocked" in str(b.get("custom_status")) for b in blocked.values()
        ),
        "cross_scope_recovery_signalled_nothing": cross_scope.get("signalled") == [],
        "shop_recovery_scoped_to_shop": shop_recovery.get("signalled") == [shop["mission_id"]],
        "booking_untouched_by_shop_recovery": booking_mid["ledger_operation"]["state"] == "blocked"
        and booking_mid["workflow"].get("status") == "RUNNING",
        "inconclusive_lookup_stays_blocked_without_submit": booking_still["ledger_operation"][
            "state"
        ]
        == "blocked"
        and booking_still["target_submissions"] == 1,
        **{f"shop_{k}": v for k, v in expect_single_effect(shop_obs).items()},
        **{f"booking_{k}": v for k, v in expect_single_effect(booking_obs).items()},
    }
    return {"observations": obs, "checks": checks}


def bounded_retry(rejections: int, expect_commit: bool) -> Callable[[Env, str], dict[str, Any]]:
    def scenario(env: Env, name: str) -> dict[str, Any]:
        s = spec(env, name, "shop")
        fault(env, "shop", "reject_before_commit", rejections)
        schedule(env, s)
        obs = finish(env, s)
        fault(env, "shop", "reject_before_commit", 0)
        if expect_commit:
            checks = {
                "workflow_completed": obs["workflow"].get("status") == "COMPLETED",
                "submissions_equal_attempt_budget": obs["target_submissions"] == 3,
                "exactly_one_target_effect": obs["target_effects"] == 1,
                "completion_outcome": [c[0] for c in obs["completions"]] == ["committed"],
            }
        else:
            checks = {
                "workflow_completed_with_failed_outcome": obs["workflow"].get("status")
                == "COMPLETED"
                and [c[0] for c in obs["completions"]] == ["failed"],
                "submissions_bounded_by_budget": obs["target_submissions"] == 3,
                "no_target_effect": obs["target_effects"] == 0,
                "ledger_failed_with_reason": obs["ledger_operation"]["state"] == "failed"
                and "exhausted" in obs["ledger_operation"]["reason"],
            }
        return {"observations": obs, "checks": checks}

    return scenario


def cancel_before_submit(env: Env, name: str) -> dict[str, Any]:
    s = spec(env, name, "booking", gate=True)
    schedule(env, s)
    env.wait_status(s["mission_id"], {"RUNNING"}, custom="awaiting go")
    wrong = env.ctl("cancel", "--id", s["mission_id"], "--product", "shop")
    right = env.ctl("cancel", "--id", s["mission_id"], "--product", "booking")
    obs = {**finish(env, s), "wrong_scope_cancel": wrong, "cancel": right}
    checks = {
        "wrong_scope_cancel_rejected": wrong.get("cancel") == "rejected",
        "workflow_completed": obs["workflow"].get("status") == "COMPLETED",
        "outcome_cancelled": [c[0] for c in obs["completions"]] == ["cancelled"],
        "no_target_submission": obs["target_submissions"] == 0,
        "no_target_effect": obs["target_effects"] == 0,
    }
    return {"observations": obs, "checks": checks}


def cancel_after_commit(env: Env, name: str) -> dict[str, Any]:
    s = spec(env, name, "shop")
    chaos(env, s, "after_commit_before_ack")
    schedule(env, s)
    env.wait_fired(s["mission_id"], "after_commit_before_ack")
    cancel = env.ctl("cancel", "--id", s["mission_id"], "--product", "shop")
    env.kill_worker()
    env.start_worker()
    obs = {**finish(env, s), "cancel": cancel}
    checks = expect_single_effect(obs, outcome="committed_cancel_late")
    return {"observations": obs, "checks": checks}


def engine_terminate(env: Env, name: str) -> dict[str, Any]:
    s = spec(env, name, "shop", gate=True)
    schedule(env, s)
    env.wait_status(s["mission_id"], {"RUNNING"}, custom="awaiting go")
    term = env.ctl("terminate", "--id", s["mission_id"])
    time.sleep(3)
    obs = {**finish(env, s, timeout=30), "terminate": term}
    checks = {
        "workflow_terminated": obs["workflow"].get("status") == "TERMINATED",
        "no_target_submission": obs["target_submissions"] == 0,
        "no_completion_recorded": obs["completions"] == [],
        "ledger_left_unsettled_intended": obs["ledger_operation"]["state"] == "intended",
    }
    return {"observations": obs, "checks": checks}


def stale_worker(env: Env, name: str) -> dict[str, Any]:
    """Freeze a worker after target commit, let a fresh worker take over, then thaw it.

    The frozen activity resumes after a bounded hold and tries to record its stale result.
    """
    s = spec(env, name, "booking")
    env.sql(
        "ledger",
        f"INSERT INTO chaos VALUES ('{s['mission_id']}', 'after_commit_before_ack', 1, 25)",
    )
    schedule(env, s)
    env.wait_fired(s["mission_id"], "after_commit_before_ack")
    old = env.pods[-1]
    podman("pod", "pause", old)
    env.note("worker_paused", pod=old)
    env.start_worker()
    takeover = env.wait_status(s["mission_id"], {"COMPLETED"}, timeout=120)
    podman("pod", "unpause", old)
    env.note("worker_unpaused", pod=old)
    deadline = time.time() + 60
    while (
        time.time() < deadline
        and not env.observe(s["mission_id"], s["operation_key"])["stale_rejections"]
    ):
        time.sleep(1)
    time.sleep(5)  # let the thawed activity report back to its own sidecar
    obs = {"takeover": takeover, **finish(env, s, timeout=10)}
    env.kill_worker(old)
    env.pods.remove(old)
    checks = {
        "takeover_completed_while_old_frozen": takeover.get("status") == "COMPLETED",
        "thawed_worker_result_rejected_by_fence": len(obs["stale_rejections"]) == 1,
        "exactly_one_target_effect": obs["target_effects"] == 1,
        "exactly_one_target_submission": obs["target_submissions"] == 1,
        "exactly_one_completion": len(obs["completions"]) == 1,
        "workflow_still_completed": obs["workflow"].get("status") == "COMPLETED",
    }
    return {"observations": obs, "checks": checks}


def runtime_restart(env: Env, name: str) -> dict[str, Any]:
    s = spec(env, name, "booking", gate=True)
    schedule(env, s)
    env.wait_status(s["mission_id"], {"RUNNING"}, custom="awaiting go")
    env.kill_worker()
    for c in ("scheduler", "placement", "statedb"):
        podman("restart", "--time", "0", env.n(c))
        env.note("restarted", container=c)
    env.wait_pg(env.n("statedb"))
    env.start_worker()
    waiting = env.wait_status(s["mission_id"], {"RUNNING"}, custom="awaiting go")
    env.ctl("raise", "--id", s["mission_id"], "--event", "go")
    obs = {"after_restart": waiting, **finish(env, s)}
    checks = expect_single_effect(obs)
    checks["wait_survived_restart"] = "awaiting go" in str(waiting.get("custom_status"))
    return {"observations": obs, "checks": checks}


def egress_probe(env: Env, name: str) -> dict[str, Any]:
    probe = (
        "import socket,json\nr={}\n"
        "try:\n r['dns']=socket.getaddrinfo('example.com',443)[0][4][0]\n"
        "except Exception as e: r['dns']=type(e).__name__\n"
        "for ip in ('1.1.1.1','8.8.8.8'):\n"
        " s=socket.socket();s.settimeout(3)\n"
        " try: s.connect((ip,443)); r[ip]='connected'\n"
        " except Exception as e: r[ip]=type(e).__name__\n"
        "print(json.dumps(r))"
    )
    out = podman("exec", env.app, "python", "-c", probe, timeout=60)
    result = json.loads(out)
    net = json.loads(podman("network", "inspect", env.net))[0]
    obs = {
        "probe_from_worker": result,
        "network_internal": net.get("internal"),
        "network_driver": net.get("driver"),
    }
    checks = {
        "network_is_internal": net.get("internal") is True,
        "external_dns_failed": not any(ch.isdigit() for ch in str(result["dns"])),
        "external_tcp_failed": all(result[ip] != "connected" for ip in ("1.1.1.1", "8.8.8.8")),
    }
    return {"observations": obs, "checks": checks}


def blind_retry(product: str) -> Callable[[Env, str], dict[str, Any]]:
    """Measurement control: an engine-style blind retry without lookup or fencing token.

    On this branch the shop target fences, so a tokenless submit is refused there; the
    duplicate-effect control therefore runs against booking, which keeps the baseline
    target semantics. The shop variant records the refusal.
    """

    def scenario(env: Env, name: str) -> dict[str, Any]:
        s = spec(env, name, product)
        code = (
            "from target_client import TargetClient\n"
            "import sys,json\n"
            "c=TargetClient('http://v002dapr-target:8080','naive')\n"
            "r=[c.submit(sys.argv[1],sys.argv[2],json.loads(sys.argv[3])).outcome"
            " for _ in range(2)]\n"
            "print(json.dumps(r))"
        )
        out = podman(
            "exec",
            "-e",
            "PYTHONPATH=/app/src/v002dapr",
            env.app,
            "python",
            "-c",
            code,
            product,
            s["operation_key"],
            json.dumps(s["payload"]),
        )
        obs = {
            "naive_submit_outcomes": json.loads(out),
            **env.observe(s["mission_id"], s["operation_key"]),
        }
        checks = {"target_counted_both_submissions": obs["target_submissions"] == 2}
        if product == "shop":
            checks["fencing_target_refused_tokenless_submits"] = (
                obs["target_effects"] == 0 and obs["target_submission_outcomes"] == ["fenced"] * 2
            )
        else:
            checks["target_shows_duplicate_effect"] = obs["target_effects"] == 2
        return {"observations": obs, "checks": checks}

    return scenario


SCENARIOS: dict[str, Callable[[Env, str], dict[str, Any]]] = {
    "egress-probe": egress_probe,
    "negative-control-blind-retry": blind_retry("booking"),
    "control-shop": control("shop"),
    "control-booking": control("booking"),
    "crash-before-intent": crash_case("before_intent"),
    "crash-after-intent": crash_case("after_intent", "booking"),
    "crash-before-submit": crash_case("before_submit"),
    "crash-after-commit-shop": crash_case("after_commit_before_ack", "shop"),
    "crash-after-commit-booking": crash_case("after_commit_before_ack", "booking"),
    "crash-during-evidence": crash_case("during_evidence", "booking"),
    "duplicate-delivery": duplicate_delivery,
    "uncertain-scoped-recovery": uncertain_scoped_recovery,
    "retry-bounded-recovers": bounded_retry(2, expect_commit=True),
    "retry-bounded-exhausted": bounded_retry(5, expect_commit=False),
    "cancel-before-submit": cancel_before_submit,
    "cancel-after-commit": cancel_after_commit,
    "engine-terminate": engine_terminate,
    "runtime-restart": runtime_restart,
    "stale-worker-pause": stale_worker,
}


# --- settlement suite (feat/v002-settlement) -------------------------------------------
# Each settlement scenario uses its own synthetic org, so reconciler passes and scoped
# commands in one scenario cannot reach another scenario's missions.
def sspec(
    env: Env, name: str, product: str, org: str | None = None, **extra: object
) -> dict[str, Any]:
    return spec(env, name, product, org=org or f"org-{name}", **extra)


def kill_holder(env: Env, s: dict[str, Any], point: str) -> str:
    """SIGKILL the worker pod that reached the chaos point (not merely the newest pod)."""
    rows = env.sql(
        "ledger",
        f"SELECT worker FROM chaos_fired WHERE instance_id='{iid(s)}'"
        f" AND point='{point}' ORDER BY id DESC LIMIT 1",
    )
    pod = env.n(rows[0][0])
    env.kill_worker(pod)
    return pod


def obs_of(env: Env, s: dict[str, Any]) -> dict[str, Any]:
    return {
        "workflow": env.ctl("status", "--id", iid(s)),
        **env.observe(s["mission_id"], s["operation_key"]),
    }


def wait_until(pred: Callable[[], bool], timeout: float, every: float = 1.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if pred():
            return True
        time.sleep(every)
    return False


def state_of(env: Env, s: dict[str, Any]) -> str:
    return env.observe(s["mission_id"], s["operation_key"])["ledger_operation"]["state"]


def reconcile_until(
    env: Env, s: dict[str, Any], done: Callable[[dict[str, Any]], bool], timeout: float = 90
) -> list[dict[str, Any]]:
    """Run reconciler passes for the mission's scope until ``done(observation)`` holds."""
    passes: list[dict[str, Any]] = []
    deadline = time.time() + timeout
    while time.time() < deadline:
        passes.append(env.reconcile(s["org"], s["product"]))
        if done(env.observe(s["mission_id"], s["operation_key"])):
            break
        time.sleep(2)
    return passes


def settled(o: dict[str, Any]) -> bool:
    return bool(o["business_completions"])


def repeat_pass(env: Env, s: dict[str, Any]) -> tuple[dict[str, Any], dict[str, bool]]:
    """A further pass over a settled scope must decide nothing and mutate nothing."""
    before = env.observe(s["mission_id"], s["operation_key"])
    result = env.reconcile(s["org"], s["product"])
    after = env.observe(s["mission_id"], s["operation_key"])
    same = ("target_submissions", "target_effects", "business_completions", "ledger_operation")
    return {"repeat_pass": result}, {
        "repeat_pass_no_decision_for_settled_mission": all(
            d.get("operation_key") != s["operation_key"] for d in result.get("decisions", [])
        )
        and "error" not in result,
        "repeat_pass_changed_nothing": all(before[k] == after[k] for k in same),
        "repeat_pass_no_target_mutation": result["target_delta"]
        == {"submissions": 0, "effects": 0},
    }


def no_mutation_in_passes(passes: list[dict[str, Any]]) -> bool:
    return all(p["target_delta"] == {"submissions": 0, "effects": 0} for p in passes)


def outcomes(o: dict[str, Any]) -> list[str]:
    return [b[1] for b in o["business_completions"]]


# Business completion deduplication ----------------------------------------------------
def dedupe_reschedule(env: Env, name: str) -> dict[str, Any]:
    s = sspec(env, name, "shop")
    schedule(env, s)
    first = finish(env, s)
    again = schedule(env, s)  # Dapr accepts the reused ID once the earlier run is terminal
    wait_until(
        lambda: len(env.observe(s["mission_id"], s["operation_key"])["completions"]) >= 2, 60
    )
    obs = {"first": first, "reschedule": again, "after": obs_of(env, s)}
    a = obs["after"]
    checks = {
        "first_run_single_effect": first["target_effects"] == 1,
        "rerun_delivered_second_completion_call": len(a["completions"]) == 2,
        "one_business_completion": outcomes(a) == ["committed"],
        "duplicate_attempt_visible": [c[2] for c in a["completion_attempts"]] == ["t", "f"],
        "no_new_submission": a["target_submissions"] == 1 and a["target_effects"] == 1,
    }
    return {"observations": obs, "checks": checks}


def dedupe_restart(env: Env, name: str) -> dict[str, Any]:
    s = sspec(env, name, "booking")
    chaos(env, s, "after_complete_before_ack")
    schedule(env, s)
    env.wait_fired(s["mission_id"], "after_complete_before_ack")
    killed = kill_holder(env, s, "after_complete_before_ack")
    env.start_worker()
    obs = finish(env, s)
    checks = {
        "workflow_completed": obs["workflow"].get("status") == "COMPLETED",
        "completion_delivered_twice": len(obs["completions"]) == 2,
        "one_business_completion": outcomes(obs) == ["committed"],
        "restarted_delivery_marked_duplicate": [c[2] for c in obs["completion_attempts"]]
        == ["t", "f"]
        and obs["completion_attempts"][1][1] != env.worker_id(killed),
        "exactly_one_target_effect": obs["target_effects"] == 1,
        "exactly_one_target_submission": obs["target_submissions"] == 1,
    }
    return {"observations": obs, "checks": checks}


def synthetic_op(env: Env, key: str, mission: str, org: str, product: str) -> None:
    """A ledger-only operation row (no workflow) to exercise the completion record itself.

    ``operations.instance_id`` is NOT NULL and UNIQUE, so each scope gets its own
    engine-style instance ID (no workflow runs under it).
    """
    instance = f"{org}__{product}__{mission}"
    env.sql(
        "ledger",
        "INSERT INTO operations (operation_key, mission_id, instance_id, org, product, state,"
        f" max_attempts) VALUES ('{key}', '{mission}', '{instance}', '{org}', '{product}',"
        " 'committed', 1)",
    )


def dedupe_concurrent(env: Env, name: str) -> dict[str, Any]:
    mission, org = f"{env.run_id}-{name}", f"org-{name}"
    key = f"shop:{mission}"
    synthetic_op(env, key, mission, org, "shop")
    result = env.ctl("complete-concurrent", "--key", key, "--threads", "32")
    rows = env.sql(
        "ledger",
        f"SELECT count(*), (SELECT count(*) FROM completion_attempts WHERE mission_id='{mission}'),"
        f" (SELECT count(*) FROM completion_attempts WHERE mission_id='{mission}' AND accepted)"
        f" FROM business_completions WHERE mission_id='{mission}'",
    )[0]
    obs = {"concurrent": result, "db_counts": rows}
    checks = {
        "exactly_one_accepted": result.get("accepted") == 1,
        "others_reported_duplicate": result.get("duplicates") == 31,
        "all_saw_same_outcome": result.get("recorded") == ["committed"],
        "one_business_row": rows[0] == "1",
        "all_attempts_logged": rows[1] == "32" and rows[2] == "1",
    }
    return {"observations": obs, "checks": checks}


def dedupe_scoped_identity(env: Env, name: str) -> dict[str, Any]:
    """The identity is (org, product, mission): equal mission IDs in other scopes are distinct."""
    mission = f"{env.run_id}-{name}"
    scopes = [("org-a", "shop"), ("org-b", "shop"), ("org-a", "booking")]
    keys = []
    for org, product in scopes:
        key = f"{product}:{mission}:{org}"
        synthetic_op(env, key, mission, org, product)
        keys.append(key)
    results = [env.ctl("complete-concurrent", "--key", k, "--threads", "1") for k in keys]
    repeat = env.ctl("complete-concurrent", "--key", keys[0], "--threads", "1")
    rows = env.sql(
        "ledger",
        f"SELECT org, product FROM business_completions WHERE mission_id='{mission}'"
        " ORDER BY org, product",
    )
    obs = {"first_deliveries": results, "repeat_in_first_scope": repeat, "rows": rows}
    checks = {
        "each_scope_accepted_once": [r.get("accepted") for r in results] == [1, 1, 1],
        "repeat_in_same_scope_is_duplicate": repeat.get("accepted") == 0,
        "three_scoped_rows": rows == [["org-a", "booking"], ["org-a", "shop"], ["org-b", "shop"]],
    }
    return {"observations": obs, "checks": checks}


# Pre-submit takeover: fencing target versus non-fencing target ------------------------
def crash_before_submit_fencing(env: Env, name: str) -> dict[str, Any]:
    s = sspec(env, name, "shop")
    chaos(env, s, "before_submit")
    schedule(env, s)
    env.wait_fired(s["mission_id"], "before_submit")
    kill_holder(env, s, "before_submit")
    env.start_worker()
    obs = finish(env, s)
    checks = {
        **expect_single_effect(obs),
        "fenced_lookup_was_authoritative_absence": "found:0" in obs["target_lookups"],
        "one_business_completion": outcomes(obs) == ["committed"],
    }
    return {"observations": obs, "checks": checks}


def crash_before_submit_nonfencing(env: Env, name: str) -> dict[str, Any]:
    s = sspec(env, name, "booking")
    chaos(env, s, "before_submit")
    schedule(env, s)
    env.wait_fired(s["mission_id"], "before_submit")
    killed = kill_holder(env, s, "before_submit")
    env.start_worker()
    blocked = env.wait_status(s["mission_id"], {"RUNNING"}, custom="blocked")
    mid = env.observe(s["mission_id"], s["operation_key"])
    wrong = env.ctl(
        "confirm-absent", "--id", s["mission_id"], "--org", "org-other", "--product", "booking"
    )
    gone = not name_taken(killed)  # operator evidence: the previous holder no longer exists
    confirm = env.ctl(
        "confirm-absent", "--id", s["mission_id"], "--org", s["org"], "--product", "booking"
    )
    obs = {
        "blocked": blocked,
        "while_blocked": mid,
        "wrong_scope_confirm": wrong,
        "old_holder_gone": gone,
        "confirm": confirm,
        **finish(env, s),
    }
    checks = {
        "non_authoritative_absence_blocked": "absence not authoritative"
        in str(blocked.get("custom_status")),
        "no_submission_while_uncertain": mid["target_submissions"] == 0,
        "wrong_scope_confirm_rejected": wrong.get("confirm_absent") == "rejected",
        "confirmed_only_after_holder_gone": gone and confirm.get("confirm_absent") == "recorded",
        **expect_single_effect(obs),
        "one_business_completion": outcomes(obs) == ["committed"],
    }
    return {"observations": obs, "checks": checks}


def stale_presubmit_pause(product: str) -> Callable[[Env, str], dict[str, Any]]:
    """Freeze the holder before its submit, let a fresh worker take over, then thaw it."""

    def scenario(env: Env, name: str) -> dict[str, Any]:
        s = sspec(env, name, product)
        env.sql("ledger", f"INSERT INTO chaos VALUES ('{s['mission_id']}', 'before_submit', 1, 30)")
        schedule(env, s)
        env.wait_fired(s["mission_id"], "before_submit")
        holder = env.n(
            env.sql(
                "ledger", f"SELECT worker FROM chaos_fired WHERE instance_id='{s['mission_id']}'"
            )[0][0]
        )
        podman("pod", "pause", holder)
        env.note("worker_paused", pod=env.worker_id(holder))
        env.dead.add(holder)  # not usable for ctl while frozen
        env.start_worker()
        if product == "shop":
            during = env.wait_status(s["mission_id"], {"COMPLETED"}, timeout=150)
        else:
            during = env.wait_status(s["mission_id"], {"RUNNING"}, timeout=150, custom="blocked")
        while_frozen = env.observe(s["mission_id"], s["operation_key"])
        podman("pod", "unpause", holder)
        env.note("worker_unpaused", pod=env.worker_id(holder))
        wait_until(
            lambda: bool(env.observe(s["mission_id"], s["operation_key"])["stale_rejections"]), 90
        )
        after_thaw = env.observe(s["mission_id"], s["operation_key"])
        recover = None
        if product == "booking":
            recover = env.ctl("recover", "--org", s["org"], "--product", "booking")
        obs = {
            "during_takeover": during,
            "while_frozen": while_frozen,
            "after_thaw": after_thaw,
            "recover": recover,
            **finish(env, s),
        }
        env.dead.discard(holder)
        env.kill_worker(holder)
        checks: dict[str, bool] = {
            "workflow_completed": obs["workflow"].get("status") == "COMPLETED",
            "exactly_one_target_effect": obs["target_effects"] == 1,
            "one_business_completion": outcomes(obs) == ["committed"],
            "thawed_holder_result_rejected_by_ledger_fence": len(obs["stale_rejections"]) == 1,
        }
        if product == "shop":
            checks |= {
                "takeover_committed_while_old_frozen": during.get("status") == "COMPLETED"
                and while_frozen["target_effects"] == 1,
                "thawed_stale_submit_refused_by_target_fence": sorted(
                    obs["target_submission_outcomes"]
                )
                == ["committed", "fenced"],
            }
        else:
            checks |= {
                "fresh_worker_blocked_instead_of_submitting": "absence not authoritative"
                in str(during.get("custom_status"))
                and while_frozen["target_submissions"] == 0,
                "thawed_holder_effect_is_the_only_effect": obs["target_submission_outcomes"]
                == ["committed"]
                and obs["target_submission_workers"] == [env.worker_id(holder)],
                "recovered_by_lookup_not_resubmission": recover is not None
                and recover.get("signalled") == [s["mission_id"]],
            }
        return {"observations": obs, "checks": checks}

    return scenario


# Forced termination settlement by the independent reconciler ---------------------------
def settle_pre_submit(env: Env, name: str) -> dict[str, Any]:
    s = sspec(env, name, "shop", gate=True)
    schedule(env, s)
    env.wait_status(s["mission_id"], {"RUNNING"}, custom="awaiting go")
    term = env.ctl("terminate", "--id", s["mission_id"])
    env.wait_status(s["mission_id"], {"TERMINATED"}, timeout=30)
    unsettled = env.observe(s["mission_id"], s["operation_key"])
    passes = reconcile_until(env, s, settled)
    obs = {"terminate": term, "before": unsettled, "passes": passes, **obs_of(env, s)}
    extra, repeat = repeat_pass(env, s)
    obs |= extra
    checks = {
        "terminated_left_unsettled": unsettled["ledger_operation"]["state"] == "intended"
        and unsettled["business_completions"] == [],
        "settled_as_not_submitted": outcomes(obs) == ["not_submitted_engine_terminated"]
        and obs["business_completions"][0][2] == "reconciler",
        "ledger_cancelled": obs["ledger_operation"]["state"] == "cancelled",
        "no_target_submission": obs["target_submissions"] == 0,
        "no_mutation_during_passes": no_mutation_in_passes(passes),
        **repeat,
    }
    return {"observations": obs, "checks": checks}


def settle_after_commit(env: Env, name: str) -> dict[str, Any]:
    s = sspec(env, name, "shop")
    chaos(env, s, "after_commit_before_ack")
    schedule(env, s)
    env.wait_fired(s["mission_id"], "after_commit_before_ack")
    term = env.ctl("terminate", "--id", s["mission_id"])
    kill_holder(env, s, "after_commit_before_ack")
    env.start_worker()
    passes = reconcile_until(env, s, settled)
    obs = {"terminate": term, "passes": passes, **obs_of(env, s)}
    extra, repeat = repeat_pass(env, s)
    obs |= extra
    checks = {
        "workflow_terminated": obs["workflow"].get("status") == "TERMINATED",
        "settled_committed": outcomes(obs) == ["committed_engine_terminated"],
        "lease_respected_before_takeover": any(
            d.get("action") == "skip_lease_active" for p in passes for d in p.get("decisions", [])
        )
        or obs["reconciliations"][0][4] == "lookup",
        "settled_by_lookup": "found:1" in obs["target_lookups"],
        "exactly_one_target_submission": obs["target_submissions"] == 1,
        "exactly_one_target_effect": obs["target_effects"] == 1,
        "no_mutation_during_passes": no_mutation_in_passes(passes),
        **repeat,
    }
    return {"observations": obs, "checks": checks}


def settle_unknown_lookup(env: Env, name: str) -> dict[str, Any]:
    s = sspec(env, name, "shop")
    chaos(env, s, "after_commit_before_ack")
    schedule(env, s)
    env.wait_fired(s["mission_id"], "after_commit_before_ack")
    env.ctl("terminate", "--id", s["mission_id"])
    kill_holder(env, s, "after_commit_before_ack")
    env.start_worker()
    fault(env, "shop", "lookup_unavailable", 1)
    first = reconcile_until(env, s, lambda o: o["ledger_operation"]["state"] == "blocked")
    blocked = env.observe(s["mission_id"], s["operation_key"])
    second = reconcile_until(env, s, settled)
    fault(env, "shop", "lookup_unavailable", 0)
    obs = {"passes_to_blocked": first, "blocked": blocked, "passes": second, **obs_of(env, s)}
    extra, repeat = repeat_pass(env, s)
    obs |= extra
    checks = {
        "inconclusive_lookup_blocked_without_settling": blocked["ledger_operation"]["reason"]
        == "lookup inconclusive; review required"
        and blocked["business_completions"] == [],
        "later_pass_settled_committed": outcomes(obs) == ["committed_engine_terminated"],
        "lookups_unavailable_then_found": obs["target_lookups"][:1] == ["unavailable"]
        and obs["target_lookups"][-1] == "found:1",
        "exactly_one_target_submission": obs["target_submissions"] == 1,
        "exactly_one_target_effect": obs["target_effects"] == 1,
        "no_mutation_during_passes": no_mutation_in_passes(first + second),
        **repeat,
    }
    return {"observations": obs, "checks": checks}


def settle_unknown_nonauthoritative(env: Env, name: str) -> dict[str, Any]:
    s = sspec(env, name, "booking")
    chaos(env, s, "before_submit")
    schedule(env, s)
    env.wait_fired(s["mission_id"], "before_submit")
    env.ctl("terminate", "--id", s["mission_id"])
    killed = kill_holder(env, s, "before_submit")
    env.start_worker()
    first = reconcile_until(env, s, lambda o: o["ledger_operation"]["state"] == "blocked")
    blocked = env.observe(s["mission_id"], s["operation_key"])
    gone = not name_taken(killed)
    confirm = env.ctl(
        "confirm-absent", "--id", s["mission_id"], "--org", s["org"], "--product", "booking"
    )
    second = reconcile_until(env, s, settled)
    obs = {
        "passes_to_blocked": first,
        "blocked": blocked,
        "old_holder_gone": gone,
        "confirm": confirm,
        "passes": second,
        **obs_of(env, s),
    }
    extra, repeat = repeat_pass(env, s)
    obs |= extra
    checks = {
        "non_authoritative_absence_blocked": "absence not authoritative"
        in blocked["ledger_operation"]["reason"]
        and blocked["business_completions"] == [],
        "confirm_recorded_event_not_needed": confirm.get("confirm_absent") == "recorded",
        "settled_not_submitted_after_confirmation": outcomes(obs)
        == ["not_submitted_engine_terminated"],
        "no_target_submission": obs["target_submissions"] == 0,
        "no_mutation_during_passes": no_mutation_in_passes(first + second),
        "confirmation_consumed": env.sql(
            "ledger",
            f"SELECT absence_confirmed FROM operations WHERE operation_key='{s['operation_key']}'",
        )
        == [["f"]],
        **repeat,
    }
    return {"observations": obs, "checks": checks}


def settle_late_callback(point: str, product: str) -> Callable[[Env, str], dict[str, Any]]:
    """Terminate while the holder is slow (not dead), settle, then let it call back late."""

    def scenario(env: Env, name: str) -> dict[str, Any]:
        s = sspec(env, name, product)
        env.sql("ledger", f"INSERT INTO chaos VALUES ('{s['mission_id']}', '{point}', 1, 40)")
        schedule(env, s)
        env.wait_fired(s["mission_id"], point)
        env.ctl("terminate", "--id", s["mission_id"])
        if point == "before_submit" and product == "booking":
            first = reconcile_until(env, s, lambda o: o["ledger_operation"]["state"] == "blocked")
        else:
            first = reconcile_until(env, s, settled)
        before_callback = env.observe(s["mission_id"], s["operation_key"])
        wait_until(
            lambda: bool(env.observe(s["mission_id"], s["operation_key"])["stale_rejections"]),
            90,
        )
        after_callback = env.observe(s["mission_id"], s["operation_key"])
        second: list[dict[str, Any]] = []
        if not settled(after_callback):
            second = reconcile_until(env, s, settled)
        obs = {
            "passes_before_callback": first,
            "before_callback": before_callback,
            "after_callback": after_callback,
            "passes_after_callback": second,
            **obs_of(env, s),
        }
        extra, repeat = repeat_pass(env, s)
        obs |= extra
        checks: dict[str, bool] = {
            "late_callback_rejected_by_ledger_fence": len(obs["stale_rejections"]) == 1,
            "one_business_completion": len(obs["business_completions"]) == 1,
            "reconciler_passes_never_mutated_target": no_mutation_in_passes(first + second),
            **repeat,
        }
        if point == "after_commit_before_ack":
            checks |= {
                "settled_before_callback": outcomes(before_callback)
                == ["committed_engine_terminated"],
                "callback_did_not_change_outcome": outcomes(obs) == ["committed_engine_terminated"],
                "exactly_one_target_effect": obs["target_effects"] == 1,
                "exactly_one_target_submission": obs["target_submissions"] == 1,
            }
        elif product == "shop":
            checks |= {
                "settled_not_submitted_before_callback": outcomes(before_callback)
                == ["not_submitted_engine_terminated"],
                "late_submit_refused_by_target_fence": obs["target_submission_outcomes"]
                == ["fenced"],
                "no_target_effect": obs["target_effects"] == 0,
            }
        else:
            checks |= {
                "uncertain_absence_blocked_not_settled": before_callback["ledger_operation"][
                    "state"
                ]
                == "blocked"
                and before_callback["business_completions"] == [],
                "late_submit_landed_once": obs["target_effects"] == 1
                and obs["target_submissions"] == 1,
                "settled_committed_after_callback": outcomes(obs)
                == ["committed_engine_terminated"],
            }
        return {"observations": obs, "checks": checks}

    return scenario


# Budgets, revocation, scoped cancellation, concurrency ---------------------------------
def budget_concurrent(env: Env, name: str) -> dict[str, Any]:
    org = f"org-{name}"
    env.sql("ledger", f"INSERT INTO budgets VALUES ('{org}', 'shop', 3, 0)")
    specs = [sspec(env, f"{name}-{i}", "shop", gate=True, org=org) for i in range(6)]
    for s in specs:
        s["org"] = org
        schedule(env, s)
    for s in specs:
        env.wait_status(s["mission_id"], {"RUNNING"}, custom="awaiting go")
    env.ctl("raise", "--id", ",".join(s["mission_id"] for s in specs), "--event", "go")
    results = [finish(env, s) for s in specs]
    used = env.sql("ledger", f"SELECT submit_used FROM budgets WHERE org='{org}'")[0][0]
    outs = sorted(outcomes(o)[0] if o["business_completions"] else "-" for o in results)
    obs = {"missions": results, "submit_used": used}
    checks = {
        "all_completed": all(o["workflow"].get("status") == "COMPLETED" for o in results),
        "budget_not_overspent": used == "3",
        "submissions_equal_budget": sum(o["target_submissions"] for o in results) == 3,
        "effects_equal_budget": sum(o["target_effects"] for o in results) == 3,
        "three_committed_three_failed": outs == ["committed"] * 3 + ["failed"] * 3,
        "failures_name_budget": all(
            o["ledger_operation"]["reason"] == "submission budget exhausted"
            for o in results
            if o["ledger_operation"]["state"] == "failed"
        ),
    }
    return {"observations": obs, "checks": checks}


def budget_retries(env: Env, name: str) -> dict[str, Any]:
    s = sspec(env, name, "shop")
    env.sql("ledger", f"INSERT INTO budgets VALUES ('{s['org']}', 'shop', 2, 0)")
    fault(env, "shop", "reject_before_commit", 5)
    schedule(env, s)
    obs = finish(env, s)
    fault(env, "shop", "reject_before_commit", 0)
    checks = {
        "completed_failed": outcomes(obs) == ["failed"],
        "stopped_by_budget_not_attempts": obs["ledger_operation"]["reason"]
        == "submission budget exhausted"
        and obs["ledger_operation"]["attempts"] == "2",
        "submissions_bounded_by_budget": obs["target_submissions"] == 2,
        "no_target_effect": obs["target_effects"] == 0,
    }
    return {"observations": obs, "checks": checks}


def revocation(env: Env, name: str) -> dict[str, Any]:
    org = f"org-{name}"
    gated = [sspec(env, f"{name}-shop-{i}", "shop", gate=True, org=org) for i in range(2)] + [
        sspec(env, f"{name}-booking", "booking", gate=True, org=org)
    ]
    unknown = sspec(env, f"{name}-unknown", "shop", org=org)
    for s in gated:
        s["org"] = org
        schedule(env, s)
    for s in gated:
        env.wait_status(s["mission_id"], {"RUNNING"}, custom="awaiting go")
    unknown["org"] = org
    chaos(env, unknown, "after_commit_before_ack")
    schedule(env, unknown)
    env.wait_fired(unknown["mission_id"], "after_commit_before_ack")
    revoke = env.ctl("revoke", "--org", org, "--product", "shop")
    kill_holder(env, unknown, "after_commit_before_ack")
    env.start_worker()
    env.ctl("raise", "--id", ",".join(s["mission_id"] for s in gated), "--event", "go")
    res = {s["mission_id"]: finish(env, s) for s in [*gated, unknown]}
    shop = [res[s["mission_id"]] for s in gated[:2]]
    booking, unk = res[gated[2]["mission_id"]], res[unknown["mission_id"]]
    obs = {"revoke": revoke, "missions": res}
    checks = {
        "revoked_shop_missions_cancelled": all(
            outcomes(o) == ["cancelled"]
            and o["ledger_operation"]["reason"] == "policy revoked before submit"
            for o in shop
        ),
        "revoked_shop_missions_never_submitted": all(o["target_submissions"] == 0 for o in shop),
        "booking_unaffected": outcomes(booking) == ["committed"] and booking["target_effects"] == 1,
        "in_flight_unknown_reconciled_without_new_submit": outcomes(unk) == ["committed"]
        and unk["target_submissions"] == 1
        and "found:1" in unk["target_lookups"],
    }
    return {"observations": obs, "checks": checks}


def cancel_scope(env: Env, name: str) -> dict[str, Any]:
    a, b = f"org-{name}-a", f"org-{name}-b"
    plan_ = [(a, "shop", 0), (a, "shop", 1), (a, "booking", 2), (b, "shop", 3)]
    specs = []
    for org, product, i in plan_:
        s = spec(env, f"{name}-{i}", product, gate=True, org=org)
        specs.append(s)
        schedule(env, s)
    for s in specs:
        env.wait_status(s["mission_id"], {"RUNNING"}, custom="awaiting go")
    result = env.ctl("cancel-scope", "--org", a, "--product", "shop")
    env.ctl("raise", "--id", f"{specs[2]['mission_id']},{specs[3]['mission_id']}", "--event", "go")
    res = [finish(env, s) for s in specs]
    obs = {"cancel_scope": result, "missions": res}
    checks = {
        "signalled_exactly_scope": result.get("signalled")
        == sorted(s["mission_id"] for s in specs[:2]),
        "scope_cancelled_without_submit": all(
            outcomes(o) == ["cancelled"] and o["target_submissions"] == 0 for o in res[:2]
        ),
        "other_product_same_org_committed": outcomes(res[2]) == ["committed"],
        "same_product_other_org_committed": outcomes(res[3]) == ["committed"],
    }
    return {"observations": obs, "checks": checks}


def multi_worker(env: Env, name: str) -> dict[str, Any]:
    """Three workers share the load; one is killed mid-run; blocked work is surfaced."""
    org = f"org-{name}"
    extra = [env.start_worker(), env.start_worker()]
    specs = [
        spec(env, f"{name}-{i:02d}", "shop" if i % 2 else "booking", org=org) for i in range(24)
    ]
    for s in specs:
        schedule(env, s)
    time.sleep(2)
    victim = extra[0]
    env.kill_worker(victim)
    first = {
        s["mission_id"]: env.wait_status(
            s["mission_id"], {"COMPLETED", "FAILED", "TERMINATED"}, timeout=40
        )
        for s in specs
    }
    blocked = sorted(
        m for m, st in first.items() if "absence not authoritative" in str(st.get("custom_status"))
    )
    confirms = []
    if blocked and not name_taken(victim):
        for m in blocked:
            confirms.append(
                env.ctl("confirm-absent", "--id", m, "--org", org, "--product", "booking")
            )
    res = {s["mission_id"]: finish(env, s, timeout=120) for s in specs}
    workers = sorted({c[1] for o in res.values() for c in o["completions"]})
    env.kill_worker(extra[1])
    obs = {
        "victim": env.worker_id(victim),
        "first_wait": first,
        "blocked_after_kill": blocked,
        "confirms": confirms,
        "completing_workers": workers,
        "missions": res,
        "total_submissions": sum(o["target_submissions"] for o in res.values()),
        "total_effects": sum(o["target_effects"] for o in res.values()),
    }
    checks = {
        "all_completed": all(o["workflow"].get("status") == "COMPLETED" for o in res.values()),
        "every_mission_exactly_one_effect": all(o["target_effects"] == 1 for o in res.values()),
        "every_mission_one_business_completion": all(
            outcomes(o) == ["committed"] for o in res.values()
        ),
        "work_spread_over_workers": len(workers) >= 2,
        "extra_submissions_never_effects": all(
            o["target_submission_outcomes"].count("committed") == 1 for o in res.values()
        ),
    }
    return {"observations": obs, "checks": checks}


def reconciler_never_submits(env: Env, name: str) -> dict[str, Any]:
    subs = env.sql("target", "SELECT count(*) FROM submissions WHERE worker LIKE 'reconciler:%'")
    looks = env.sql("target", "SELECT count(*) FROM lookups WHERE worker LIKE 'reconciler:%'")
    passes = env.sql("ledger", "SELECT count(DISTINCT pass_id), count(*) FROM reconciliations")
    obs = {
        "reconciler_submissions": subs[0][0],
        "reconciler_lookups": looks[0][0],
        "passes_and_decisions": passes[0],
        "passes_run_by_harness": env.passes,
    }
    checks = {
        "no_submission_by_any_reconciler": subs == [["0"]],
        "reconciler_did_look_up": int(looks[0][0]) > 0,
    }
    return {"observations": obs, "checks": checks}


# --- candidate checks (feat/v002-candidate) --------------------------------------------
EXPECT: dict[str, str] = {}  # image role -> expected local image ID, set from the CLI


def runtime_identity(env: Env, name: str) -> dict[str, Any]:
    """The running sidecar and app containers use exactly the verified image IDs."""
    pod = env.live[-1]
    daprd = json.loads(podman("inspect", f"{pod}-daprd"))[0]
    app = json.loads(podman("inspect", f"{pod}-app"))[0]
    probe = (
        "import json,urllib.request\n"
        "m=json.load(urllib.request.urlopen('http://127.0.0.1:3500/v1.0/metadata',timeout=10))\n"
        "print(json.dumps({'runtimeVersion':m.get('runtimeVersion'),"
        "'actors':m.get('actorRuntime',{}).get('runtimeStatus')}))"
    )
    meta = json.loads(podman("exec", env.app, "python", "-c", probe, timeout=60))
    obs = {
        "daprd_image": daprd.get("ImageName"),
        "daprd_image_id": daprd.get("Image"),
        "app_image": app.get("ImageName"),
        "app_image_id": app.get("Image"),
        "expected": EXPECT,
        "metadata": meta,
    }
    checks = {
        "daprd_image_id_verified": "daprd" not in EXPECT
        or obs["daprd_image_id"] == EXPECT["daprd"],
        "app_image_id_verified": "app" not in EXPECT or obs["app_image_id"] == EXPECT["app"],
        "runtime_version_reported": bool(meta.get("runtimeVersion")),
    }
    if "runtime_version" in EXPECT:
        checks["runtime_version_expected"] = meta.get("runtimeVersion") == EXPECT["runtime_version"]
    return {"observations": obs, "checks": checks}


def network_positive_control(env: Env, name: str) -> dict[str, Any]:
    """Prove the corrected capture sees an internal source sending to a non-internal address.

    A dedicated, run-owned control pod (not a worker) captures its own traffic. Its probe
    container adds a route for TEST-NET-1 (192.0.2.0/24, reserved, never routed) via the
    run's target container, which does not forward. A TCP connect to 192.0.2.10 therefore
    leaves the pod on the internal network and goes nowhere else. A connect to TEST-NET-2
    (198.51.100.10) without a route fails inside the kernel and emits no packet: the
    capture cannot see such attempts. Traffic to the target service is internal.
    """
    pod = env.n("netctl")
    names = (pod, f"{pod}-infra", f"{pod}-cap", f"{pod}-probe")
    for n in names:
        if name_taken(n):
            raise ResourceError(f"name {n!r} already exists; refusing to create control pod")
    label = ("--label", f"{LABEL}={env.run_id}")
    podman(
        "pod", "create", "--name", pod, "--infra-name", f"{pod}-infra", *label, "--network", env.net
    )
    common = ("--pod", pod, *label, "--pull=never")
    podman(
        "run",
        "-d",
        "--name",
        f"{pod}-cap",
        *common,
        "--cap-add",
        "NET_RAW,NET_ADMIN",
        CAPTURE_IMAGE,
        "tcpdump",
        "-i",
        "any",
        "-nn",
        "-U",
        "-w",
        "/tmp/c.pcap",
    )
    podman(
        "run",
        "-d",
        "--name",
        f"{pod}-probe",
        *common,
        "--cap-add",
        "NET_ADMIN",
        CAPTURE_IMAGE,
        "sleep",
        "600",
    )
    time.sleep(2)  # let tcpdump open the interface
    fmt = f'{{{{(index .NetworkSettings.Networks "{env.net}").IPAddress}}}}'
    target_ip = podman("inspect", env.n("target"), "--format", fmt)

    def probe(cmd: str) -> dict[str, Any]:
        proc = subprocess.run(
            ["podman", "exec", f"{pod}-probe", "sh", "-c", cmd],
            capture_output=True,
            text=True,
            timeout=60,
        )
        return {"cmd": cmd, "rc": proc.returncode, "stderr": proc.stderr.strip()[:200]}

    steps = [
        probe(f"nc -w 2 {P}-target 8080 </dev/null"),
        probe("nc -w 2 198.51.100.10 443 </dev/null"),
        probe(f"ip route add 192.0.2.0/24 via {target_ip}"),
        probe("nc -w 3 192.0.2.10 443 </dev/null"),
        probe("ip route"),
    ]
    time.sleep(2)
    cap = capture_read(env, f"{pod}-cap")
    obs = {"target_ip": target_ip, "steps": steps, "capture": cap}
    dests = cap["ipv4_outbound_destinations"]
    checks = {
        "route_added_in_control_pod_only": steps[2]["rc"] == 0,
        "corrected_filter_sees_internal_source_to_test_net": "192.0.2.10" in dests,
        "legacy_filter_misses_it": not any(
            "192.0.2.10" in line for line in cap["ipv4_packets_outside_internal_subnet"]
        ),
        "internal_target_traffic_not_counted_outbound": target_ip not in dests,
        "unrouted_attempt_failed_without_packet": steps[1]["rc"] != 0
        and "198.51.100.10" not in dests,
        "routed_attempt_got_no_answer": steps[3]["rc"] != 0,
    }
    return {"observations": obs, "checks": checks}


SETTLEMENT: dict[str, Callable[[Env, str], dict[str, Any]]] = {
    "runtime-identity": runtime_identity,
    "egress-probe": egress_probe,
    "network-positive-control": network_positive_control,
    "negative-control-blind-retry": blind_retry("booking"),
    "control-tokenless-retry-fenced-shop": blind_retry("shop"),
    "control-shop": control("shop"),
    "control-booking": control("booking"),
    "dedupe-reschedule": dedupe_reschedule,
    "dedupe-restart": dedupe_restart,
    "dedupe-concurrent": dedupe_concurrent,
    "dedupe-scoped-identity": dedupe_scoped_identity,
    "crash-before-submit-fencing": crash_before_submit_fencing,
    "crash-before-submit-nonfencing": crash_before_submit_nonfencing,
    "stale-presubmit-pause-fencing": stale_presubmit_pause("shop"),
    "stale-presubmit-pause-nonfencing": stale_presubmit_pause("booking"),
    "settle-pre-submit": settle_pre_submit,
    "settle-after-commit": settle_after_commit,
    "settle-unknown-lookup": settle_unknown_lookup,
    "settle-unknown-nonauthoritative": settle_unknown_nonauthoritative,
    "settle-late-callback-commit": settle_late_callback("after_commit_before_ack", "shop"),
    "settle-late-callback-presubmit-fencing": settle_late_callback("before_submit", "shop"),
    "settle-late-callback-presubmit-nonfencing": settle_late_callback("before_submit", "booking"),
    "budget-concurrent": budget_concurrent,
    "budget-retries": budget_retries,
    "revocation": revocation,
    "cancel-scope": cancel_scope,
    "multi-worker": multi_worker,
    "reconciler-never-submits": reconciler_never_submits,
}


# --- takeover suite (feat/v002-takeover) -----------------------------------------------
# Scoped identities: one logical mission ID can exist in several (org, product) scopes.
# Each scope gets its own engine instance ID and operation key.
def ident(
    env: Env, name: str, org: str, product: str, mission: str | None = None, **extra: object
) -> dict[str, Any]:
    mission = mission or f"{env.run_id}-{name}"
    return spec(
        env,
        name,
        product,
        mission_id=mission,
        org=org,
        instance_id=f"{org}__{product}__{mission}",
        operation_key=f"{product}:{org}:{mission}",
        **extra,
    )


def ensure_workers(env: Env, count: int) -> list[str]:
    while len(env.live) < count:
        env.start_worker()
    return list(env.live)


def target_rows(env: Env, s: dict[str, Any]) -> list[list[str]]:
    return env.sql(
        "target",
        f"SELECT id, outcome, worker FROM submissions WHERE operation_key='{s['operation_key']}'"
        " ORDER BY id",
    )


def repeated_mission_identity(env: Env, name: str) -> dict[str, Any]:
    """The same logical mission ID in (alpha, shop), (beta, shop) and (alpha, booking)."""
    ensure_workers(env, 2)
    mission = f"{env.run_id}-{name}"
    a = ident(env, f"{name}-a", "org-alpha", "shop", mission)
    b = ident(env, f"{name}-b", "org-beta", "shop", mission, gate=True)
    c = ident(env, f"{name}-c", "org-alpha", "booking", mission)
    scheduled = {"b": schedule(env, b)}
    env.wait_status(iid(b), {"RUNNING"}, custom="awaiting go")
    # (alpha, shop): crash after target commit; a live worker takes over by lookup.
    chaos(env, a, "after_commit_before_ack")
    scheduled["a"] = schedule(env, a)
    env.wait_fired(iid(a), "after_commit_before_ack")
    killed_a = kill_holder(env, a, "after_commit_before_ack")
    ensure_workers(env, 2)
    a_obs = finish(env, a)
    # (beta, shop): scoped business cancellation before submit.
    wrong_cancel = env.ctl("cancel", "--id", mission, "--org", "org-gamma", "--product", "shop")
    cancel = env.ctl("cancel", "--id", mission, "--org", "org-beta", "--product", "shop")
    b_obs = finish(env, b)
    # (alpha, booking): engine termination after commit, settled by the reconciler.
    chaos(env, c, "after_commit_before_ack")
    scheduled["c"] = schedule(env, c)
    env.wait_fired(iid(c), "after_commit_before_ack")
    terminate = env.ctl("terminate", "--id", iid(c))
    kill_holder(env, c, "after_commit_before_ack")
    ensure_workers(env, 2)
    passes = reconcile_until(env, c, settled)
    c_obs = obs_of(env, c)
    other_scopes = [env.reconcile("org-alpha", "shop"), env.reconcile("org-beta", "shop")]
    extra, repeat = repeat_pass(env, c)
    resolve = {
        "mission_only": env.ctl("resolve", "--id", mission),
        "product_only": env.ctl("resolve", "--id", mission, "--product", "shop"),
        "org_only": env.ctl("resolve", "--id", mission, "--org-filter", "org-alpha"),
        "full_scope": env.ctl(
            "resolve", "--id", mission, "--org-filter", "org-beta", "--product", "shop"
        ),
    }
    bare = env.ctl("status", "--id", mission)
    rows = env.sql(
        "ledger",
        "SELECT org, product, instance_id, operation_key FROM operations"
        f" WHERE mission_id='{mission}' ORDER BY org, product",
    )
    completions = env.sql(
        "ledger",
        "SELECT org, product, outcome, settled_by FROM business_completions"
        f" WHERE mission_id='{mission}' ORDER BY org, product",
    )
    obs = {
        "mission_id": mission,
        "scheduled": scheduled,
        "operations": rows,
        "business_completions": completions,
        "alpha_shop": a_obs,
        "alpha_shop_killed_holder": env.worker_id(killed_a),
        "beta_shop_wrong_scope_cancel": wrong_cancel,
        "beta_shop_cancel": cancel,
        "beta_shop": b_obs,
        "alpha_booking_terminate": terminate,
        "alpha_booking_passes": passes,
        "alpha_booking": c_obs,
        "other_scope_passes": other_scopes,
        "resolve": resolve,
        "status_of_bare_mission_id": bare,
        **extra,
    }
    checks = {
        "three_distinct_engine_ids": len({r[2] for r in rows}) == 3
        and scheduled == {k: {"scheduled": iid(x)} for k, x in (("a", a), ("b", b), ("c", c))},
        "three_distinct_operation_keys": len({r[3] for r in rows}) == 3,
        "bare_mission_id_is_not_an_engine_instance": bare.get("status") == "NOT_FOUND",
        "alpha_shop_committed_by_lookup_after_kill": a_obs["workflow"].get("status") == "COMPLETED"
        and a_obs["target_effects"] == 1
        and a_obs["target_submissions"] == 1
        and "found:1" in a_obs["target_lookups"],
        "wrong_scope_cancel_rejected": wrong_cancel.get("cancel") == "rejected",
        "beta_shop_cancelled_without_submit": cancel.get("instance_id") == iid(b)
        and b_obs["target_submissions"] == 0
        and outcomes(b_obs) == ["cancelled"],
        "alpha_booking_terminated_and_settled_by_lookup": c_obs["workflow"].get("status")
        == "TERMINATED"
        and outcomes(c_obs) == ["committed_engine_terminated"]
        and c_obs["target_effects"] == 1
        and c_obs["target_submissions"] == 1,
        "reconciler_touched_only_its_scope": all(
            d.get("operation_key") == c["operation_key"]
            for p in passes
            for d in p.get("decisions", [])
        )
        and all(p.get("decisions") == [] for p in other_scopes),
        "no_mutation_during_passes": no_mutation_in_passes(passes + other_scopes),
        "three_scoped_business_completions": completions
        == [
            ["org-alpha", "booking", "committed_engine_terminated", "reconciler"],
            ["org-alpha", "shop", "committed", "workflow"],
            ["org-beta", "shop", "cancelled", "workflow"],
        ],
        "ambiguous_resolution_fails_closed": resolve["mission_only"].get("matches") == 3
        and resolve["product_only"].get("matches") == 2
        and resolve["org_only"].get("matches") == 2
        and all(
            resolve[k].get("resolve") == "rejected"
            for k in ("mission_only", "product_only", "org_only")
        ),
        "full_scope_resolves_to_one_instance": resolve["full_scope"].get("instance_id") == iid(b),
        **repeat,
    }
    return {"observations": obs, "checks": checks}


def held_submit(product: str, mode: str) -> Callable[[Env, str], dict[str, Any]]:
    """Hold a submission inside the target, then kill or pause its worker; others are live.

    The hold is deterministic: the target logs the submission, records the holder and waits
    for the harness, before any fencing check or effect. Takeover is left to the workers
    that are already running; no worker is started during the scenario.
    """

    def scenario(env: Env, name: str) -> dict[str, Any]:
        org = f"org-{name}"
        s = ident(env, name, org, product)
        k = s["operation_key"]
        ensure_workers(env, 3)
        env.sql(
            "target",
            f"INSERT INTO holds (product, operation_key) VALUES ('{product}', '{k}')",
        )
        schedule(env, s)
        holder_id = ""

        def held() -> bool:
            nonlocal holder_id
            row = env.sql(
                "target",
                f"SELECT coalesce(held_worker, '') FROM holds WHERE operation_key='{k}'",
            )
            holder_id = row[0][0]
            return bool(holder_id)

        if not wait_until(held, 60, 0.3):
            raise TimeoutError("submission never reached the hold")
        holder = env.n(holder_id)
        others = [env.worker_id(p) for p in env.live if p != holder]
        pods_before = len(env.pods)
        if mode == "kill":
            env.kill_worker(holder)
        else:
            podman("pod", "pause", holder)
            env.dead.add(holder)
            env.note("worker_paused", pod=holder_id)
        if product == "shop":
            during = env.wait_status(iid(s), {"COMPLETED"}, timeout=180)
        else:
            during = env.wait_status(iid(s), {"RUNNING"}, timeout=180, custom="blocked")
        before_release = env.observe(s["mission_id"], s["operation_key"])
        held_rows = target_rows(env, s)
        env.sql("target", f"UPDATE holds SET released = true WHERE operation_key='{k}'")
        env.note("hold_released", key=s["operation_key"])
        wait_until(
            lambda: (
                env.sql(
                    "target",
                    f"SELECT s.outcome FROM submissions s JOIN holds h ON h.submission_id = s.id"
                    f" WHERE h.operation_key='{k}'",
                )[0][0]
                != "received"
            ),
            60,
            0.3,
        )
        if mode == "pause":
            podman("pod", "unpause", holder)
            env.dead.discard(holder)
            env.note("worker_unpaused", pod=holder_id)
            wait_until(
                lambda: bool(env.observe(s["mission_id"], s["operation_key"])["stale_rejections"]),
                90,
            )
        after_release = env.observe(s["mission_id"], s["operation_key"])
        recover = None
        if product == "booking":
            recover = env.ctl(
                "recover", "--org", org, "--product", "booking", "--id", s["mission_id"]
            )
        final = finish(env, s)
        hold_row = env.sql(
            "target",
            "SELECT submission_id, held_worker, extract(epoch FROM resumed_at - held_at)"
            f" FROM holds WHERE operation_key='{k}'",
        )[0]
        if mode == "pause":
            env.kill_worker(holder)  # retire it so later scenarios start from known workers
        actors = [c[1] for c in final["completion_attempts"]]
        held_gen = min(int(x[0]) for x in final["ledger_attempts"] if x[1] == holder_id)
        takeover_claims = [x[1] for x in final["ledger_attempts"] if int(x[0]) == held_gen + 1]
        held_id = hold_row[0]
        held_outcome = next(r[1] for r in target_rows(env, s) if r[0] == held_id)
        obs = {
            "holder": holder_id,
            "other_live_workers": others,
            "takeover_claims_next_generation": takeover_claims,
            "completion_actors": actors,
            "workers_started_during_takeover": len(env.pods) - pods_before,
            "during_takeover": during,
            "before_release": before_release,
            "held_submission_rows_before_release": held_rows,
            "after_release": after_release,
            "held_submission": {
                "id": held_id,
                "outcome": held_outcome,
                "hold_seconds": hold_row[2],
            },
            "recover": recover,
            **final,
        }
        checks: dict[str, bool] = {
            "holder_was_inside_held_submission": held_rows[:1] != []
            and held_rows[0][1] == "received"
            and held_rows[0][2] == holder_id,
            # The first claim after the held generation must come from another worker
            # that was already running; no worker is started during the scenario.
            "takeover_by_already_live_workers": obs["workers_started_during_takeover"] == 0
            and len(others) >= 2
            and takeover_claims != []
            and all(w in others for w in takeover_claims),
            "workflow_completed": final["workflow"].get("status") == "COMPLETED",
            "exactly_one_target_effect": final["target_effects"] == 1,
            "one_scoped_business_completion": outcomes(final) == ["committed"]
            and final["business_completions"][0][0] == org,
        }
        if product == "shop":
            checks |= {
                "takeover_committed_before_release": during.get("status") == "COMPLETED"
                and before_release["target_effects"] == 1,
                "fenced_lookup_was_authoritative_absence": "found:0" in final["target_lookups"],
                "held_submit_refused_by_target_fence": held_outcome == "fenced",
                "submissions_held_then_new": final["target_submission_outcomes"]
                == ["fenced", "committed"],
            }
        else:
            checks |= {
                "uncertain_absence_blocked_without_resubmit": "absence not authoritative"
                in str(during.get("custom_status"))
                and before_release["target_submissions"] == 1
                and before_release["target_effects"] == 0,
                "held_submit_landed_once_after_release": held_outcome == "committed"
                and final["target_submissions"] == 1,
                "settled_by_scoped_recovery_lookup": recover is not None
                and recover.get("signalled") == [iid(s)]
                and final["target_lookups"][-1] == "found:1",
            }
        if mode == "pause":
            checks["late_callback_rejected_by_ledger_fence"] = (
                len(final["stale_rejections"]) == 1 and final["stale_rejections"][0][1] == holder_id
            )
        else:
            checks["killed_holder_left_no_ledger_write"] = final["stale_rejections"] == []
            # A killed holder cannot complete; a thawed one may legitimately complete
            # later under a fresh lease (recorded, not asserted).
            checks["completed_by_other_live_worker"] = all(a in others for a in actors)
        return {"observations": obs, "checks": checks}

    return scenario


TAKEOVER: dict[str, Callable[[Env, str], dict[str, Any]]] = {
    "runtime-identity": runtime_identity,
    "egress-probe": egress_probe,
    "network-positive-control": network_positive_control,
    "negative-control-blind-retry": blind_retry("booking"),
    "control-tokenless-retry-fenced-shop": blind_retry("shop"),
    "control-shop": control("shop"),
    "control-booking": control("booking"),
    "repeated-mission-identity": repeated_mission_identity,
    "held-submit-kill-shop": held_submit("shop", "kill"),
    "held-submit-kill-booking": held_submit("booking", "kill"),
    "held-submit-pause-shop": held_submit("shop", "pause"),
    "held-submit-pause-booking": held_submit("booking", "pause"),
    "reconciler-never-submits": reconciler_never_submits,
}


SUITES = {"baseline": SCENARIOS, "settlement": SETTLEMENT, "takeover": TAKEOVER}


class Sampler(threading.Thread):
    """Sample CPU/memory of this run's running containers every few seconds."""

    def __init__(self, env: Env, every: float = 5.0) -> None:
        super().__init__(daemon=True)
        self.env, self.every = env, every
        self.samples: list[dict[str, Any]] = []
        self.errors: list[str] = []
        self.halt = threading.Event()

    def run(self) -> None:
        keep = ("name", "cpu_percent", "mem_usage", "mem_percent", "net_io", "block_io", "pids")
        while not self.halt.wait(self.every):
            try:
                names = [
                    n
                    for n in podman(
                        "ps",
                        "--filter",
                        f"label={LABEL}={self.env.run_id}",
                        "--format",
                        "{{.Names}}",
                    ).split()
                    if n.startswith(name_prefix(self.env.run_id))
                ]
                if not names:
                    continue
                raw = podman("stats", "--no-stream", "--format", "json", *names, timeout=60)
                stats = json.loads(raw or "[]")
                self.samples.append(
                    {"at": now(), "containers": [{k: x.get(k) for k in keep} for x in stats]}
                )
            except Exception as error:  # noqa: BLE001 - recorded; a container may just have gone
                self.errors.append(f"{now()} {type(error).__name__}: {str(error)[:200]}")


def db_observations(env: Env) -> dict[str, Any]:
    out: dict[str, Any] = {}
    try:
        out["database_bytes"] = dict(
            env.sql(
                "ledger",
                "SELECT datname, pg_database_size(datname) FROM pg_database"
                " WHERE datname IN ('dapr', 'passish')",
            )
        )
        out["target_database_bytes"] = env.sql("target", "SELECT pg_database_size('target')")[0][0]
        out["dapr_tables"] = env.sql(
            "dapr",
            "SELECT relname, n_live_tup, pg_total_relation_size(relid) FROM pg_stat_user_tables"
            " ORDER BY relname",
        )
    except RuntimeError as error:
        out["error"] = str(error)[:300]
        problem(f"database observations failed: {error}")
    return out


# --- commands --------------------------------------------------------------------------
def stage() -> None:
    """Online staging: pull pinned images and build local images. Nothing else needs network."""
    for image in IMAGES.values():
        podman("pull", "-q", image, timeout=900)
    podman(
        "build",
        "--pull=never",
        "-f",
        str(ROOT / "images/app.Containerfile"),
        "-t",
        APP_IMAGE,
        str(ROOT),
        timeout=900,
    )
    # Alpine's musl resolver failed for the package CDN inside podman build on the
    # recording host; resolve on the host and pin it for this build step only.
    cdn = "cdn.alpinelinux.org"
    podman(
        "build",
        "--add-host",
        f"{cdn}:{socket.gethostbyname(cdn)}",
        "-f",
        str(ROOT / "images/capture.Containerfile"),
        "-t",
        CAPTURE_IMAGE,
        str(ROOT / "images"),
        timeout=900,
    )
    for image in [*IMAGES.values(), APP_IMAGE, CAPTURE_IMAGE]:
        print(
            podman(
                "image",
                "inspect",
                image,
                "--format",
                "{{.Id}} {{index .RepoTags 0}} {{.Architecture}}",
            )
        )


def down(run_id: str) -> dict[str, Any]:
    """Remove exactly one run's resources; print and return the report."""
    report = scoped_teardown(run_id)
    print(json.dumps({"cleanup": report}), flush=True)
    return report


def capture_start(env: Env) -> None:
    """Record traffic in the control-plane and target network namespaces."""
    env.subnet = json.loads(podman("network", "inspect", env.net))[0]["subnets"][0]["subnet"]
    for target in (env.n("placement"), env.n("scheduler"), env.n("target")):
        podman(
            "run",
            "-d",
            "--pull=never",
            "--name",
            f"{target}-cap",
            "--label",
            f"{LABEL}={env.run_id}",
            "--network",
            f"container:{target}",
            "--cap-add",
            "NET_RAW,NET_ADMIN",
            CAPTURE_IMAGE,
            "tcpdump",
            "-i",
            "any",
            "-nn",
            "-U",
            "-w",
            "/tmp/c.pcap",
        )


def _dst(line: str) -> str:
    """Destination address of a tcpdump -nn IPv4 line ("IP a.b.c.d.p > e.f.g.h.q: ...")."""
    parts = line.split(" > ", 1)
    if len(parts) != 2:
        return ""
    host = parts[1].split(":", 1)[0].split(" ", 1)[0]
    pieces = host.split(".")
    return ".".join(pieces[:4]) if len(pieces) >= 4 else host


def capture_read(env: Env, name: str) -> dict[str, Any]:
    """Summarize a running capture (read while tcpdump keeps writing with -U)."""

    errors: list[str] = []

    def read(flt: str) -> list[str]:
        cmd = f"tcpdump -nn -r /tmp/c.pcap {flt} 2>/dev/null"
        proc = subprocess.run(
            ["podman", "exec", name, "sh", "-c", cmd], capture_output=True, text=True, timeout=60
        )
        if proc.returncode != 0:
            errors.append(f"rc={proc.returncode} {proc.stderr.strip()[:200]}")
        return proc.stdout.splitlines()

    # Legacy filter (baseline to #31): "not net X" drops every packet with an internal
    # endpoint, so it cannot show an internal container sending to an external address.
    # Kept unchanged for comparison with earlier evidence.
    legacy = read(f"'not net {env.subnet} and not net 127.0.0.0/8 and ip'")
    # Corrected: classify by direction. Outbound = destination outside the internal subnet
    # and loopback, whatever the source; inbound = source outside them.
    local = f"net {env.subnet} or net 127.0.0.0/8"
    outbound = read(f"'ip and not (dst {local})'")
    inbound = read(f"'ip and not (src {local} or src host 0.0.0.0)'")
    dns = read("'udp port 53'")
    queried = sorted(
        {
            w.rstrip(".")
            for line in dns
            for w in line.split()
            if w.endswith(".") and not w[0].isdigit() and len(w) > 2
        }
    )
    return {
        "packets": len(read("")),
        "ipv4_packets_outside_internal_subnet": legacy[:50],  # legacy filter, see above
        "ipv4_outbound_to_non_internal": len(outbound),
        "ipv4_outbound_samples": outbound[:50],
        "ipv4_outbound_destinations": sorted({_dst(line) for line in outbound if _dst(line)}),
        "ipv4_inbound_from_non_internal": len(inbound),
        "ipv4_inbound_samples": inbound[:20],
        "ipv6_packets": len(read("ip6")),
        "ipv6_samples": read("ip6")[:5],
        "dns_names_queried": queried,
        **({"read_errors": errors} if errors else {}),
    }


def planned_names(env: Env) -> list[str]:
    services = [
        "net",
        "statedb",
        "targetdb",
        "target",
        "placement",
        "scheduler",
        "scheduler-data",
        "placement-cap",
        "scheduler-cap",
        "target-cap",
    ]
    return [env.n(x) for x in services]


def verify_images(app_image: str) -> dict[str, str]:
    """Resolve the app and daprd images to local IDs; fail closed on any mismatch."""
    ids = {
        "app": podman("image", "inspect", app_image, "--format", "{{.Id}}"),
        "daprd": podman("image", "inspect", IMAGES["daprd"], "--format", "{{.Id}}"),
    }
    for role in ("app", "daprd"):
        if role in EXPECT and ids[role] != EXPECT[role]:
            raise SystemExit(f"refuse: {role} image ID {ids[role]} != expected {EXPECT[role]}")
    return ids


def final_counts(env: Env) -> dict[str, Any]:
    """Independent end-of-run totals from the target and ledger databases."""

    def one(db: str, query: str) -> list[list[str]]:
        try:
            return env.sql(db, query)
        except RuntimeError as error:
            problem(f"final count failed: {error}")
            return [["error"]]

    return {
        "target_submissions_by_product_outcome": one(
            "target",
            "SELECT product, outcome, count(*) FROM submissions GROUP BY 1, 2 ORDER BY 1, 2",
        ),
        "target_effects": one(
            "target",
            "SELECT 'shop', count(*) FROM shop_orders UNION ALL"
            " SELECT 'booking', count(*) FROM booking_reservations",
        ),
        "target_lookups_by_outcome_prefix": one(
            "target",
            "SELECT split_part(outcome, ':', 1), count(*) FROM lookups GROUP BY 1 ORDER BY 1",
        ),
        "operations_with_more_than_one_effect": one(
            "target",
            "SELECT count(*) FROM (SELECT operation_key FROM shop_orders GROUP BY 1"
            " HAVING count(*) > 1 UNION ALL SELECT operation_key FROM booking_reservations"
            " GROUP BY 1 HAVING count(*) > 1) d",
        ),
        "business_completions_by_settler": one(
            "ledger",
            "SELECT settled_by, count(*) FROM business_completions GROUP BY 1 ORDER BY 1",
        ),
        "completion_attempts_accepted_duplicate": one(
            "ledger",
            "SELECT accepted, count(*) FROM completion_attempts GROUP BY 1 ORDER BY 1",
        ),
        "completion_calls": one("ledger", "SELECT count(*) FROM completions"),
        "operations_by_state": one(
            "ledger", "SELECT state, count(*) FROM operations GROUP BY 1 ORDER BY 1"
        ),
        "stale_rejections": one("ledger", "SELECT count(*) FROM stale_rejections"),
        "reconciliation_decisions": one("ledger", "SELECT count(*) FROM reconciliations"),
    }


def run(
    selected: list[str],
    keep: bool,
    app_image: str,
    suite: str = "baseline",
    group: str | None = None,
) -> int:
    global APP_IMAGE
    APP_IMAGE = app_image
    image_ids = verify_images(app_image)  # before creating anything
    scenarios = SUITES[suite]
    run_id = "r" + datetime.now(UTC).strftime("%m%d%H%M") + uuid.uuid4().hex[:4]
    # Baseline evidence stays where it was; settlement runs are kept apart.
    out = ROOT / "evidence" / run_id if suite == "baseline" else ROOT / "evidence" / suite / run_id
    if group:  # e.g. candidate runs: evidence/<group>/<suite>/<run-id>
        out = ROOT / "evidence" / group / suite / run_id
    env = Env(run_id, out)
    # Fail closed before creating anything: no existing resources, names or evidence.
    preflight(run_id, planned_names(env))
    out.mkdir(parents=True)
    results: dict[str, Any] = {}
    failures = 0
    cleanup: dict[str, Any] = {"skipped": "--keep"} if keep else {}
    summary: dict[str, Any] = {}
    # Tags are mutable; record the exact local image IDs the run used.
    app_image_id = image_ids["app"]
    counts: dict[str, Any] = {}
    sampler = Sampler(env)
    try:
        env.note("up_begin", run_id=run_id, app_image=app_image, suite=suite)
        env.up()
        capture_start(env)
        sampler.start()
        for name in selected:
            env.note("scenario_begin", scenario=name)
            started = time.time()
            try:
                result = scenarios[name](env, name)
            except Exception as error:  # noqa: BLE001 - preserve failed runs as evidence
                result = {"error": f"{type(error).__name__}: {error}", "checks": {"ran": False}}
            result["seconds"] = round(time.time() - started, 1)
            result["passed"] = all(result["checks"].values())
            failures += not result["passed"]
            results[name] = result
            (out / f"{name}.json").write_text(json.dumps(result, indent=2, default=str))
            env.note(
                "scenario_end",
                scenario=name,
                passed=result["passed"],
                failed_checks=[k for k, v in result["checks"].items() if not v],
            )
        for pod in env.pods:
            if env.worker_id(pod) not in env.captures:
                env.captures[env.worker_id(pod)] = capture_read(env, f"{pod}-cap")
        for c in ("placement", "scheduler", "target"):
            env.captures[c] = capture_read(env, f"{env.n(c)}-cap")
        counts = final_counts(env)
        report = {"internal_subnet": env.subnet, "captures": env.captures}
        (out / "capture.json").write_text(json.dumps(report, indent=2))
    finally:
        sampler.halt.set()
        try:
            resources = {
                "sample_every_seconds": sampler.every,
                "samples": sampler.samples,
                "sample_errors": sampler.errors,
                **(db_observations(env) if env.pods else {}),
            }
            (out / "resources.json").write_text(json.dumps(resources, indent=2))
            for pod in env.pods:
                log = out / "logs" / f"{P}-{env.worker_id(pod)}-app.log"
                if env.worker_id(pod) not in env.captures or not log.exists():
                    env.save_logs(pod)
            for c in ("target", "placement", "scheduler", "statedb", "targetdb"):
                logs = logs_of(env.n(c))
                (out / "logs").mkdir(exist_ok=True)
                (out / "logs" / f"{c}.log").write_text(sanitize(logs))
        finally:
            if not keep:
                cleanup = down(run_id)
            summary = {
                "run_id": run_id,
                "suite": suite,
                "app_image": app_image,
                "app_image_id": app_image_id,
                "daprd_image": IMAGES["daprd"],
                "daprd_image_id": image_ids["daprd"],
                "expected_ids": EXPECT,
                "final_counts": counts,
                "reconciler_passes": env.passes,
                "finished": now(),
                "scenarios": {
                    k: {
                        "passed": v["passed"],
                        "seconds": v["seconds"],
                        "failed_checks": [c for c, ok in v["checks"].items() if not ok],
                    }
                    for k, v in results.items()
                },
                "failures": failures,
                "harness_problems": PROBLEMS,
                "cleanup": cleanup,
            }
            (out / "summary.json").write_text(json.dumps(summary, indent=2))
            (out / "timeline.json").write_text(json.dumps(env.timeline, indent=2, default=str))
    print(json.dumps(summary, indent=2))
    if not keep and not cleanup.get("ok"):
        return 3
    return 1 if failures else 0


def _image_id(value: str) -> str:
    return value.removeprefix("sha256:")


def _interrupted(signum: int, _frame: object) -> None:
    raise KeyboardInterrupt(f"signal {signum}")


def main() -> int:
    # Turn termination signals into an exception so run() reaches its cleanup block.
    signal.signal(signal.SIGTERM, _interrupted)
    signal.signal(signal.SIGINT, _interrupted)
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["stage", "run", "inventory", "down"])
    parser.add_argument("--suite", choices=list(SUITES), default="baseline")
    parser.add_argument("--only", nargs="*", choices=sorted({*SCENARIOS, *SETTLEMENT, *TAKEOVER}))
    parser.add_argument("--keep", action="store_true")
    parser.add_argument("--run-id", help="required for inventory and down")
    parser.add_argument("--app-image", default=APP_IMAGE)
    parser.add_argument("--daprd-image", help="override the daprd image (local, --pull=never)")
    parser.add_argument("--expect-app-id", help="fail closed unless the app image has this ID")
    parser.add_argument("--expect-daprd-id", help="fail closed unless daprd has this ID")
    parser.add_argument("--expect-runtime-version", help="checked by runtime-identity")
    parser.add_argument("--group", help="evidence/<group>/<suite>/<run-id> (non-baseline)")
    args = parser.parse_args()
    if args.daprd_image:
        IMAGES["daprd"] = args.daprd_image
    for role, value in (
        ("app", args.expect_app_id),
        ("daprd", args.expect_daprd_id),
        ("runtime_version", args.expect_runtime_version),
    ):
        if value:
            EXPECT[role] = value if role == "runtime_version" else _image_id(value)
    if args.command == "stage":
        stage()
        return 0
    if args.command in ("inventory", "down"):
        if not args.run_id:
            parser.error(f"{args.command} requires --run-id; there is no all-runs cleanup")
        if args.command == "inventory":
            found = inventory(args.run_id)
            print(json.dumps({k: [vars(r) for r in v] for k, v in found.items()}, indent=2))
            return 0
        return 0 if down(args.run_id)["ok"] else 3
    try:
        chosen = SUITES[args.suite]
        unknown = [n for n in args.only or [] if n not in chosen]
        if unknown:
            parser.error(f"not in suite {args.suite}: {unknown}")
        if args.group and args.suite == "baseline":
            parser.error("--group applies to non-baseline suites")
        return run(args.only or list(chosen), args.keep, args.app_image, args.suite, args.group)
    except KeyboardInterrupt as stop:
        print(json.dumps({"interrupted": str(stop)}), flush=True)
        return 130


if __name__ == "__main__":
    sys.exit(main())
