"""Real-Podman regression: harness teardown must preserve foreign resources.

Creates foreign fixtures (another run's label, the earlier harness's fixed names and
label key, and unlabelled look-alikes), then runs the harness normally and with SIGTERM
during a crash scenario. It checks that every fixture survives and that each run leaves
nothing of its own. Fixtures are removed afterwards by exact name. Evidence is written
to evidence/isolation-selftest-<timestamp>.json.

Usage: python3 harness/isolation_selftest.py
"""

import json
import re
import signal
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from resources import LABEL, inventory

ROOT = Path(__file__).resolve().parents[1]
HARNESS = [sys.executable, str(ROOT / "harness" / "run.py")]
APP_IMAGE = "localhost/v002dapr-app:dev"
FOREIGN_RUN = "r00000000f0f0"
SLEEP = ["python", "-c", "import time; time.sleep(3600)"]
FIXTURES = {
    # The earlier harness's fixed names and label key, as left by another session.
    "container:v002dapr-statedb": [
        "run",
        "-d",
        "--network",
        "none",
        "--name",
        "v002dapr-statedb",
        "--label",
        f"{LABEL}=legacy",
        APP_IMAGE,
        *SLEEP,
    ],
    "network:v002dapr-net": [
        "network",
        "create",
        "--internal",
        "--label",
        f"{LABEL}=legacy",
        "v002dapr-net",
    ],
    # Another run's scoped resources.
    f"container:v002dapr-{FOREIGN_RUN}-keep": [
        "run",
        "-d",
        "--network",
        "none",
        "--name",
        f"v002dapr-{FOREIGN_RUN}-keep",
        "--label",
        f"{LABEL}={FOREIGN_RUN}",
        APP_IMAGE,
        *SLEEP,
    ],
    f"volume:v002dapr-{FOREIGN_RUN}-scheduler-data": [
        "volume",
        "create",
        "--label",
        f"{LABEL}={FOREIGN_RUN}",
        f"v002dapr-{FOREIGN_RUN}-scheduler-data",
    ],
    f"pod:v002dapr-{FOREIGN_RUN}-w1": [
        "pod",
        "create",
        "--network",
        "none",
        "--name",
        f"v002dapr-{FOREIGN_RUN}-w1",
        "--infra-name",
        f"v002dapr-{FOREIGN_RUN}-w1-infra",
        "--label",
        f"{LABEL}={FOREIGN_RUN}",
    ],
    # An unlabelled look-alike.
    "volume:v002dapr-unlabelled-keep": ["volume", "create", "v002dapr-unlabelled-keep"],
}


def podman(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["podman", *args], capture_output=True, text=True, timeout=120)


def exists(key: str) -> bool:
    kind, name = key.split(":", 1)
    return podman([kind, "exists", name]).returncode == 0


def survivors() -> dict[str, bool]:
    return {key: exists(key) for key in FIXTURES}


def run_harness(only: list[str], interrupt_on: str | None) -> dict[str, Any]:
    proc = subprocess.Popen(
        [*HARNESS, "run", "--only", *only],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    assert proc.stdout is not None
    lines: list[str] = []
    run_id = None
    for line in proc.stdout:
        lines.append(line)
        if run_id is None and (m := re.search(r'"run_id": "(r\d{8}[0-9a-f]{4})"', line)):
            run_id = m[1]
        if interrupt_on and interrupt_on in line:
            time.sleep(0.5)
            proc.send_signal(signal.SIGTERM)
            interrupt_on = None
    code = proc.wait()
    cleanup = next((json.loads(x)["cleanup"] for x in lines if x.startswith('{"cleanup"')), None)
    left = inventory(run_id) if run_id else None
    return {
        "run_id": run_id,
        "exit_code": code,
        "cleanup_report": cleanup,
        "own_resources_after": None
        if left is None
        else {k: [f"{x.kind}:{x.name}" for x in v] for k, v in left.items()},
        "foreign_survived": survivors(),
    }


def main() -> int:
    if any(exists(key) for key in FIXTURES):
        print(json.dumps({"error": "fixture names already exist; refusing to run"}))
        return 2
    created: list[str] = []
    result: dict[str, Any] = {"started": datetime.now(UTC).isoformat(timespec="seconds")}
    try:
        for key, args in FIXTURES.items():
            proc = podman(args)
            if proc.returncode != 0:
                raise RuntimeError(f"fixture {key}: {proc.stderr.strip()[:200]}")
            created.append(key)
        result["fixtures_before"] = survivors()
        no_id = subprocess.run([*HARNESS, "down"], capture_output=True, text=True)
        result["down_without_run_id"] = {
            "exit_code": no_id.returncode,
            "stderr_tail": no_id.stderr.strip()[-120:],
        }
        result["normal"] = run_harness(["control-shop"], None)
        result["interrupted"] = run_harness(["crash-after-commit-shop"], '"chaos_fired"')
        checks = {
            "down_requires_run_id": no_id.returncode == 2,
            "normal_exit_0": result["normal"]["exit_code"] == 0,
            "interrupted_exit_nonzero": result["interrupted"]["exit_code"] != 0,
        }
        for phase in ("normal", "interrupted"):
            r = result[phase]
            checks[f"{phase}_cleanup_ok"] = bool(r["cleanup_report"] and r["cleanup_report"]["ok"])
            checks[f"{phase}_nothing_own_left"] = r["own_resources_after"] == {
                "owned": [],
                "suspicious": [],
            }
            checks[f"{phase}_all_foreign_survived"] = all(r["foreign_survived"].values())
        result["checks"] = checks
        result["passed"] = all(checks.values())
    finally:
        removal = {}
        for key in reversed(created):
            kind, name = key.split(":", 1)
            args = {
                "container": ["rm", "-f", "-t", "0", name],
                "pod": ["pod", "rm", "-f", name],
                "volume": ["volume", "rm", name],
                "network": ["network", "rm", name],
            }[kind]
            removal[key] = podman(args).returncode == 0 and not exists(key)
        result["fixture_removal"] = removal
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        out = ROOT / "evidence" / f"isolation-selftest-{stamp}.json"
        out.write_text(json.dumps(result, indent=2, default=str))
        print(json.dumps(result, indent=2, default=str))
    return 0 if result.get("passed") and all(removal.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
