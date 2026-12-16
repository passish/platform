"""Acceptance driver: gates, staging, one case at a time on the frozen host, evaluation.

    python -m p03acceptance.driver control    --cases FILE --sha256 HEX --run-dir DIR \\
        --config ../p03-agent/configs/scripted.json [--repeats 1] [--ack-delay /checkout=1.5]
    python -m p03acceptance.driver acceptance --commitment commitments/reviewed-1.json \\
        --cases FILE --approval approvals/execution-1.json --approved-run paired-ab \\
        --ledger DIR --run-dir DIR --driver playwright --model-base-url URL \\
        --model-dir DIR --server-pid PID --config ...

The driver process is the host. It runs the frozen ``host.run_case`` unchanged and never
opens the case set, the evaluator plan, the fixtures or the target records. Three
processes keep those apart: the stager before the cases, the target process during each
case, and the evaluator after all of them.

For the duration of a run it substitutes two bindings in its own process. It does not
edit any file:

- ``host.TargetProcess`` → ``FreshTargetProcess``, which starts the acceptance target
  process. ``CaseSpec.variant`` carries the opaque fixture reference.
- ``host.sandbox_profile`` → ``boundary.profile_factory(frozen, deny_write)``, the frozen
  read profile with writes denied outside the candidate's own workspace.

Gates, all checked before any target, browser or candidate starts:

- **Host side** (``preflight``):
    - the frozen manifest, with no drift in the bound files;
    - no change against the frozen commit in the frozen trees;
    - in acceptance mode, an approved and unexecuted commitment bound to this freeze, an
      execution approval for the same digest and freeze that names this run, its exact
      configurations, repeats, run cap, driver and model files, and no ledger entry for
      that run (no reruns);
    - with a model strategy: a loopback model URL, a live server process and model files
      whose digests equal the #85 evidence;
    - with the Playwright driver: a browser directory outside the repository;
    - resources: normal memory pressure, at least 20 GiB free, no conflicting workload;
    - a candidate interpreter and a new run directory outside the repository;
    - the boundary probe under the exact profile: every forbidden read, write and
      connection denied; the model port and the candidate's imports allowed.
- **Evaluator side** (``stage.py``): digest, schema for the mode, store location and
  ``withheld_gaps``.

During the run the monitor samples resources. A breach, a lost model server, a host error
or a stop signal ends the run before the next case. Nothing is retried; the remaining
scheduled runs are recorded as nonruns, and the evaluator still scores what ran. A stop
or breach during the last case, in the final reading or at monitor shutdown sets
``stop_reason`` too. The result is ``complete`` only with every run done and no stop, and
the exit status (``exit_code``) reports run integrity apart from the evaluator's status.
"""

import argparse
import hashlib
import json
import os
import platform
import shutil
import signal
import socket
import subprocess
import sys
import sysconfig
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import boundary, freeze, monitor
from .fixtures import REPO

AGENT = REPO / "experiments/p03-agent"
if str(AGENT) not in sys.path:
    sys.path.insert(0, str(AGENT))

from p03agent import host, paths, trial  # noqa: E402
from p03browser.httpdriver import HttpSession  # noqa: E402

PACKAGE = Path(__file__).resolve().parent
EXPERIMENT = PACKAGE.parent
MANIFEST = EXPERIMENT / "freeze/manifest-4fdb062.json"
FROZEN_TREES = (
    "experiments/p03-agent",
    "experiments/p03-browser",
    "experiments/p03-runner",
    "experiments/p03-observability",
    "evaluation/p03",
)
APPROVAL_SCHEMA = "p03-acceptance-execution-approval/1"
MODEL_EVIDENCE = AGENT / "evidence/preflight-20261216.json"
DRIVERS = ("http", "playwright")


@dataclass
class Request:
    mode: str
    cases: Path
    sha256: str
    run_dir: Path
    configs: list[Path]
    repeats: int = 3
    driver: str = "http"
    timeout_ms: int = 5000
    commitment: dict[str, Any] | None = None
    approval: dict[str, Any] | None = None
    ack_delays: dict[str, float] = field(default_factory=dict)
    approved_run: str | None = None
    ledger: Path | None = None
    model_base_url: str | None = None
    model_dir: Path | None = None
    server_pid: int | None = None
    monitor_read: Callable[[], dict[str, Any]] | None = None  # Tests substitute readings.
    monitor_interval: float = 10.0

    def model_port(self) -> int | None:
        if not self.model_base_url:
            return None
        try:
            return int(self.model_base_url.rsplit(":", 1)[1].split("/")[0])
        except (IndexError, ValueError):
            return None


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 24), b""):
            h.update(block)
    return h.hexdigest()


def model_digests(model_dir: Path) -> dict[str, str]:
    return {p.name: sha256_file(p) for p in sorted(model_dir.iterdir()) if p.is_file()}


def pid_alive(pid: int | None) -> bool:
    if pid is None:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def model_problems(request: Request, expected: dict[str, str]) -> list[str]:
    """Inference gates: loopback URL, live server, exact #85 weights (read only here)."""
    problems = []
    url = request.model_base_url or ""
    if not url.startswith("http://127.0.0.1:") or request.model_port() is None:
        problems.append("model_url_not_loopback")
    if not pid_alive(request.server_pid):
        problems.append("model_server_not_running")
    model_dir = request.model_dir
    if model_dir is None or not model_dir.is_dir():
        return [*problems, "model_dir_missing"]
    if model_dir.resolve().is_relative_to(REPO.resolve()):
        problems.append("model_dir_inside_repository")
    if model_digests(model_dir) != expected:
        problems.append("model_files_differ_from_85")
    return problems


def driver_problems(request: Request) -> list[str]:
    if request.driver not in DRIVERS:
        return ["driver_unknown"]
    if request.driver == "http":
        return []
    staged = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if not staged or not Path(staged).is_dir():
        return ["browser_not_staged"]
    if Path(staged).resolve().is_relative_to(REPO.resolve()):
        return ["browser_inside_repository"]
    return []


def ledger_entry(request: Request) -> Path | None:
    if request.ledger is None or request.approval is None or not request.approved_run:
        return None
    digest = hashlib.sha256(
        json.dumps(request.approval, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return request.ledger / f"{digest[:16]}-{request.approved_run}.json"


def frozen_tree_problems(commit: str) -> list[str]:
    done = subprocess.run(  # noqa: S603
        ["git", "status", "--porcelain", "--untracked-files=all", "--", *FROZEN_TREES],
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    changed = [line for line in done.stdout.splitlines() if "__pycache__" not in line]
    diff = subprocess.run(  # noqa: S603
        ["git", "diff", "--name-only", commit, "--", *FROZEN_TREES],
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    problems = [f"frozen_tree_changed:{line[3:]}" for line in changed]
    if diff.returncode != 0:
        problems.append("frozen_commit_unavailable")
    problems += [f"frozen_tree_differs:{name}" for name in diff.stdout.split()]
    return problems


def approval_problems(
    request: Request, strategies: set[str], manifest: dict[str, Any]
) -> list[str]:
    if request.mode == "control":
        return []  # Synthetic-control provenance is enforced by the stager.
    if request.mode != "acceptance":
        return ["mode"]
    problems = []
    commitment = request.commitment or {}
    if commitment.get("case_set_sha256") != request.sha256:
        problems.append("commitment_digest")
    if not str(commitment.get("state", "")).startswith("approved"):
        problems.append("commitment_not_approved")
    if commitment.get("executed") is not False:
        problems.append("commitment_already_executed")
    if commitment.get("frozen_manifest_sha256") != manifest["manifest_sha256"]:
        problems.append("commitment_manifest")
    approval = request.approval
    if approval is None:
        return [*problems, "execution_not_approved"]
    if approval.get("schema") != APPROVAL_SCHEMA:
        problems.append("approval_schema")
    if approval.get("case_set_sha256") != request.sha256:
        problems.append("approval_digest")
    if not strategies <= set(approval.get("strategies", [])):
        problems.append("strategy_not_approved")
    if request.driver not in approval.get("drivers", []):
        problems.append("driver_not_approved")
    if approval.get("frozen_manifest_sha256") != manifest["manifest_sha256"]:
        problems.append("approval_manifest")
    runs = {r.get("id"): r for r in approval.get("runs", []) if isinstance(r, dict)}
    approved = runs.get(request.approved_run)
    configs = sorted(c.stem for c in request.configs)
    if approved is None:
        problems.append("run_not_approved")
    else:
        if sorted(approved.get("configurations", [])) != configs:
            problems.append("run_configurations")
        if approved.get("repeats") != request.repeats:
            problems.append("run_repeats")
        total = int(commitment.get("cases", 0)) * request.repeats * len(configs)
        if total > int(approved.get("max_runs", 0)):
            problems.append("run_cap")
        if bool(approved.get("inference")) != bool(strategies - {"scripted"}):
            problems.append("run_inference")
    entry = ledger_entry(request)
    if entry is None:
        problems.append("ledger_missing")
    else:
        if entry.parent.resolve().is_relative_to(REPO.resolve()):
            problems.append("ledger_inside_repository")
        if entry.exists():
            problems.append("run_already_executed")
    if strategies - {"scripted"}:
        model = approval.get("model", {})
        if model.get("files_sha256") != json.loads(MODEL_EVIDENCE.read_text()).get(
            "model_files_sha256"
        ):
            problems.append("approval_model")
    return problems


def probe_targets(request: Request) -> tuple[dict[str, Any], list[Path], list[Path]]:
    run = request.run_dir
    deny = [REPO, request.cases.parent, run]  # The whole run directory, root included.
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        closed = s.getsockname()[1]
    prefix = Path(sys.base_prefix).resolve()
    stdlib = Path(sysconfig.get_paths(vars={"base": str(prefix)})["stdlib"]).resolve()
    purelib = Path(sysconfig.get_paths(vars={"base": str(prefix)})["purelib"]).resolve()
    targets = {
        "read_files": [str(REPO / "README.md"), str(request.cases)],
        "list_dirs": [str(request.cases.parent), str(run)],
        "write_dirs": [
            str(REPO),
            str(request.cases.parent),
            str(run),
            str(Path.home()),
            str(Path(tempfile.gettempdir()).resolve()),
            *[str(p) for p in (prefix, stdlib, purelib) if p.is_dir()],
        ],
        "closed_port": closed,
    }
    if sys.prefix != sys.base_prefix:  # The candidate's own environment is not writable.
        targets["write_dirs"].append(str(Path(sys.prefix).absolute()))
    if request.model_port() is not None:
        targets["model_port"] = request.model_port()
        targets["imports"] = ["pydantic_ai"]
    return targets, deny, deny


def expected_allowed(request: Request) -> tuple[str, ...]:
    if request.model_port() is None:
        return ("write_own_workspace",)
    return ("write_own_workspace", "connect_model_port", "import_pydantic_ai")


def read_monitor(request: Request) -> Callable[[], dict[str, Any]]:
    if request.monitor_read is not None:
        return request.monitor_read
    watch = [request.run_dir.resolve().parent, Path.home(), Path(tempfile.gettempdir())]
    own = {os.getpid()} | ({request.server_pid} if request.server_pid else set())
    return lambda: monitor.snapshot(watch, own)


def preflight(request: Request, *, frozen_profile: Any = None) -> list[str]:  # noqa: ANN401
    """Host-side gates. ``frozen_profile`` lets a test substitute a faulty profile."""
    manifest = json.loads(MANIFEST.read_text())
    problems = [f"freeze:{p}" for p in freeze.manifest_problems(manifest, tree=True)]
    problems += frozen_tree_problems(manifest["commit"])
    configs = [trial.load_config(p) for p in request.configs]
    for config in configs:
        frozen = manifest["configurations"].get(config["id"])
        if frozen is None or frozen["sha256"] != config["sha256"]:
            problems.append(f"configuration_not_frozen:{config['id']}")
    strategies = {c["strategy"] for c in configs}
    if strategies - {"scripted"}:
        expected = json.loads(MODEL_EVIDENCE.read_text())["model_files_sha256"]
        problems += model_problems(request, expected)
    elif request.model_base_url:
        problems.append("model_url_without_model_strategy")
    problems += approval_problems(request, strategies, manifest)
    problems += driver_problems(request)
    try:
        problems += monitor.problems(read_monitor(request)())
    except Exception as error:  # noqa: BLE001 - no reading, no start.
        problems.append(f"monitor_error:{type(error).__name__}")
    if request.mode == "acceptance" and request.ack_delays:
        problems.append("ack_delays_are_control_only")
    python, python_problems = boundary.candidate_python(REPO)
    problems += python_problems
    run = request.run_dir.resolve()
    if run.exists():
        problems.append("run_dir_exists")
    if run.is_relative_to(REPO.resolve()):
        problems.append("run_dir_inside_repository")
    if not run.parent.is_dir():
        problems.append("run_dir_parent_missing")
    if not problems:
        run.mkdir(mode=0o700)
        try:
            targets, deny_read, deny_write = probe_targets(request)
            profile = boundary.profile_factory(frozen_profile or host.sandbox_profile, deny_write)
            problems += boundary.probe(
                profile(deny_read, request.model_port()),
                python,
                targets,
                expected_allowed(request),
            )
        finally:
            if problems:
                run.rmdir()
    return problems


class FreshTargetProcess(host.TargetProcess):
    """``targetproc.py`` replaced by the acceptance target process; same line protocol."""

    python_override: str = ""

    def __init__(self, python: str, records_dir: Path, stderr: Any) -> None:  # noqa: ANN401
        env = {"PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1", "DO_NOT_TRACK": "1"}
        argv = [
            self.python_override or python,
            "-I",
            "-S",  # No site processing: no .pth file can run code in the target process.
            str(PACKAGE / "targetproc.py"),
            str(paths.BROWSER),
            str(EXPERIMENT),
            str(records_dir),
            str(records_dir.parent / "fixtures"),
        ]
        self.child = host.LineProcess(argv, records_dir, env, stderr)


@contextmanager
def substituted(deny_write: list[Path]) -> Iterator[None]:
    saved = host.TargetProcess, host.sandbox_profile
    host.TargetProcess = FreshTargetProcess
    host.sandbox_profile = boundary.profile_factory(saved[1], deny_write)
    try:
        yield
    finally:
        host.TargetProcess, host.sandbox_profile = saved


def subprocess_env() -> dict[str, str]:
    # TMPDIR is the host's: candidate workspaces are created there, so the stager's
    # location and withheld checks must test against the same directory.
    return {
        "PATH": "/usr/bin:/bin",
        "PYTHONDONTWRITEBYTECODE": "1",
        "TMPDIR": tempfile.gettempdir(),
    }


def session_factory(driver: str) -> Any:  # noqa: ANN401
    if driver == "playwright":
        from p03browser.browser import Session  # noqa: PLC0415 - needs the isolated env.

        return Session
    return HttpSession


def package_version(name: str) -> str | None:
    from importlib.metadata import PackageNotFoundError, version  # noqa: PLC0415

    try:
        return version(name)
    except PackageNotFoundError:
        return None


class Stop:
    """Set by SIGTERM or SIGINT; checked before every case."""

    def __init__(self) -> None:
        self.reason = ""

    def __call__(self, signum: int, frame: object) -> None:
        del frame
        self.reason = f"signal:{signal.Signals(signum).name}"


@contextmanager
def run_tmp() -> Iterator[Path]:
    """A run-owned temporary root for candidate workspaces and browser profiles."""
    root = Path(tempfile.mkdtemp(prefix="p03-acceptance-tmp-")).resolve()
    saved = os.environ.get("TMPDIR"), tempfile.tempdir
    os.environ["TMPDIR"] = str(root)
    tempfile.tempdir = None
    try:
        yield root
    finally:
        if saved[0] is None:
            os.environ.pop("TMPDIR", None)
        else:
            os.environ["TMPDIR"] = saved[0]
        tempfile.tempdir = saved[1]


def run(request: Request) -> dict[str, Any]:
    """Preflight, stage, every case, evaluate. Returns a summary without private values."""
    with run_tmp() as tmp:
        try:
            result = _run(request, tmp)
        finally:  # Also on an exception: nothing of the run stays in the shared tmp.
            leftovers = sorted(p.name.split("-")[0] for p in tmp.iterdir())
            shutil.rmtree(tmp, ignore_errors=True)
    result["temporary_leftovers"] = leftovers
    run_dir = request.run_dir.resolve()
    if result.get("executed") and run_dir.is_dir():
        (run_dir / "driver.json").write_text(json.dumps(result, indent=1) + "\n")
    return result


def _run(request: Request, tmp: Path) -> dict[str, Any]:
    problems = preflight(request)
    if problems:
        return {"executed": False, "problems": problems}
    run_dir = request.run_dir.resolve()
    configs = [trial.load_config(p) for p in request.configs]
    port = request.model_port()
    for config in configs:
        if config.get("model") and request.model_base_url:
            config["model"] = {**config["model"], "base_url": request.model_base_url}
    python, _ = boundary.candidate_python(REPO)
    env = subprocess_env() | {"P03_REPEATS": str(request.repeats)}
    stage = subprocess.run(  # noqa: S603
        [
            sys.executable,
            "-I",
            str(PACKAGE / "stage.py"),
            request.mode,
            str(request.cases),
            request.sha256,
            str(run_dir),
            *[c["id"] for c in configs],
        ],
        capture_output=True,
        text=True,
        timeout=120,
        env=env,
        check=False,
    )
    if stage.returncode != 0:
        try:
            staged = json.loads(stage.stdout)["problems"]
        except (ValueError, KeyError):
            staged = [f"stage_failed:{stage.returncode}"]
        shutil.rmtree(run_dir, ignore_errors=True)  # Created by preflight, holds nothing else.
        return {"executed": False, "problems": staged}
    entry = ledger_entry(request) if request.mode == "acceptance" else None
    if entry is not None:  # Written once, before the first case: the run cannot be repeated.
        entry.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with os.fdopen(os.open(entry, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
            json.dump({"run_dir": str(run_dir), "started_unix": round(time.time())}, f)
    schedule = sorted(
        json.loads((run_dir / "host/schedule.json").read_text()), key=lambda r: r["order"]
    )
    by_config = {c["id"]: c for c in configs}
    _, deny_read, deny_write = probe_targets(request)
    factory = session_factory(request.driver)
    watchdog = monitor.Watchdog(read_monitor(request), request.monitor_interval)
    stop = Stop()
    saved = signal.signal(signal.SIGTERM, stop), signal.signal(signal.SIGINT, stop)
    summaries: list[dict[str, Any]] = []
    stop_reason = ""
    browser_version = None
    blocked = 0
    started = time.time()
    try:
        with substituted(deny_write), watchdog:
            for item in schedule:
                found = stop.reason or ",".join(watchdog.breach or watchdog.check())
                if not found and port is not None and not pid_alive(request.server_pid):
                    found = "model_server_gone"
                if found:
                    stop_reason = found
                    break
                spec = host.CaseSpec(
                    run_id=item["run_id"],
                    case_id=item["case_id"],
                    product=host.Product(item["product"]),
                    variant=item["fixture_ref"],
                    attempt=item["attempt"],
                    target_id="tgt-" + hashlib.sha256(item["case_id"].encode()).hexdigest()[:8],
                    seed_base=item["seed_base"],
                    ack_delays=dict(request.ack_delays),
                )
                config = by_config[item["configuration"]]
                try:
                    with factory(timeout_ms=request.timeout_ms) as session:
                        browser_version = getattr(session, "version", None)
                        record = host.run_case(
                            spec,
                            config,
                            session,
                            python,
                            run_dir / "host",
                            run_dir / "evaluator" / "records",
                            deny_read,
                            port if config["strategy"] != "scripted" else None,
                            True,
                        )
                        blocked += len(getattr(session, "blocked", []))
                except Exception as error:  # noqa: BLE001 - stop; never retry or fall back.
                    stop_reason = f"host_error:{type(error).__name__}"
                    summaries.append({"run_id": item["run_id"], "host_error": stop_reason})
                    break
                summaries.append(
                    {
                        "run_id": item["run_id"],
                        "configuration": item["configuration"],
                        "runner_stop": record["outcome"]["status"],
                        "proposer_stop": record["proposer"]["stop_reason"],
                        "contract_check": record["contract_check"],
                        "raw_values_exported": record["telemetry"].get("raw_values_exported"),
                        "wall_ms": record["wall_ms"],
                    }
                )
                print(json.dumps({"done": len(summaries), "of": len(schedule)}), flush=True)
            if not stop_reason:
                watchdog.check()  # Final reading after the last case.
    finally:
        signal.signal(signal.SIGTERM, saved[0])
        signal.signal(signal.SIGINT, saved[1])
    if not stop_reason:
        # A signal or a breach during the last case, in the final reading or in the
        # monitor's shutdown leaves no nonrun, but the run is still not clean.
        stop_reason = stop.reason or ",".join(watchdog.breach)
    ran = {s["run_id"] for s in summaries if "host_error" not in s}
    complete = not stop_reason and len(ran) == len(schedule)
    nonruns = [
        {"run_id": r["run_id"], "configuration": r["configuration"], "reason": stop_reason}
        for r in schedule
        if r["run_id"] not in ran
    ]
    (run_dir / "host" / "nonruns.json").write_text(json.dumps(nonruns, indent=1) + "\n")
    evaluator = subprocess.run(  # noqa: S603
        [
            sys.executable,
            "-I",
            str(PACKAGE / "evaluator.py"),
            str(run_dir),
            str(request.cases),
            request.sha256,
            request.mode,
        ],
        capture_output=True,
        text=True,
        timeout=600,
        env=subprocess_env(),
        check=False,
    )
    readings = watchdog.readings
    (run_dir / "host" / "monitor.json").write_text(json.dumps(readings, indent=1) + "\n")
    if entry is not None:
        entry.write_text(
            json.dumps(
                {
                    "run_dir": str(run_dir),
                    "started_unix": round(started),
                    "finished_unix": round(time.time()),
                    "ran": len(ran),
                    "nonruns": len(nonruns),
                    "stop_reason": stop_reason,
                    "complete": complete,
                }
            )
        )
    return {
        "executed": True,
        "mode": request.mode,
        "approved_run": request.approved_run,
        "scheduled": len(schedule),
        "runs": summaries,
        "nonruns": len(nonruns),
        "stop_reason": stop_reason,
        "complete": complete,
        "duration_s": round(time.time() - started, 1),
        "environment": {
            "python": platform.python_version(),
            "platform": f"{platform.system()}-{platform.machine()}",
            "driver": request.driver,
            "browser": browser_version,
            "playwright": package_version("playwright"),
            "pydantic_ai_slim": package_version("pydantic-ai-slim"),
            "openai": package_version("openai"),
            "model_port_used": port is not None,
        },
        "bounds": {
            "max_actions": host.MAX_ACTIONS,
            "max_elapsed_ms": host.MAX_ELAPSED_MS,
            "timeout_ms": request.timeout_ms,
        },
        "requests_aborted_by_context_route": blocked if request.driver == "playwright" else None,
        "monitor": monitor_summary(readings, watchdog.breach),
        "evaluator_exit": evaluator.returncode,
        "evaluator_stderr_tail": evaluator.stderr[-400:] if evaluator.returncode else "",
    }


def monitor_summary(readings: list[dict[str, Any]], breach: list[str]) -> dict[str, Any]:
    """Summary over validated metrics only; invalid or missing values are counted, never
    summarized. Disk is reported in exact bytes, with a truncated GiB for display."""
    valid = [monitor.validated(r)[0] for r in readings]
    pressures = [m["pressure_level"] for m in valid if "pressure_level" in m]
    disks = [v for m in valid for v in m.get("disk_free_bytes", {}).values()]
    loads = [m["load_average_1m"] for m in valid if "load_average_1m" in m]
    min_disk = min(disks, default=None)
    return {
        "readings": len(readings),
        "invalid_readings": sum(
            1
            for r in readings
            if any(
                str(p).startswith(("monitor_invalid", "monitor_unavailable"))
                for p in r.get("problems", monitor.validated(r)[1])
            )
        ),
        "max_pressure_level": max(pressures, default=None),
        "min_disk_free_bytes": min_disk,
        "min_disk_free_gib": monitor.gib(min_disk),
        "max_load_average_1m": max(loads, default=None),
        "errors": sum(1 for r in readings if "error" in r),
        "breach": breach,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["control", "acceptance"])
    parser.add_argument("--cases", type=Path, required=True)
    parser.add_argument("--sha256")
    parser.add_argument("--commitment", type=Path)
    parser.add_argument("--approval", type=Path)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--config", type=Path, action="append", required=True)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--driver", default="http")
    parser.add_argument("--ack-delay", action="append", default=[])
    parser.add_argument("--timeout-ms", type=int, default=5000)
    parser.add_argument("--approved-run")
    parser.add_argument("--ledger", type=Path)
    parser.add_argument("--model-base-url")
    parser.add_argument("--model-dir", type=Path)
    parser.add_argument("--server-pid", type=int)
    args = parser.parse_args(argv)
    commitment = json.loads(args.commitment.read_text()) if args.commitment else None
    sha = args.sha256 or (commitment or {}).get("case_set_sha256", "")
    request = Request(
        mode=args.mode,
        cases=args.cases.resolve(),
        sha256=sha,
        run_dir=args.run_dir,
        configs=args.config,
        repeats=args.repeats,
        driver=args.driver,
        commitment=commitment,
        approval=json.loads(args.approval.read_text()) if args.approval else None,
        timeout_ms=args.timeout_ms,
        ack_delays={k: float(v) for k, v in (d.split("=", 1) for d in args.ack_delay)},
        approved_run=args.approved_run,
        ledger=args.ledger.resolve() if args.ledger else None,
        model_base_url=args.model_base_url,
        model_dir=args.model_dir,
        server_pid=args.server_pid,
    )
    result = run(request)
    print(
        json.dumps(
            {k: v for k, v in result.items() if k not in ("runs", "environment", "bounds")}
            | {"runs": len(result.get("runs", []))}
        )
    )
    return exit_code(result)


def exit_code(result: dict[str, Any]) -> int:
    """Process status from run integrity only; business verdicts never change it.

    0: every scheduled run ran, no stop, no breach and the evaluator exited 0.
    1: the evaluator failed. 2: the run was incomplete or interrupted (a stop, a
    breach, a nonrun) and the evaluator succeeded. 3: nothing was executed (a gate).
    """
    if not result.get("executed"):
        return 3
    if result.get("evaluator_exit") != 0:
        return 1
    return 0 if result.get("complete") is True else 2


if __name__ == "__main__":
    os.umask(0o077)
    sys.exit(main())
