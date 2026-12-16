"""Holdout driver: gates, staging, monitor and isolation around four arms.

    python -m p03holdout.driver control --cases FILE --sha256 HEX --run-dir DIR \\
        --config ../p03-agent/configs/scripted.json [--hosted-backend stub \\
        --hosted-config ../p03-codex/configs/codex-b.json] [--repeats 1] [--transport ...]
    python -m p03holdout.driver preflight --approval FILE --ledger DIR --run-dir DIR \\
        --driver playwright --model-base-url URL --model-dir DIR --server-pid PID \\
        --config ../p03-agent/configs/pydantic-ai-b.json --hosted-backend codex \\
        --hosted-config ../p03-codex/configs/codex-b.json --hosted-python PY
    python -m p03holdout.driver holdout --commitment FILE --approval FILE --ledger DIR \\
        --cases FILE --run-dir DIR --driver playwright --model-base-url URL --model-dir DIR \\
        --server-pid PID --config ../p03-agent/configs/pydantic-ai-b.json \\
        --hosted-backend codex --hosted-config ../p03-codex/configs/codex-b.json \\
        --hosted-python PY

Modes:

- ``control``: synthetic-control case sets, scripted or local configuration, offline stub
  providers and transport controls. No approval, no ledger.
- ``preflight``: the committed public control set (one public shop and one public booking
  case) once in all four arms: 8 runs, at most 40 hosted calls. Its own approval schema
  and its own ledger directory.
- ``holdout``: a reviewed fresh case set of exactly 10 cases, 3 repeats and 4 arms (120
  runs, 60 hosted), at most 600 hosted calls.

The driver process is the host. It never opens the case set, the evaluator plan, the
fixtures, the case vocabularies, the target records or the ledgers. Gates before any run:

- the holdout freeze (no drift in any bound file, setting or prior measurement);
- the bound configurations: ``pydantic-ai-b`` for the local arms in ``preflight`` and
  ``holdout`` (the scripted configuration only in ``control``), ``codex-b`` for the hosted
  arms; the stub providers only in ``control``, the Codex provider only in ``preflight``
  and ``holdout`` with the macOS sandbox;
- in ``holdout``: a committed, reviewed commitment whose state is exactly ``approved``,
  for this case-set digest, this freeze and 10 cases, not executed;
- in ``preflight`` and ``holdout``: a committed approval of the mode's own schema whose
  binding equals the actual freeze, case-set digest, commitment bytes, arms,
  configuration digests, driver, model files and hosted model, limits and schedule shape;
  a private ledger directory outside the repository with no entry for this approval;
- the #86 host gates (``p03acceptance.driver.preflight`` in ``control`` mode, local
  configuration): manifest and frozen trees, model files and loopback server, staged
  browser, resources, run directory, candidate interpreter and the boundary probe.

After staging, the schedule must have the mode's exact shape. Then the approval is
consumed once, atomically (``O_CREAT | O_EXCL``), before the first run; a reused or raced
approval stops before any execution. During the run: one relay per hosted journey, a
fixed hosted-call cap per mode, the served-model check, the shared provider halt and the
#86 watchdog. The holdout evaluator runs as its own process afterwards.
"""

import argparse
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from enum import StrEnum
from pathlib import Path
from typing import Any

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from p03holdout import freeze, hosted, paths  # noqa: E402
from p03holdout.arms import (  # noqa: E402
    ARMS,
    CANDIDATE,
    CONTROL,
    LOCAL_ARMS,
    PROVIDER,
    REQUEST_CAP,
    Arm,
    Provider,
)
from p03holdout.case import run_arm_case  # noqa: E402

paths.install()

from p03acceptance import boundary, cases, monitor  # noqa: E402
from p03acceptance import driver as acceptance  # noqa: E402
from p03agent import host, trial  # noqa: E402


class Mode(StrEnum):
    CONTROL = "control"
    PREFLIGHT = "preflight"
    HOLDOUT = "holdout"


APPROVAL_SCHEMA = {
    Mode.PREFLIGHT: "p03-holdout-preflight-approval/1",
    Mode.HOLDOUT: "p03-holdout-execution-approval/2",
}
COMMITMENT_SCHEMA = "p03-holdout-commitment/1"
COMMITMENT_STATE = "approved"
HOSTED_MODEL = "gpt-5.6-luna"  # The #93 model; no substitution.
BACKENDS = {
    Mode.CONTROL: ("stub", "stub-changed", "stub-missing", "fail", "script", "script-direct"),
    Mode.PREFLIGHT: ("codex",),
    Mode.HOLDOUT: ("codex",),
}
SHAPE = {
    Mode.PREFLIGHT: {"cases": 2, "repeats": 1, "arms": 4, "runs": 8, "hosted_runs": 4},
    Mode.HOLDOUT: {"cases": 10, "repeats": 3, "arms": 4, "runs": 120, "hosted_runs": 60},
}
HOSTED_CALL_CAP = {Mode.CONTROL: 600, Mode.PREFLIGHT: 40, Mode.HOLDOUT: 600}
PREFLIGHT_CASES = paths.EXPERIMENT / "preflight" / "public-controls-1.json"
SEED_SCHEDULE = "p03-acceptance-seeds-1"
STAGE = paths.ACCEPTANCE / "p03acceptance" / "stage.py"
VOCABULARY = paths.EXPERIMENT / "p03holdout" / "vocabulary.py"
EVALUATOR = paths.EXPERIMENT / "p03holdout" / "evaluator.py"
SANDBOX_EXEC = Path("/usr/bin/sandbox-exec")


@dataclass
class Options:
    """Holdout options beside the #86 request. ``backend`` None: no hosted arms."""

    backend: str | None = None
    config: Path | None = None
    python: str | None = None
    transport: dict[str, float] = field(default_factory=dict)
    approval_path: Path | None = None
    commitment_path: Path | None = None

    def arms(self) -> tuple[Arm, ...]:
        return ARMS if self.backend else LOCAL_ARMS


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def is_committed(path: Path) -> bool:
    """True when ``path`` is tracked in this repository and equal to its committed bytes."""
    try:
        rel = path.resolve().relative_to(paths.REPO.resolve())
    except ValueError:
        return False
    tracked = subprocess.run(  # noqa: S603
        ["git", "-C", str(paths.REPO), "ls-files", "--error-unmatch", "--", str(rel)],  # noqa: S607
        capture_output=True, check=False,
    )  # fmt: skip
    if tracked.returncode != 0:
        return False
    clean = subprocess.run(  # noqa: S603
        ["git", "-C", str(paths.REPO), "diff", "--quiet", "HEAD", "--", str(rel)],  # noqa: S607
        capture_output=True, check=False,
    )  # fmt: skip
    return clean.returncode == 0


def limits() -> dict[str, Any]:
    return {
        "resource_limits": freeze.RESOURCE_LIMITS,
        "budgets": freeze.SETTINGS["budgets"],
        "request_cap_per_journey": REQUEST_CAP,
        "hosted_call_cap": {m.value: c for m, c in HOSTED_CALL_CAP.items()},
    }


def binding(request: acceptance.Request, options: Options) -> dict[str, Any]:
    """What an approval for this request must state, key by key."""
    mode = Mode(request.mode)
    configs = {Provider.LOCAL.value: trial.load_config(request.configs[0])}
    if options.config is not None:
        configs[Provider.HOSTED.value] = trial.load_config(options.config)
    commitment = options.commitment_path
    return {
        "schema": APPROVAL_SCHEMA.get(mode),
        "freeze_label": freeze.LABEL,
        "freeze_sha256": freeze.combined(),
        "case_set_sha256": request.sha256,
        "commitment_sha256": (
            sha256_bytes(commitment.read_bytes())
            if mode is Mode.HOLDOUT and commitment is not None and commitment.is_file()
            else None
        ),
        "arms": sorted(a.value for a in options.arms()),
        "configurations": {p: {"id": c["id"], "sha256": c["sha256"]} for p, c in configs.items()},
        "driver": request.driver,
        "model": {
            "local_files_sha256": json.loads(acceptance.MODEL_EVIDENCE.read_text())[
                "model_files_sha256"
            ],
            "hosted": HOSTED_MODEL,
        },
        "limits": json.loads(json.dumps(limits())),
        "schedule": SHAPE.get(mode, {}) | {"seed_schedule": SEED_SCHEDULE},
    }


def approval_digest(approval: dict[str, Any]) -> str:
    return sha256_bytes(canonical(approval))


def ledger_entry(request: acceptance.Request) -> Path | None:
    if request.ledger is None or request.approval is None:
        return None
    return request.ledger / request.mode / f"{approval_digest(request.approval)}.json"


def commitment_problems(request: acceptance.Request, options: Options) -> list[str]:
    path = options.commitment_path
    commitment = request.commitment
    if path is None or commitment is None:
        return ["commitment_missing"]
    problems = []
    if not is_committed(path):
        problems.append("commitment_not_committed")
    if json.loads(path.read_bytes()) != commitment:
        problems.append("commitment_not_the_file")
    if commitment.get("schema") != COMMITMENT_SCHEMA:
        problems.append("commitment_schema")
    if commitment.get("state") != COMMITMENT_STATE:
        problems.append("commitment_not_approved")
    review = commitment.get("review") or {}
    if review.get("state") != "approved" or review.get("generator_and_reviewer_differ") is not True:
        problems.append("commitment_not_reviewed")
    if commitment.get("case_set_sha256") != request.sha256:
        problems.append("commitment_digest")
    if commitment.get("freeze_label") != freeze.LABEL:
        problems.append("commitment_freeze")
    if commitment.get("cases") != SHAPE[Mode.HOLDOUT]["cases"]:
        problems.append("commitment_cases")
    if commitment.get("executed") is not False:
        problems.append("commitment_already_executed")
    return problems


def approval_problems(request: acceptance.Request, options: Options) -> list[str]:
    approval, path = request.approval, options.approval_path
    if approval is None or path is None:
        return ["not_approved"]
    problems = []
    if not is_committed(path):
        problems.append("approval_not_committed")
    if json.loads(path.read_bytes()) != approval:
        problems.append("approval_not_the_file")
    for key, want in binding(request, options).items():
        if approval.get(key) != want:
            problems.append(f"approval_{key}")
    entry = ledger_entry(request)
    if entry is None:
        problems.append("ledger_missing")
    else:
        ledger = entry.parents[1]
        if ledger.resolve().is_relative_to(paths.REPO.resolve()):
            problems.append("ledger_inside_repository")
        if ledger.exists() and (ledger.stat().st_mode & 0o077 or not os.access(ledger, os.W_OK)):
            problems.append("ledger_not_private")
        if entry.exists():
            problems.append("approval_already_consumed")
    return problems


def holdout_problems(request: acceptance.Request, options: Options) -> list[str]:
    problems = [f"holdout_freeze:{p}" for p in freeze.problems()]
    if "freeze_missing" in freeze.problems():
        return problems
    if request.mode not in set(Mode):
        return [*problems, "mode"]
    mode = Mode(request.mode)
    live = mode is not Mode.CONTROL
    local = {CANDIDATE[Provider.LOCAL].resolve()} | ({CONTROL.resolve()} if not live else set())
    if len(request.configs) != 1 or request.configs[0].resolve() not in local:
        problems.append("local_configuration_not_bound")
    if options.backend is not None:
        if options.backend not in BACKENDS[mode]:
            problems.append(f"hosted_backend_not_allowed:{options.backend}")
        bound = CANDIDATE[Provider.HOSTED].resolve()
        if options.config is None or options.config.resolve() != bound:
            problems.append("hosted_configuration_not_bound")
        if options.backend == "codex" and not SANDBOX_EXEC.exists():
            problems.append("hosted_needs_sandbox")
    if not live:
        return problems
    if options.arms() != ARMS:
        problems.append("four_arms_required")
    if options.transport or request.ack_delays:
        problems.append("transport_controls_are_control_only")
    if request.repeats != SHAPE[mode]["repeats"]:
        problems.append("repeats")
    if mode is Mode.PREFLIGHT:
        if request.cases.resolve() != PREFLIGHT_CASES.resolve():
            problems.append("preflight_cases_not_bound")
        if request.sha256 != cases.digest(json.loads(PREFLIGHT_CASES.read_text())):
            problems.append("preflight_digest")
    else:
        problems += commitment_problems(request, options)
    return problems + approval_problems(request, options)


def schedule_problems(schedule: list[dict[str, Any]], mode: Mode) -> list[str]:
    """The staged schedule must have the mode's exact, approved shape."""
    if mode is Mode.CONTROL:
        return []
    shape = SHAPE[mode]
    problems = []
    if len(schedule) != shape["runs"]:
        problems.append("schedule_runs")
    if len({r["run_id"] for r in schedule}) != len(schedule):
        problems.append("schedule_run_ids")
    cells = {(r["case_id"], r["attempt"], r["configuration"]) for r in schedule}
    if len(cells) != len(schedule) or len(cells) != shape["runs"]:
        problems.append("schedule_cells")
    if len({r["case_id"] for r in schedule}) != shape["cases"]:
        problems.append("schedule_cases")
    if {r["attempt"] for r in schedule} != set(range(1, shape["repeats"] + 1)):
        problems.append("schedule_repeats")
    per_arm = Counter(r["configuration"] for r in schedule)
    per = shape["cases"] * shape["repeats"]
    if set(per_arm) != {a.value for a in ARMS} or set(per_arm.values()) != {per}:
        problems.append("schedule_arms")
    hosted_runs = sum(
        1 for r in schedule if r["configuration"] in {a.value for a in ARMS}
        and PROVIDER[Arm(r["configuration"])] is Provider.HOSTED
    )  # fmt: skip
    if hosted_runs != shape["hosted_runs"]:
        problems.append("schedule_hosted_runs")
    seeds: dict[tuple[str, int], set[int]] = {}
    for r in schedule:
        seeds.setdefault((r["case_id"], r["attempt"]), set()).add(r["seed_base"])
    if any(len(s) != 1 for s in seeds.values()):
        problems.append("schedule_seeds")
    return problems


def consume(request: acceptance.Request, run_dir: Path, schedule: list[dict[str, Any]]) -> str:
    """Record the single use of the approval before the first run; '' on success."""
    entry = ledger_entry(request)
    if entry is None:
        return "ledger_missing"
    entry.parent.mkdir(mode=0o700, parents=True, exist_ok=True)  # Never re-permissioned.
    try:
        fd = os.open(entry, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return "approval_already_consumed"
    with os.fdopen(fd, "w") as out:
        json.dump(
            {
                "mode": request.mode,
                "run_dir": str(run_dir),
                "schedule_sha256": sha256_bytes(canonical(schedule)),
                "started_unix": round(time.time()),
            },
            out,
        )
    return ""


def begin(request: acceptance.Request, run_dir: Path) -> tuple[list[dict[str, Any]], list[str]]:
    """Validate the staged schedule, then consume the approval. Nothing has run yet."""
    schedule = sorted(
        json.loads((run_dir / "host/schedule.json").read_text()), key=lambda r: r["order"]
    )
    mode = Mode(request.mode)
    problems = schedule_problems(schedule, mode)
    if not problems and mode is not Mode.CONTROL:
        consumed = consume(request, run_dir, schedule)
        problems = [consumed] if consumed else []
    return schedule, problems


def preflight(request: acceptance.Request, options: Options) -> list[str]:
    problems = holdout_problems(request, options)
    if problems:
        return problems
    # The #86 host gates, isolation probe included, in control mode with the local
    # configuration: its own approval gate is replaced by the holdout one above.
    return acceptance.preflight(replace(request, mode="control"))


@contextmanager
def write_boundary(deny_write: list[Path]) -> Iterator[None]:
    """The #86 candidate boundary: frozen read profile, writes denied outside the workspace."""
    saved = host.sandbox_profile
    host.sandbox_profile = boundary.profile_factory(saved, deny_write)
    try:
        yield
    finally:
        host.sandbox_profile = saved


def stage(request: acceptance.Request, run_dir: Path, arms: tuple[Arm, ...]) -> list[str]:
    env = acceptance.subprocess_env() | {"P03_REPEATS": str(request.repeats)}
    mode = "acceptance" if request.mode == Mode.HOLDOUT else "control"
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-I", str(STAGE), mode, str(request.cases), request.sha256,
         str(run_dir), *[a.value for a in arms]],
        capture_output=True, text=True, timeout=120, env=env, check=False,
    )  # fmt: skip
    if done.returncode != 0:
        try:
            return list(json.loads(done.stdout)["problems"])
        except (ValueError, KeyError):
            return [f"stage_failed:{done.returncode}"]
    names = subprocess.run(  # noqa: S603
        [sys.executable, "-I", str(VOCABULARY), str(run_dir)],
        capture_output=True, text=True, timeout=120, env=env, check=False,
    )  # fmt: skip
    return [] if names.returncode == 0 else [f"vocabulary_failed:{names.returncode}"]


def relay_for(
    run_dir: Path, item: dict[str, Any], options: Options, config: dict[str, Any], total_cap: int
) -> hosted.RelayClient:
    vocabulary = run_dir / "relay" / "vocabulary" / f"{item['fixture_ref']}.json"
    prefix = None
    if options.backend == "codex":
        from p03codex.pilot import relay_profile  # noqa: PLC0415

        prefix = [str(SANDBOX_EXEC), "-p", relay_profile(Path.home())]
    return hosted.RelayClient(
        options.python or sys.executable,
        run_dir / "relay",
        item["run_id"],
        str(options.backend),
        config["model"]["name"],
        total_cap,
        vocabulary if vocabulary.exists() else None,
        prefix,
    )


def execute(
    request: acceptance.Request,
    schedule: list[dict[str, Any]],
    configs: dict[Provider, dict[str, Any]],
    python: str,
    deny_read: list[Path],
    sandbox: bool,
    options: Options,
    watchdog: Any,  # noqa: ANN401 - monitor.Watchdog or a test substitute
    stop: acceptance.Stop,
    freeze_sha256: str,
) -> tuple[list[dict[str, Any]], str]:
    """Every scheduled run in order, one at a time; stop before the next case on a breach."""
    run_dir = request.run_dir.resolve()
    factory = acceptance.session_factory(request.driver)
    total_cap = HOSTED_CALL_CAP[Mode(request.mode)]  # Fixed per mode, not from the schedule.
    summaries: list[dict[str, Any]] = []
    stop_reason = ""
    for item in schedule:
        arm = Arm(item["configuration"])
        provider = PROVIDER[arm]
        config = configs[provider]
        port = request.model_port() if provider is Provider.LOCAL else None
        if config["strategy"] == "scripted":
            port = None
        found = stop.reason or ",".join(watchdog.breach or watchdog.check())
        if not found and port is not None and not acceptance.pid_alive(request.server_pid):
            found = "model_server_gone"
        if found:
            stop_reason = found
            break
        if provider is Provider.HOSTED:
            reason = ""
            if hosted.ledger_halted(run_dir / "relay"):
                reason = "provider_halted"
            elif hosted.ledger_attempts(run_dir / "relay") >= total_cap:
                reason = "hosted_call_cap"
            if reason:
                summaries.append({"run_id": item["run_id"], "arm": arm.value, "nonrun": reason})
                continue
        spec = host.CaseSpec(
            run_id=item["run_id"],
            case_id=item["case_id"],
            product=host.Product(item["product"]),
            variant=item["fixture_ref"],
            attempt=item["attempt"],
            target_id="tgt-" + hashlib.sha256(item["case_id"].encode()).hexdigest()[:8],
            seed_base=item["seed_base"],
            ack_delays=dict(request.ack_delays) | dict(options.transport),
        )
        relay = None
        try:
            if provider is Provider.HOSTED:
                relay = relay_for(run_dir, item, options, config, total_cap)
            with factory(timeout_ms=request.timeout_ms) as session:
                record = run_arm_case(
                    spec,
                    config,
                    arm,
                    session,
                    python,
                    run_dir / "host",
                    run_dir / "evaluator" / "records",
                    run_dir / "evaluator" / "fixtures",
                    deny_read,
                    port,
                    sandbox,
                    freeze_sha256,
                    relay,
                )
        except Exception as error:  # noqa: BLE001 - stop; never retry or fall back.
            stop_reason = f"host_error:{type(error).__name__}"
            summaries.append({"run_id": item["run_id"], "host_error": stop_reason})
            break
        finally:
            if relay is not None:
                relay.stop()
        summaries.append(
            {
                "run_id": item["run_id"],
                "arm": arm.value,
                "runner_stop": record["outcome"]["status"],
                "proposer_stop": record["proposer"]["stop_reason"],
                "guard_stop": record["guard"]["stop"],
                "contract_check": record["contract_check"],
                "requests": len(record["proposer"]["requests"]),
                "wall_ms": record["wall_ms"],
            }
        )
        print(json.dumps({"done": len(summaries), "of": len(schedule)}), flush=True)
    if not stop_reason:
        watchdog.check()  # Final reading after the last case.
    return summaries, stop_reason


def finish(
    request: acceptance.Request,
    schedule: list[dict[str, Any]],
    summaries: list[dict[str, Any]],
    stop_reason: str,
    freeze_sha256: str,
) -> dict[str, Any]:
    run_dir = request.run_dir.resolve()
    done = {s["run_id"]: s for s in summaries}
    ran = {r for r, s in done.items() if "host_error" not in s and "nonrun" not in s}
    nonruns = [
        {
            "run_id": r["run_id"],
            "arm": r["configuration"],
            "reason": done.get(r["run_id"], {}).get("nonrun") or stop_reason,
        }
        for r in schedule
        if r["run_id"] not in ran
    ]
    (run_dir / "host" / "nonruns.json").write_text(json.dumps(nonruns, indent=1) + "\n")
    evaluator = subprocess.run(  # noqa: S603
        [sys.executable, "-I", str(EVALUATOR), str(run_dir), str(request.cases), request.sha256,
         request.mode],
        capture_output=True, text=True, timeout=600, env=acceptance.subprocess_env(), check=False,
    )  # fmt: skip
    return {
        "executed": True,
        "mode": request.mode,
        "freeze_sha256": freeze_sha256,
        "scheduled": len(schedule),
        "runs": summaries,
        "nonruns": len(nonruns),
        "stop_reason": stop_reason,
        "complete": not stop_reason and not nonruns,
        "readiness": readiness_of(run_dir, evaluator.returncode),
        "evaluator_exit": evaluator.returncode,
        "evaluator_stderr_tail": evaluator.stderr[-400:] if evaluator.returncode else "",
    }


def readiness_of(run_dir: Path, evaluator_exit: int) -> dict[str, Any]:
    """The evaluator's readiness: counts and reason categories only, never case data.

    ``complete`` says every scheduled run ended; ``readiness`` says the trial is fit to
    report. A run whose target completed but whose trial was invalid (an inference error
    after a relay refusal, as in public preflight-1) is complete and not ready.
    """
    path = run_dir / "evaluator" / "verdicts.json"
    if evaluator_exit != 0 or not path.exists():
        return {"ready": False, "reasons": ["evaluator_failed"]}
    found = json.loads(path.read_text()).get("readiness")
    if not isinstance(found, dict):
        return {"ready": False, "reasons": ["readiness_missing"]}
    return found


def run(request: acceptance.Request, options: Options) -> dict[str, Any]:
    with acceptance.run_tmp() as tmp:
        try:
            result = _run(request, options)
        finally:
            leftovers = sorted(p.name.split("-")[0] for p in tmp.iterdir())
            shutil.rmtree(tmp, ignore_errors=True)
    result["temporary_leftovers"] = leftovers
    run_dir = request.run_dir.resolve()
    if result.get("executed") and run_dir.is_dir():
        (run_dir / "driver.json").write_text(json.dumps(result, indent=1) + "\n")
    return result


def _run(request: acceptance.Request, options: Options) -> dict[str, Any]:
    problems = preflight(request, options)
    if problems:
        return {"executed": False, "problems": problems}
    run_dir = request.run_dir.resolve()
    staged = stage(request, run_dir, options.arms())
    if staged:
        shutil.rmtree(run_dir, ignore_errors=True)  # Created by preflight, holds nothing else.
        return {"executed": False, "problems": staged}
    schedule, problems = begin(request, run_dir)
    if problems:
        shutil.rmtree(run_dir, ignore_errors=True)  # Staged only; nothing has run.
        return {"executed": False, "problems": problems}
    frozen = freeze.combined()
    configs = {Provider.LOCAL: trial.load_config(request.configs[0])}
    local = configs[Provider.LOCAL]
    if local.get("model") and request.model_base_url:
        local["model"] = {**local["model"], "base_url": request.model_base_url}
    if options.backend is not None and options.config is not None:
        configs[Provider.HOSTED] = trial.load_config(options.config)
    python, _ = boundary.candidate_python(paths.REPO)
    _, deny_read, deny_write = acceptance.probe_targets(request)
    watchdog = monitor.Watchdog(acceptance.read_monitor(request), request.monitor_interval)
    stop = acceptance.Stop()
    saved = signal.signal(signal.SIGTERM, stop), signal.signal(signal.SIGINT, stop)
    started = time.time()
    try:
        with write_boundary(deny_write), watchdog:
            summaries, stop_reason = execute(
                request, schedule, configs, python, deny_read, True, options, watchdog, stop,
                frozen,
            )  # fmt: skip
    finally:
        signal.signal(signal.SIGTERM, saved[0])
        signal.signal(signal.SIGINT, saved[1])
    stop_reason = stop_reason or stop.reason or ",".join(watchdog.breach)
    result = finish(request, schedule, summaries, stop_reason, frozen)
    (run_dir / "host" / "monitor.json").write_text(json.dumps(watchdog.readings, indent=1) + "\n")
    result["duration_s"] = round(time.time() - started, 1)
    result["monitor"] = acceptance.monitor_summary(watchdog.readings, watchdog.breach)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=[m.value for m in Mode])
    parser.add_argument("--cases", type=Path)
    parser.add_argument("--sha256")
    parser.add_argument("--commitment", type=Path)
    parser.add_argument("--approval", type=Path)
    parser.add_argument("--ledger", type=Path)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--hosted-backend", choices=hosted.BACKENDS)
    parser.add_argument("--hosted-config", type=Path)
    parser.add_argument("--hosted-python")
    parser.add_argument("--repeats", type=int)
    parser.add_argument("--driver", default="http")
    parser.add_argument("--transport", action="append", default=[])
    parser.add_argument("--timeout-ms", type=int, default=5000)
    parser.add_argument("--model-base-url")
    parser.add_argument("--model-dir", type=Path)
    parser.add_argument("--server-pid", type=int)
    args = parser.parse_args(argv)
    mode = Mode(args.mode)
    case_set = PREFLIGHT_CASES if mode is Mode.PREFLIGHT else args.cases
    if case_set is None:
        parser.error("--cases is required")
    commitment = json.loads(args.commitment.read_text()) if args.commitment else None
    sha = args.sha256 or (commitment or {}).get("case_set_sha256", "")
    if mode is Mode.PREFLIGHT:
        sha = cases.digest(json.loads(PREFLIGHT_CASES.read_text()))
    repeats = args.repeats or SHAPE.get(mode, {}).get("repeats", 3)
    request = acceptance.Request(
        mode=mode.value,
        cases=case_set.resolve(),
        sha256=sha,
        run_dir=args.run_dir,
        configs=[args.config],
        repeats=repeats,
        driver=args.driver,
        commitment=commitment,
        approval=json.loads(args.approval.read_text()) if args.approval else None,
        timeout_ms=args.timeout_ms,
        ledger=args.ledger.resolve() if args.ledger else None,
        model_base_url=args.model_base_url,
        model_dir=args.model_dir,
        server_pid=args.server_pid,
    )
    options = Options(
        backend=args.hosted_backend,
        config=args.hosted_config,
        python=args.hosted_python,
        transport={k: float(v) for k, v in (t.split("=", 1) for t in args.transport)},
        approval_path=args.approval.resolve() if args.approval else None,
        commitment_path=args.commitment.resolve() if args.commitment else None,
    )
    result = run(request, options)
    summary = {k: v for k, v in result.items() if k != "runs"}
    print(json.dumps(summary | {"runs": len(result.get("runs", []))}))
    return acceptance.exit_code(result)


if __name__ == "__main__":
    os.umask(0o077)
    sys.exit(main())
