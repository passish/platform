"""Hosted follow-up driver: the unrun hosted attempts of holdout-1, once, on freeze 5.

    python -m p03holdout.followup run --commitment commitments/reviewed-1-freeze-5.json \\
        --approval approvals/followup-1.json --ledger LEDGER --cases CASES_JSON \\
        --run-dir DIR --hosted-config ../p03-codex/configs/codex-b.json --hosted-python PY
    python -m p03holdout.followup binding [--driver playwright]  # Approval content, printed
    python -m p03holdout.followup freeze write|verify

Holdout-1 ran 82 of 120 runs: one provider HTTP 504 halted its hosted path, so attempts
2 and 3 of ``hosted-b-off`` and ``hosted-b-enforce`` never ran. The follow-up runs exactly
those cells of the original schedule (``followup_shape``): 10 cases x 2 attempts x 2 arms,
40 runs and 20 pairs, with new IDs and the original rotation and attempts. It adds code
beside the freeze 5 harness and changes none of it:

- reused unchanged: the freeze 5 holdout package (case runner, relay client and relay,
  evaluator, audits, integrity rules ``p03-holdout-integrity-2``), the #86 stager, host
  gates, boundary, monitor and watchdog, the #94 guard, prompt B ``codex-b`` and
  ``gpt-5.6-luna`` through one sandboxed attested relay per journey;
- new: this driver (gates, schedule check, hosted-only loop with a 400-request cap), the
  stager and evaluator wrappers and the follow-up manifest ``followup-1.json``.

Gates before anything is staged:

- freeze 5 and the follow-up manifest have not drifted, and the manifest is committed;
- no local configuration, model URL, model directory or server: no local inference;
- the hosted backend is ``codex`` under the macOS sandbox with the bound ``codex-b``;
- the committed reviewed commitment ``reviewed-1-freeze-5.json`` (same case-set digest);
- a committed approval of schema ``p03-holdout-followup-approval/1`` equal key by key to
  ``binding``; a private ledger outside the repository with no entry for it (subdirectory
  ``followup``);
- the #86 host gates without a local configuration: frozen trees, staged browser,
  resources, run directory, candidate interpreter and the boundary probe.

After staging, the schedule must have the follow-up shape and the original rotation; then
the approval is consumed once with ``O_CREAT | O_EXCL``. During the run: at most 10
provider requests per journey, 30 actions and 120 seconds per run, 400 hosted requests in
total; the first provider failure halts every later hosted run (nonrun
``provider_halted``); a host error stops the run. Nothing is retried, replaced or
substituted. The evaluator runs as its own process afterwards.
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
from dataclasses import replace
from pathlib import Path
from typing import Any

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from p03holdout import driver, followup_shape, freeze, hosted, paths  # noqa: E402
from p03holdout.arms import CANDIDATE, PROVIDER, REQUEST_CAP, Arm, Provider  # noqa: E402
from p03holdout.case import run_arm_case  # noqa: E402

paths.install()

from p03acceptance import boundary, monitor  # noqa: E402
from p03acceptance import driver as acceptance  # noqa: E402
from p03agent import host, trial  # noqa: E402

MODE = "followup"
APPROVAL_SCHEMA = "p03-holdout-followup-approval/1"
MANIFEST = paths.EXPERIMENT / "followup-1.json"
COMMITMENT = paths.EXPERIMENT / "commitments" / "reviewed-1-freeze-5.json"
STAGE = paths.EXPERIMENT / "p03holdout" / "followup_stage.py"
EVALUATOR = paths.EXPERIMENT / "p03holdout" / "followup_eval.py"
BACKENDS = ("codex",)  # Offline backends are used only by tests that call ``execute``.

BOUND = (
    "experiments/p03-holdout/freeze-5.json",
    "experiments/p03-holdout/p03holdout/followup.py",
    "experiments/p03-holdout/p03holdout/followup_shape.py",
    "experiments/p03-holdout/p03holdout/followup_stage.py",
    "experiments/p03-holdout/p03holdout/followup_eval.py",
)
PRIOR = (
    "experiments/p03-holdout/commitments/reviewed-1-freeze-5.json",
    "experiments/p03-holdout/approvals/preflight-2.json",
    "experiments/p03-holdout/approvals/holdout-1.json",
    "experiments/p03-holdout/evidence/preflight-2.json",
    "experiments/p03-holdout/evidence/holdout-1.json",
)
PRIOR_EXECUTION = {
    "label": "holdout-1",
    "approval": "experiments/p03-holdout/approvals/holdout-1.json",
    "evidence": "experiments/p03-holdout/evidence/holdout-1.json",
}

SETTINGS: dict[str, Any] = {
    "label": followup_shape.LABEL,
    "harness_freeze": freeze.LABEL,
    "cause": "holdout-1 (freeze 5) halted its hosted path after one provider http_504 on "
    "its 79th hosted request; 38 hosted runs did not run and 20 hosted pairs were not "
    "comparable",
    "schedule": "the original holdout plan (#86 plan_runs over the four arms in frozen order "
    "and 3 repeats) restricted to hosted-b-off and hosted-b-enforce in attempts 2 and 3: "
    "10 cases x 2 attempts x 2 arms = 40 runs and 20 pairs; original order, attempt and "
    "seed base kept; new opaque case and run IDs",
    "shape": followup_shape.SHAPE,
    "arms": [a.value for a in followup_shape.HOSTED_ARMS],
    "configuration": "codex-b (prompt B) through Pydantic AI OpenAICodexModel gpt-5.6-luna; "
    "no local configuration, model or inference server",
    "hosted_call_cap": followup_shape.HOSTED_CALL_CAP,
    "request_cap_per_journey": REQUEST_CAP,
    "budgets": freeze.SETTINGS["budgets"],
    "provider_failure": "the first provider failure halts every later hosted run (nonrun "
    "provider_halted); no retry, fallback or substitution",
    "integrity_rules": "p03-holdout-integrity-2 (freeze 5 evaluator, unchanged)",
    "readiness": f"p03-holdout-readiness-2 over {followup_shape.READINESS_SHAPE}",
    "comparative_totals": "follow-up pairs only; no holdout-1 run, including its unpaired "
    "valid hosted-b-off run, is read or counted",
    "approval": f"{APPROVAL_SCHEMA}, committed, consumed once with O_CREAT|O_EXCL in a "
    "private ledger outside the repository (subdirectory followup) after the schedule "
    "check and before the first run",
}


# --- Follow-up manifest -----------------------------------------------------------------


def manifest_data() -> dict[str, Any]:
    return {
        "settings": SETTINGS,
        "resource_limits": freeze.RESOURCE_LIMITS,
        "harness_freeze_sha256": freeze.combined(),
    }


def build_manifest() -> dict[str, Any]:
    files, prior = freeze.digests(paths.REPO, BOUND), freeze.digests(paths.REPO, PRIOR)
    data = manifest_data()
    return {
        "label": followup_shape.LABEL,
        "files": files,
        "prior_measurements": prior,
        **data,
        "combined_sha256": freeze.combine(files, prior, data),
        "statement": (
            "Committed before the follow-up approval exists. Binds the follow-up driver, "
            "shape, stager and evaluator wrappers and the freeze 5 harness (freeze-5.json "
            "and its combined digest), and the commitment, approvals and public evidence "
            "of preflight-2 and holdout-1 as prior measurements. Freeze 5 is unchanged."
        ),
    }


def manifest_problems() -> list[str]:
    if not MANIFEST.exists():
        return ["manifest_missing"]
    found = json.loads(MANIFEST.read_text())
    out = []
    for section, names in (("files", BOUND), ("prior_measurements", PRIOR)):
        recorded = found.get(section, {})
        if sorted(recorded) != sorted(names):
            out.append(f"{section}_list")
        for rel, sha in sorted(recorded.items()):
            path = paths.REPO / rel
            if not path.is_file() or driver.sha256_bytes(path.read_bytes()) != sha:
                out.append(f"drift:{rel}")
    data = manifest_data()
    if {k: found.get(k) for k in data} != json.loads(json.dumps(data)):
        out.append("bound_data")
    if found.get("combined_sha256") != freeze.combine(
        found.get("files", {}), found.get("prior_measurements", {}), data
    ):
        out.append("combined")
    return out


def manifest_sha256() -> str:
    return str(json.loads(MANIFEST.read_text())["combined_sha256"])


# --- Approval binding and gates ---------------------------------------------------------


def file_sha256(path: Path) -> str | None:
    return driver.sha256_bytes(path.read_bytes()) if path.is_file() else None


def limits() -> dict[str, Any]:
    return {
        "resource_limits": freeze.RESOURCE_LIMITS,
        "budgets": freeze.SETTINGS["budgets"],
        "request_cap_per_journey": REQUEST_CAP,
        "hosted_call_cap": followup_shape.HOSTED_CALL_CAP,
    }


def binding(request: acceptance.Request, options: driver.Options) -> dict[str, Any]:
    """What a follow-up approval must state, key by key."""
    config = trial.load_config(options.config) if options.config is not None else {}
    commitment = options.commitment_path
    return {
        "schema": APPROVAL_SCHEMA,
        "followup_label": followup_shape.LABEL,
        "followup_sha256": manifest_sha256() if MANIFEST.exists() else None,
        "freeze_label": freeze.LABEL,
        "freeze_sha256": freeze.combined(),
        "case_set_sha256": request.sha256,
        "commitment_sha256": file_sha256(commitment) if commitment is not None else None,
        "prior_execution": {
            "label": PRIOR_EXECUTION["label"],
            "approval_sha256": file_sha256(paths.REPO / PRIOR_EXECUTION["approval"]),
            "evidence_sha256": file_sha256(paths.REPO / PRIOR_EXECUTION["evidence"]),
        },
        "arms": sorted(a.value for a in followup_shape.HOSTED_ARMS),
        "configuration": {"id": config.get("id"), "sha256": config.get("sha256")},
        "driver": request.driver,
        "model": {"hosted": driver.HOSTED_MODEL},
        "limits": json.loads(json.dumps(limits())),
        "schedule": followup_shape.SHAPE
        | {
            "derived_from": followup_shape.ORIGINAL,
            "seed_schedule": driver.SEED_SCHEDULE,
            "rotation": "#86 plan_runs, original order and attempts kept",
        },
    }


def approval_problems(request: acceptance.Request, options: driver.Options) -> list[str]:
    approval, path = request.approval, options.approval_path
    if approval is None or path is None:
        return ["not_approved"]
    problems = []
    if not driver.is_committed(path):
        problems.append("approval_not_committed")
    if json.loads(path.read_bytes()) != approval:
        problems.append("approval_not_the_file")
    for key, want in binding(request, options).items():
        if approval.get(key) != want:
            problems.append(f"approval_{key}")
    entry = driver.ledger_entry(request)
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


def followup_problems(request: acceptance.Request, options: driver.Options) -> list[str]:
    problems = [f"holdout_freeze:{p}" for p in freeze.problems()]
    problems += [f"followup_manifest:{p}" for p in manifest_problems()]
    if not driver.is_committed(MANIFEST):
        problems.append("followup_manifest_not_committed")
    if request.mode != MODE:
        problems.append("mode")
    if request.configs:
        problems.append("local_configuration_not_allowed")
    if request.model_base_url or request.model_dir or request.server_pid:
        problems.append("local_inference_not_allowed")
    if options.backend not in BACKENDS:
        problems.append(f"hosted_backend_not_allowed:{options.backend}")
    if options.config is None or options.config.resolve() != CANDIDATE[Provider.HOSTED].resolve():
        problems.append("hosted_configuration_not_bound")
    if not driver.SANDBOX_EXEC.exists():
        problems.append("hosted_needs_sandbox")
    if options.transport or request.ack_delays:
        problems.append("transport_controls_are_control_only")
    commitment = options.commitment_path
    if commitment is None or commitment.resolve() != COMMITMENT.resolve():
        problems.append("commitment_not_bound")
    problems += driver.commitment_problems(request, options)
    return problems + approval_problems(request, options)


def preflight(request: acceptance.Request, options: driver.Options) -> list[str]:
    problems = followup_problems(request, options)
    if problems:
        return problems
    # The #86 host gates without any local configuration: no model, server or model port.
    return acceptance.preflight(replace(request, mode="control", configs=[]))


# --- Staging and the single use of the approval -----------------------------------------


def stage(request: acceptance.Request, run_dir: Path, kind: str = "acceptance") -> list[str]:
    env = acceptance.subprocess_env()
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-I", str(STAGE), kind, str(request.cases), request.sha256,
         str(run_dir)],
        capture_output=True, text=True, timeout=120, env=env, check=False,
    )  # fmt: skip
    if done.returncode != 0:
        try:
            return list(json.loads(done.stdout.splitlines()[-1])["problems"])
        except (ValueError, KeyError, IndexError):
            return [f"stage_failed:{done.returncode}"]
    names = subprocess.run(  # noqa: S603
        [sys.executable, "-I", str(driver.VOCABULARY), str(run_dir)],
        capture_output=True, text=True, timeout=120, env=env, check=False,
    )  # fmt: skip
    return [] if names.returncode == 0 else [f"vocabulary_failed:{names.returncode}"]


def begin(request: acceptance.Request, run_dir: Path) -> tuple[list[dict[str, Any]], list[str]]:
    """Check the staged schedule, then consume the approval. Nothing has run yet."""
    schedule = sorted(
        json.loads((run_dir / "host/schedule.json").read_text()), key=lambda r: r["order"]
    )
    problems = followup_shape.schedule_problems(schedule)
    if not problems:
        consumed = driver.consume(request, run_dir, schedule)
        problems = [consumed] if consumed else []
    return schedule, problems


# --- Execution --------------------------------------------------------------------------


def execute(
    request: acceptance.Request,
    schedule: list[dict[str, Any]],
    config: dict[str, Any],
    python: str,
    deny_read: list[Path],
    sandbox: bool,
    options: driver.Options,
    watchdog: Any,  # noqa: ANN401 - monitor.Watchdog or a test substitute
    stop: acceptance.Stop,
    freeze_sha256: str,
) -> tuple[list[dict[str, Any]], str]:
    """Every scheduled hosted run in order, one at a time.

    The freeze 5 ``driver.execute`` fixes its hosted-call cap per holdout mode, so this
    loop repeats its hosted path with the follow-up cap: the same watchdog and stop
    checks, provider halt, case runner and one relay per journey. A local arm in the
    schedule stops the run before it starts.
    """
    run_dir = request.run_dir.resolve()
    factory = acceptance.session_factory(request.driver)
    cap = followup_shape.HOSTED_CALL_CAP
    summaries: list[dict[str, Any]] = []
    stop_reason = ""
    for item in schedule:
        arm = Arm(item["configuration"])
        found = stop.reason or ",".join(watchdog.breach or watchdog.check())
        if not found and PROVIDER[arm] is not Provider.HOSTED:
            found = "local_arm_scheduled"
        if found:
            stop_reason = found
            break
        reason = ""
        if hosted.ledger_halted(run_dir / "relay"):
            reason = "provider_halted"
        elif hosted.ledger_attempts(run_dir / "relay") >= cap:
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
            ack_delays={},
        )
        relay = None
        try:
            relay = driver.relay_for(run_dir, item, options, config, cap)
            with factory(timeout_ms=request.timeout_ms) as session:
                record = run_arm_case(
                    spec, config, arm, session, python, run_dir / "host",
                    run_dir / "evaluator" / "records", run_dir / "evaluator" / "fixtures",
                    deny_read, None, sandbox, freeze_sha256, relay,
                )  # fmt: skip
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
    kind: str = "acceptance",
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
         kind],
        capture_output=True, text=True, timeout=600, env=acceptance.subprocess_env(), check=False,
    )  # fmt: skip
    return {
        "executed": True,
        "mode": MODE,
        "followup": followup_shape.LABEL,
        "freeze_sha256": freeze_sha256,
        "scheduled": len(schedule),
        "runs": summaries,
        "nonruns": len(nonruns),
        "hosted_attempts": hosted.ledger_attempts(run_dir / "relay"),
        "hosted_call_cap": followup_shape.HOSTED_CALL_CAP,
        "stop_reason": stop_reason,
        "complete": not stop_reason and not nonruns,
        "readiness": driver.readiness_of(run_dir, evaluator.returncode),
        "evaluator_exit": evaluator.returncode,
        "evaluator_stderr_tail": evaluator.stderr[-400:] if evaluator.returncode else "",
    }


def run(request: acceptance.Request, options: driver.Options) -> dict[str, Any]:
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


def _run(request: acceptance.Request, options: driver.Options) -> dict[str, Any]:
    problems = preflight(request, options)
    if problems:
        return {"executed": False, "problems": problems}
    run_dir = request.run_dir.resolve()
    staged = stage(request, run_dir)
    if staged:
        shutil.rmtree(run_dir, ignore_errors=True)  # Created by preflight, holds nothing else.
        return {"executed": False, "problems": staged}
    schedule, problems = begin(request, run_dir)
    if problems:
        shutil.rmtree(run_dir, ignore_errors=True)  # Staged only; nothing has run.
        return {"executed": False, "problems": problems}
    frozen = freeze.combined()
    assert options.config is not None  # Checked by the gates.
    config = trial.load_config(options.config)
    python, _ = boundary.candidate_python(paths.REPO)
    _, deny_read, deny_write = acceptance.probe_targets(request)
    watchdog = monitor.Watchdog(acceptance.read_monitor(request), request.monitor_interval)
    stop = acceptance.Stop()
    saved = signal.signal(signal.SIGTERM, stop), signal.signal(signal.SIGINT, stop)
    started = time.time()
    try:
        with driver.write_boundary(deny_write), watchdog:
            summaries, stop_reason = execute(
                request, schedule, config, python, deny_read, True, options, watchdog, stop,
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


# --- Command line -----------------------------------------------------------------------


def request_of(args: argparse.Namespace) -> tuple[acceptance.Request, driver.Options]:
    commitment = json.loads(args.commitment.read_text())
    approval = getattr(args, "approval", None)
    ledger = getattr(args, "ledger", None)
    request = acceptance.Request(
        mode=MODE,
        cases=(getattr(args, "cases", None) or Path(os.devnull)).resolve(),
        sha256=str(commitment.get("case_set_sha256", "")),
        run_dir=getattr(args, "run_dir", None) or Path("unused"),
        configs=[],
        driver=args.driver,
        commitment=commitment,
        approval=json.loads(approval.read_text()) if approval and approval.is_file() else None,
        timeout_ms=getattr(args, "timeout_ms", 5000),
        ledger=ledger.resolve() if ledger else None,
    )
    options = driver.Options(
        backend="codex",
        config=args.hosted_config,
        python=getattr(args, "hosted_python", None),
        approval_path=approval.resolve() if approval else None,
        commitment_path=args.commitment.resolve(),
    )
    return request, options


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    frozen = sub.add_parser("freeze")
    frozen.add_argument("action", choices=["write", "verify"])
    for name in ("run", "binding"):
        command = sub.add_parser(name)
        command.add_argument("--commitment", type=Path, default=COMMITMENT)
        command.add_argument("--driver", default="playwright")
        command.add_argument("--hosted-config", type=Path, default=CANDIDATE[Provider.HOSTED])
    execute_ = sub.choices["run"]
    execute_.add_argument("--cases", type=Path, required=True)
    execute_.add_argument("--approval", type=Path, required=True)
    execute_.add_argument("--ledger", type=Path, required=True)
    execute_.add_argument("--run-dir", type=Path, required=True)
    execute_.add_argument("--hosted-python")
    execute_.add_argument("--timeout-ms", type=int, default=5000)
    args = parser.parse_args(argv)
    if args.command == "freeze":
        if args.action == "write":
            MANIFEST.write_text(json.dumps(build_manifest(), indent=1, sort_keys=True) + "\n")
        found = manifest_problems()
        print(json.dumps({"combined_sha256": manifest_sha256(), "problems": found}))
        return 1 if found else 0
    request, options = request_of(args)
    if args.command == "binding":
        # Prints what an approval must state; it issues nothing and writes nothing.
        print(json.dumps(binding(request, options), indent=1, sort_keys=True))
        return 0
    result = run(request, options)
    summary = {k: v for k, v in result.items() if k != "runs"}
    print(json.dumps(summary | {"runs": len(result.get("runs", []))}))
    return acceptance.exit_code(result)


if __name__ == "__main__":
    os.umask(0o077)
    sys.exit(main())
