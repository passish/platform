"""Holdout driver: #86 gates, staging, monitor and isolation around four arms.

    python -m p03holdout.driver control --cases FILE --sha256 HEX --run-dir DIR \\
        --config ../p03-agent/configs/scripted.json [--hosted-backend stub \\
        --hosted-config ../p03-codex/configs/codex-b.json] [--repeats 1] [--transport ...]
    python -m p03holdout.driver holdout --commitment FILE --approval FILE --ledger DIR \\
        --cases FILE --run-dir DIR --driver playwright --model-base-url URL --model-dir DIR \\
        --server-pid PID --config ../p03-agent/configs/pydantic-ai-b.json \\
        [--hosted-backend codex --hosted-config ../p03-codex/configs/codex-b.json \\
         --hosted-python PY]

The driver process is the host. It never opens the case set, the evaluator plan, the
fixtures, the case vocabularies, the target records or the ledgers. Composition, without
editing #86, #93 or #94:

- Holdout gates (``holdout_problems``): the holdout freeze (no drift in any bound file,
  setting or prior measurement); the bound configuration for the local arms and, when
  hosted arms run, for those; transport controls only in ``control`` mode; the stub
  provider only in ``control`` mode and the Codex provider only in ``holdout`` mode with an
  approval that names the hosted arms and with the macOS sandbox; in ``holdout`` mode a
  committed holdout approval, a reviewed commitment and a ledger. No holdout approval
  exists yet, so ``holdout`` mode refuses.
- #86 host gates (``p03acceptance.driver.preflight`` in ``control`` mode, with the local
  configuration): manifest and frozen trees, model files and loopback server, staged
  browser, resources, run directory, candidate interpreter and the boundary probe.
- #86 stager with the arm IDs in place of configurations, so every arm of a case and repeat
  gets the same seed base and the order rotates arms and cases; then ``vocabulary.py``.
- Hosted arms: one relay per journey, attested history, a shared ledger. After the first
  provider failure every later hosted run is a nonrun (``provider_halted``); local arms go
  on. Nothing is retried, substituted or sent to another provider.
- The #86 watchdog during the run. A breach, a lost model server, a host error or a signal
  stops before the next case; the rest become nonruns.
- The holdout evaluator as its own process afterwards.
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
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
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
    Arm,
    Provider,
)
from p03holdout.case import run_arm_case  # noqa: E402

paths.install()

from p03acceptance import boundary, monitor  # noqa: E402
from p03acceptance import driver as acceptance  # noqa: E402
from p03agent import host, trial  # noqa: E402

APPROVAL_SCHEMA = "p03-holdout-execution-approval/1"
MODES = ("control", "holdout")
BACKENDS = {"control": ("stub",), "holdout": ("codex",)}
STAGE = paths.ACCEPTANCE / "p03acceptance" / "stage.py"
VOCABULARY = paths.EXPERIMENT / "p03holdout" / "vocabulary.py"
EVALUATOR = paths.EXPERIMENT / "p03holdout" / "evaluator.py"
SANDBOX_EXEC = Path("/usr/bin/sandbox-exec")


@dataclass
class Hosted:
    """Optional hosted arms. ``backend`` None means the hosted arms are not scheduled."""

    backend: str | None = None
    config: Path | None = None
    python: str | None = None
    transport: dict[str, float] = field(default_factory=dict)

    def arms(self) -> tuple[Arm, ...]:
        return ARMS if self.backend else LOCAL_ARMS


def holdout_problems(request: acceptance.Request, extra: Hosted) -> list[str]:
    problems = [f"holdout_freeze:{p}" for p in freeze.problems()]
    if request.mode not in MODES:
        return [*problems, "mode"]
    local = {CANDIDATE[Provider.LOCAL].resolve(), CONTROL.resolve()}
    if len(request.configs) != 1 or request.configs[0].resolve() not in local:
        problems.append("local_configuration_not_bound")
    if extra.backend is not None:
        if extra.backend not in BACKENDS[request.mode]:
            problems.append(f"hosted_backend_not_allowed:{extra.backend}")
        bound = {CANDIDATE[Provider.HOSTED].resolve()}
        if extra.config is None or extra.config.resolve() not in bound:
            problems.append("hosted_configuration_not_bound")
        if extra.backend == "codex" and not SANDBOX_EXEC.exists():
            problems.append("hosted_needs_sandbox")
    if request.mode == "holdout":
        if extra.transport or request.ack_delays:
            problems.append("transport_controls_are_control_only")
        approval = request.approval
        if approval is None:
            problems.append("holdout_not_approved")
        else:
            if approval.get("schema") != APPROVAL_SCHEMA:
                problems.append("approval_schema")
            if approval.get("freeze_sha256") != freeze.combined():
                problems.append("approval_freeze")
            if approval.get("case_set_sha256") != request.sha256:
                problems.append("approval_digest")
            if sorted(approval.get("arms", [])) != sorted(a.value for a in extra.arms()):
                problems.append("approval_arms")
        commitment = request.commitment or {}
        if not str(commitment.get("state", "")).startswith("approved"):
            problems.append("commitment_not_approved")
        if request.ledger is None:
            problems.append("ledger_missing")
    return problems


def preflight(request: acceptance.Request, extra: Hosted) -> list[str]:
    problems = holdout_problems(request, extra)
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
    mode = "acceptance" if request.mode == "holdout" else "control"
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
    run_dir: Path, item: dict[str, Any], extra: Hosted, config: dict[str, Any], total_cap: int
) -> hosted.RelayClient:
    vocabulary = run_dir / "relay" / "vocabulary" / f"{item['fixture_ref']}.json"
    prefix = None
    if extra.backend == "codex":
        from p03codex.pilot import relay_profile  # noqa: PLC0415

        prefix = [str(SANDBOX_EXEC), "-p", relay_profile(Path.home())]
    return hosted.RelayClient(
        extra.python or sys.executable,
        run_dir / "relay",
        item["run_id"],
        str(extra.backend),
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
    extra: Hosted,
    watchdog: Any,  # noqa: ANN401 - monitor.Watchdog or a test substitute
    stop: acceptance.Stop,
    freeze_sha256: str,
) -> tuple[list[dict[str, Any]], str]:
    """Every scheduled run in order, one at a time; stop before the next case on a breach."""
    run_dir = request.run_dir.resolve()
    factory = acceptance.session_factory(request.driver)
    total_cap = hosted.REQUEST_CAP * sum(
        1 for i in schedule if PROVIDER[Arm(i["configuration"])] is Provider.HOSTED
    )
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
        if provider is Provider.HOSTED and hosted.ledger_halted(run_dir / "relay"):
            summaries.append({"run_id": item["run_id"], "arm": arm.value,
                              "nonrun": "provider_halted"})  # fmt: skip
            continue
        spec = host.CaseSpec(
            run_id=item["run_id"],
            case_id=item["case_id"],
            product=host.Product(item["product"]),
            variant=item["fixture_ref"],
            attempt=item["attempt"],
            target_id="tgt-" + hashlib.sha256(item["case_id"].encode()).hexdigest()[:8],
            seed_base=item["seed_base"],
            ack_delays=dict(request.ack_delays) | dict(extra.transport),
        )
        relay = None
        try:
            if provider is Provider.HOSTED:
                relay = relay_for(run_dir, item, extra, config, total_cap)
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
        "evaluator_exit": evaluator.returncode,
        "evaluator_stderr_tail": evaluator.stderr[-400:] if evaluator.returncode else "",
    }


def run(request: acceptance.Request, extra: Hosted) -> dict[str, Any]:
    with acceptance.run_tmp() as tmp:
        try:
            result = _run(request, extra)
        finally:
            leftovers = sorted(p.name.split("-")[0] for p in tmp.iterdir())
            shutil.rmtree(tmp, ignore_errors=True)
    result["temporary_leftovers"] = leftovers
    run_dir = request.run_dir.resolve()
    if result.get("executed") and run_dir.is_dir():
        (run_dir / "driver.json").write_text(json.dumps(result, indent=1) + "\n")
    return result


def _run(request: acceptance.Request, extra: Hosted) -> dict[str, Any]:
    problems = preflight(request, extra)
    if problems:
        return {"executed": False, "problems": problems}
    run_dir = request.run_dir.resolve()
    staged = stage(request, run_dir, extra.arms())
    if staged:
        shutil.rmtree(run_dir, ignore_errors=True)  # Created by preflight, holds nothing else.
        return {"executed": False, "problems": staged}
    frozen = freeze.combined()
    configs = {Provider.LOCAL: trial.load_config(request.configs[0])}
    local = configs[Provider.LOCAL]
    if local.get("model") and request.model_base_url:
        local["model"] = {**local["model"], "base_url": request.model_base_url}
    if extra.backend is not None and extra.config is not None:
        configs[Provider.HOSTED] = trial.load_config(extra.config)
    python, _ = boundary.candidate_python(paths.REPO)
    schedule = sorted(
        json.loads((run_dir / "host/schedule.json").read_text()), key=lambda r: r["order"]
    )
    _, deny_read, deny_write = acceptance.probe_targets(request)
    watchdog = monitor.Watchdog(acceptance.read_monitor(request), request.monitor_interval)
    stop = acceptance.Stop()
    saved = signal.signal(signal.SIGTERM, stop), signal.signal(signal.SIGINT, stop)
    started = time.time()
    try:
        with write_boundary(deny_write), watchdog:
            summaries, stop_reason = execute(
                request, schedule, configs, python, deny_read, True, extra, watchdog, stop,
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
    parser.add_argument("mode", choices=MODES)
    parser.add_argument("--cases", type=Path, required=True)
    parser.add_argument("--sha256")
    parser.add_argument("--commitment", type=Path)
    parser.add_argument("--approval", type=Path)
    parser.add_argument("--ledger", type=Path)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--hosted-backend", choices=["stub", "codex"])
    parser.add_argument("--hosted-config", type=Path)
    parser.add_argument("--hosted-python")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--driver", default="http")
    parser.add_argument("--transport", action="append", default=[])
    parser.add_argument("--timeout-ms", type=int, default=5000)
    parser.add_argument("--model-base-url")
    parser.add_argument("--model-dir", type=Path)
    parser.add_argument("--server-pid", type=int)
    args = parser.parse_args(argv)
    commitment = json.loads(args.commitment.read_text()) if args.commitment else None
    request = acceptance.Request(
        mode=args.mode,
        cases=args.cases.resolve(),
        sha256=args.sha256 or (commitment or {}).get("case_set_sha256", ""),
        run_dir=args.run_dir,
        configs=[args.config],
        repeats=args.repeats,
        driver=args.driver,
        commitment=commitment,
        approval=json.loads(args.approval.read_text()) if args.approval else None,
        timeout_ms=args.timeout_ms,
        ledger=args.ledger.resolve() if args.ledger else None,
        model_base_url=args.model_base_url,
        model_dir=args.model_dir,
        server_pid=args.server_pid,
    )
    extra = Hosted(
        backend=args.hosted_backend,
        config=args.hosted_config,
        python=args.hosted_python,
        transport={k: float(v) for k, v in (t.split("=", 1) for t in args.transport)},
    )
    result = run(request, extra)
    summary = {k: v for k, v in result.items() if k != "runs"}
    print(json.dumps(summary | {"runs": len(result.get("runs", []))}))
    return acceptance.exit_code(result)


if __name__ == "__main__":
    os.umask(0o077)
    sys.exit(main())
