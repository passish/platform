"""Host harness for the isolated V002 Dapr Workflow prototype.

Requires only Podman and the Python standard library on the host. All runtime containers
join one ``--internal`` network (no gateway), are created with ``--pull=never`` and carry
the ``v002dapr.run=<run-id>`` label plus a ``v002dapr-<run-id>-`` name. Cleanup is scoped
to that one run (see ``resources.py``): resources of other runs, or anything else on the
host, are never listed for removal. A run refuses to start if its names already exist.

Usage:
  python3 harness/run.py stage
  python3 harness/run.py run [--keep] [--only NAME...] [--app-image IMAGE]
  python3 harness/run.py inventory --run-id RUN_ID     # read-only
  python3 harness/run.py down --run-id RUN_ID          # explicit, one run only
"""

import argparse
import json
import signal
import socket
import subprocess
import sys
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
    def app(self) -> str:
        return f"{self.pods[-1]}-app"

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
        pod = pod or self.pods[-1]
        self.save_logs(pod)
        self.captures[self.worker_id(pod)] = capture_read(self, f"{pod}-cap")
        if not pod.startswith(name_prefix(self.run_id)):
            raise ResourceError(f"refusing to kill {pod!r}: not owned by run {self.run_id}")
        podman("pod", "kill", "--signal", "KILL", pod)
        podman("pod", "rm", "-f", "-t", "0", pod)
        self.note("worker_killed", pod=self.worker_id(pod), signal="SIGKILL")

    def save_logs(self, pod: str) -> None:
        for part in ("app", "daprd"):
            logs = logs_of(f"{pod}-{part}")
            (self.out / "logs").mkdir(exist_ok=True)
            name = f"{P}-{self.worker_id(pod)}-{part}.log"  # same file names as before
            (self.out / "logs" / name).write_text(sanitize(logs))

    # --- data access ---------------------------------------------------------------
    def sql(self, db: str, query: str) -> list[list[str]]:
        container, name = (
            (self.n("statedb"), "passish") if db == "ledger" else (self.n("targetdb"), "target")
        )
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
                f"SELECT count(*) FROM chaos_fired WHERE mission_id='{mission}'"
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
                f"SELECT point, worker FROM chaos_fired WHERE mission_id='{mission}' ORDER BY id",
            ),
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
        "product": product,
        "payload": PAYLOAD[product],
        "max_attempts": 3,
        **extra,
    }


def schedule(env: Env, s: dict[str, Any]) -> dict[str, Any]:
    return env.ctl("schedule", "--spec", json.dumps(s))


def chaos(env: Env, s: dict[str, Any], point: str) -> None:
    env.sql("ledger", f"INSERT INTO chaos VALUES ('{s['mission_id']}', '{point}', 1, NULL)")


def fault(env: Env, product: str, kind: str, remaining: int) -> None:
    env.sql(
        "target",
        f"INSERT INTO faults VALUES ('{product}', '{kind}', {remaining})"
        " ON CONFLICT (product, kind) DO UPDATE SET remaining = EXCLUDED.remaining",
    )


def finish(env: Env, s: dict[str, Any], timeout: float = 120) -> dict[str, Any]:
    status = env.wait_status(s["mission_id"], {"COMPLETED", "FAILED", "TERMINATED"}, timeout)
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


def negative_control_blind_retry(env: Env, name: str) -> dict[str, Any]:
    """Measurement control: an engine-style blind retry without lookup must be visible."""
    s = spec(env, name, "shop")
    code = (
        "from target_client import TargetClient\n"
        "import sys,json\n"
        "c=TargetClient('http://v002dapr-target:8080','naive')\n"
        "r=[c.submit('shop',sys.argv[1],json.loads(sys.argv[2])).outcome for _ in range(2)]\n"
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
        s["operation_key"],
        json.dumps(s["payload"]),
    )
    obs = {
        "naive_submit_outcomes": json.loads(out),
        **env.observe(s["mission_id"], s["operation_key"]),
    }
    checks = {
        "target_counted_both_submissions": obs["target_submissions"] == 2,
        "target_shows_duplicate_effect": obs["target_effects"] == 2,
    }
    return {"observations": obs, "checks": checks}


SCENARIOS: dict[str, Callable[[Env, str], dict[str, Any]]] = {
    "egress-probe": egress_probe,
    "negative-control-blind-retry": negative_control_blind_retry,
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

    outside = read(f"'not net {env.subnet} and not net 127.0.0.0/8 and ip'")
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
        "ipv4_packets_outside_internal_subnet": outside[:50],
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


def run(selected: list[str], keep: bool, app_image: str) -> int:
    global APP_IMAGE
    APP_IMAGE = app_image
    run_id = "r" + datetime.now(UTC).strftime("%m%d%H%M") + uuid.uuid4().hex[:4]
    out = ROOT / "evidence" / run_id
    env = Env(run_id, out)
    # Fail closed before creating anything: no existing resources, names or evidence.
    preflight(run_id, planned_names(env))
    out.mkdir(parents=True)
    results: dict[str, Any] = {}
    failures = 0
    cleanup: dict[str, Any] = {"skipped": "--keep"} if keep else {}
    summary: dict[str, Any] = {}
    try:
        env.note("up_begin", run_id=run_id, app_image=app_image)
        env.up()
        capture_start(env)
        for name in selected:
            env.note("scenario_begin", scenario=name)
            started = time.time()
            try:
                result = SCENARIOS[name](env, name)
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
        report = {"internal_subnet": env.subnet, "captures": env.captures}
        (out / "capture.json").write_text(json.dumps(report, indent=2))
    finally:
        try:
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
                "app_image": app_image,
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


def _interrupted(signum: int, _frame: object) -> None:
    raise KeyboardInterrupt(f"signal {signum}")


def main() -> int:
    # Turn termination signals into an exception so run() reaches its cleanup block.
    signal.signal(signal.SIGTERM, _interrupted)
    signal.signal(signal.SIGINT, _interrupted)
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["stage", "run", "inventory", "down"])
    parser.add_argument("--only", nargs="*", choices=list(SCENARIOS))
    parser.add_argument("--keep", action="store_true")
    parser.add_argument("--run-id", help="required for inventory and down")
    parser.add_argument("--app-image", default=APP_IMAGE)
    args = parser.parse_args()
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
        return run(args.only or list(SCENARIOS), args.keep, args.app_image)
    except KeyboardInterrupt as stop:
        print(json.dumps({"interrupted": str(stop)}), flush=True)
        return 130


if __name__ == "__main__":
    sys.exit(main())
