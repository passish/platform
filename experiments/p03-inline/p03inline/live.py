"""Live guarded trial: Playwright, local 9B and prompt B with the #85 seed schedule (#94).

Usage, from experiments/p03-agent with its isolated environment (see the README):

    python -I ../p03-inline/p03inline/live.py --out RUN_DIR --driver playwright \\
        --config configs/pydantic-ai-b.json --repeats 3 --model-base-url URL

This is the #85 case runner (``p03agent.host.run_case``) with one change: the candidate
proposer is wrapped by the inline guard (``guarded.Guarded``, mode ``enforce``). Every
other part is reused unchanged: the target process and its sealed record, the candidate
process and its sandbox, the #81 runner loop, the #85 adapter, the plan, rotation and seed
schedule (``p03agent.trial.plan_runs``), the bounds and the evaluator bridge, which runs
as its own process afterwards. The guard never receives target records, plans, keys or
variants: it sees the history the candidate sees.

Before each run the trial checks memory pressure and free disk and stops safely, between
runs, when either is outside bounds. It never reruns a case.
"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from p03inline import guarded, paths, policy  # noqa: E402

paths.install()

from p03_runner.contract import ContractError, Header, encode, parse  # noqa: E402
from p03_runner.run import OutcomeEvent, run  # noqa: E402
from p03agent import paths as agent_paths  # noqa: E402
from p03agent.adapter import ACTORS, ADAPTER_VERSION, BrowserTarget, Lap  # noqa: E402
from p03agent.host import (  # noqa: E402
    Candidate,
    CandidateProposer,
    CaseSpec,
    Product,
    TargetProcess,
    public_task,
    python_executable,
    runner_envelopes,
    runner_task,
    telemetry_check,
)
from p03agent.trial import git, load_config, package, plan_runs, source_digest  # noqa: E402
from p03browser.envelope import Stream  # noqa: E402
from p03browser.host import Driver, Host, Policy  # noqa: E402

TRIAL_SCHEMA = "p03-inline-trial/1"
HOST_RECORD = "p03-agent-host-record/1"  # Same shape as #85, plus the ``guard`` section.
VARIANTS = ("clean", "defect", "ambiguous", "incomplete")
MIN_FREE_DISK = 20 * 2**30
FREEZE = paths.EXPERIMENT / "freeze-1.json"


def freeze_digest(root: Path = paths.REPO) -> tuple[str, dict[str, str]]:
    """SHA-256 over sorted ``path NUL sha256 LF`` lines of the frozen files."""
    frozen = json.loads(FREEZE.read_text())
    files = {}
    for rel in sorted(frozen["files"]):
        files[rel] = hashlib.sha256((root / rel).read_bytes()).hexdigest()
    combined = hashlib.sha256(
        b"".join(f"{p}\0{d}\n".encode() for p, d in sorted(files.items()))
    ).hexdigest()
    return combined, files


def write_freeze(files: list[str]) -> str:
    """Record a new freeze. Only before any live run that will use it."""
    digests = {rel: hashlib.sha256((paths.REPO / rel).read_bytes()).hexdigest() for rel in files}
    combined = hashlib.sha256(
        b"".join(f"{p}\0{d}\n".encode() for p, d in sorted(digests.items()))
    ).hexdigest()
    frozen = json.loads(FREEZE.read_text())
    frozen |= {"files": dict(sorted(digests.items())), "combined_sha256": combined}
    FREEZE.write_text(json.dumps(frozen, indent=1, sort_keys=True) + "\n")
    return combined


def check_freeze() -> str:
    combined, files = freeze_digest()
    frozen = json.loads(FREEZE.read_text())
    if files != frozen["files"] or combined != frozen["combined_sha256"]:
        raise SystemExit("frozen guard files changed: refuse to run")
    return combined


def pressure_level() -> int | None:
    """macOS kernel memory pressure: 1 normal, 2 warning, 4 critical."""
    try:
        done = subprocess.run(  # noqa: S603
            ["/usr/sbin/sysctl", "-n", "kern.memorystatus_vm_pressure_level"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        return int(done.stdout.strip())
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def resources_ok() -> dict[str, Any]:
    level = pressure_level()
    free = shutil.disk_usage(Path.home()).free
    return {
        "pressure_level": level,
        "free_disk_gib": round(free / 2**30, 1),
        "ok": level == 1 and free >= MIN_FREE_DISK,
    }


def run_guarded_case(
    spec: CaseSpec,
    config: dict[str, Any],
    session: Any,  # noqa: ANN401 - browser.Session or httpdriver.HttpSession
    python: str,
    host_dir: Path,
    records_dir: Path,
    deny_read: list[Path],
    model_port: int | None,
    sandbox: bool,
    freeze: str,
) -> dict[str, Any]:
    """``p03agent.host.run_case`` with the candidate proposer behind the inline guard."""
    product = spec.product
    task = runner_task(product, spec.target_id)
    header = Header(spec.run_id, spec.case_id, product, spec.attempt)
    errlog = (host_dir / f"{spec.run_id}.stderr").open("wb")
    target = TargetProcess(python, records_dir, errlog)
    record: dict[str, Any] = {"schema": HOST_RECORD, "run_id": spec.run_id}
    candidate: Candidate | None = None
    drivers: dict[str, Driver] = {}
    try:
        origin = target.start(product, spec.variant, spec.ack_delays)
        lap = Lap()
        started = time.monotonic()
        candidate = Candidate(
            python,
            config,
            public_task(product, spec.target_id),
            deny_read,
            model_port,
            sandbox,
            errlog,
        )
        for actor in ACTORS[product]:
            drivers[actor] = session.driver(origin)
        browser_policy = Policy(
            origin=origin,
            actors=frozenset(ACTORS[product]),
            max_actions=1_000_000,
            max_seconds=1e9,
        )
        dom = Stream(spec.run_id, spec.case_id, product.value, spec.attempt)
        browser = Host(browser_policy, drivers, dom)
        history: list[dict[str, Any]] = []
        adapter = BrowserTarget(product, browser, target, lap, history=history)
        proposer = CandidateProposer(
            candidate, history, lap, lambda i: (spec.seed_base * 1000 + i) % 2**31
        )
        guard = guarded.Guarded(proposer, product.value, history, guarded.Mode.ENFORCE)
        events = run(task, guard, adapter, spec.attempt)
        wall_ms = round((time.monotonic() - started) * 1000)
    finally:
        for driver in drivers.values():
            driver.close()
        candidate_exit = candidate.close() if candidate is not None else None
        sealed = None
        try:
            sealed = target.seal(spec.run_id)
        finally:
            target.stop()
            errlog.close()
    inputs = runner_envelopes(header, task, history, adapter.elapsed)
    contract_check = "ok"
    try:
        parse(json.dumps(inputs).encode())
    except ContractError as error:
        contract_check = f"rejected:{error.code}"
    outputs = [json.loads(line) for line in encode(header, events).splitlines()]
    outcome = next(e for e in events if isinstance(e, OutcomeEvent))
    record |= {
        "case_id": spec.case_id,
        "product": product.value,
        "attempt": spec.attempt,
        "configuration": config["id"],
        "configuration_sha256": config["sha256"],
        "adapter": ADAPTER_VERSION,
        "runner_input": inputs,
        "runner_output": outputs,
        "contract_check": contract_check,
        "outcome": {
            "status": outcome.stop.value,
            "reason": outcome.reason,
            "pending": outcome.pending,
        },
        "proposer": {
            "stop_reason": proposer.stop_reason,
            "report": proposer.report,
            "invalid_output": proposer.invalid,
            "requests": proposer.requests,
            "candidate_ready": candidate.ready if candidate is not None else False,
            "candidate_exit": candidate_exit,
        },
        "guard": guard.record() | {"freeze_sha256": freeze},
        "browser": {
            "dom_steps": adapter.dom_steps,
            "failures": [e.payload for e in dom.items if e.kind.value == "failure"],
            "refusals": [e.payload for e in dom.items if e.kind.value == "refusal"],
            "reconciliations": [e.payload for e in dom.items if e.kind.value == "reconciliation"],
        },
        "telemetry": telemetry_check(inputs + outputs, spec, history),
        "target_seal_sha256": sealed,
        "wall_ms": wall_ms,
        "interventions": 0,
    }
    (host_dir / f"{spec.run_id}.host.json").write_text(json.dumps(record, sort_keys=True) + "\n")
    return record


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--driver", choices=["playwright", "http"], default="playwright")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--model-base-url", default=None)
    parser.add_argument("--no-sandbox", action="store_true")
    parser.add_argument("--timeout-ms", type=int, default=5000)
    parser.add_argument("--label", default="guarded-b")
    parser.add_argument("--write-freeze", action="store_true", help="refresh freeze-1.json, exit")
    args = parser.parse_args(argv)
    if args.write_freeze:
        print(write_freeze(sorted(json.loads(FREEZE.read_text())["files"])))
        return 0

    if args.config is None:
        parser.error("--config is required")
    freeze = check_freeze()
    config = load_config(args.config)
    model_port = None
    if args.model_base_url:
        model_port = int(args.model_base_url.rsplit(":", 1)[1].split("/")[0])
        if config.get("model"):
            config["model"] = {**config["model"], "base_url": args.model_base_url}
    out: Path = args.out
    for sub in ("host", "evaluator/records"):
        (out / sub).mkdir(parents=True, exist_ok=False)
    products = [p.value for p in Product]
    cases, runs = plan_runs([config], products, list(VARIANTS), args.repeats)
    plan = {"cases": cases, "runs": runs, "seed_schedule": "p03-agent-seeds-1"}
    (out / "evaluator" / "plan.json").write_text(json.dumps(plan, indent=1) + "\n")
    by_case = {c["case_id"]: c for c in cases}
    deny = [paths.REPO, out / "evaluator", out / "host"]
    sandbox = not args.no_sandbox and Path("/usr/bin/sandbox-exec").exists()

    profile_root = Path(tempfile.mkdtemp(prefix="p03-inline-tmp-"))
    saved_tmpdir = os.environ.get("TMPDIR"), tempfile.tempdir
    os.environ["TMPDIR"] = str(profile_root)  # The browser's launch profile lands here.
    tempfile.tempdir = None
    if args.driver == "playwright":
        if os.environ.get("PLAYWRIGHT_BROWSERS_PATH") is None:
            parser.error("set PLAYWRIGHT_BROWSERS_PATH to the run's staged browser directory")
        from p03browser.browser import Session as Factory  # noqa: PLC0415
    else:
        from p03browser.httpdriver import HttpSession as Factory  # noqa: PLC0415

    started = time.time()
    summaries: list[dict[str, Any]] = []
    stopped: dict[str, Any] | None = None
    browser_version = None
    for planned in runs:
        sample = resources_ok()
        if not sample["ok"]:
            stopped = {"before_order": planned["order"], **sample}
            print(json.dumps({"stopped": stopped}), flush=True)
            break
        case = by_case[planned["case_id"]]
        spec = CaseSpec(
            run_id=planned["run_id"],
            case_id=case["case_id"],
            product=Product(case["product"]),
            variant=case["variant"],
            attempt=planned["attempt"],
            target_id="tgt-" + hashlib.sha256(case["case_id"].encode()).hexdigest()[:8],
            seed_base=planned["seed_base"],
        )
        launch = time.perf_counter()
        with Factory(timeout_ms=args.timeout_ms) as session:
            launch_ms = round((time.perf_counter() - launch) * 1000)
            browser_version = session.version
            record = run_guarded_case(
                spec,
                config,
                session,
                python_executable(),
                out / "host",
                out / "evaluator" / "records",
                deny,
                model_port,
                sandbox,
                freeze,
            )
        summaries.append(
            {
                "run_id": planned["run_id"],
                "order": planned["order"],
                "runner_stop": record["outcome"]["status"],
                "proposer_stop": record["proposer"]["stop_reason"],
                "guard_stop": record["guard"]["stop"],
                "wall_ms": record["wall_ms"],
                "launch_ms": launch_ms,
                "resources_before": sample,
            }
        )
        print(json.dumps(summaries[-1]), flush=True)
    leftovers = sorted(p.name.split("-")[0] for p in profile_root.iterdir())
    if saved_tmpdir[0] is None:
        os.environ.pop("TMPDIR", None)
    else:
        os.environ["TMPDIR"] = saved_tmpdir[0]
    tempfile.tempdir = saved_tmpdir[1]
    evaluator = subprocess.run(  # noqa: S603
        [sys.executable, "-I", str(agent_paths.EVALUATOR / "bridge.py"), str(out)],
        capture_output=True,
        text=True,
        timeout=600,
        env={"PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1"},
    )
    trial = {
        "schema": TRIAL_SCHEMA,
        "label": args.label,
        "guard": policy.GUARD,
        "freeze_sha256": freeze,
        "started_unix": round(started),
        "duration_s": round(time.time() - started, 1),
        "source": {
            "commit": git("rev-parse", "HEAD") or "unknown",
            "uncommitted_paths": len(
                git("status", "--porcelain", "--", "experiments").splitlines()
            ),
            "inline_sha256": source_digest(paths.EXPERIMENT),
            "agent_sha256": source_digest(paths.AGENT),
            "browser_sha256": source_digest(paths.BROWSER),
            "runner_sha256": source_digest(paths.RUNNER),
            "hybrid_sha256": source_digest(paths.HYBRID),
        },
        "environment": {
            "playwright": package("playwright"),
            "pydantic_ai_slim": package("pydantic-ai-slim"),
            "browser": browser_version,
            "driver": args.driver,
            "sandbox": sandbox,
        },
        "configuration": {
            k: config.get(k) for k in ("id", "strategy", "sha256", "instructions_sha256", "model")
        },
        "bounds": {"max_actions": 30, "max_elapsed_ms": 120_000, "timeout_ms": args.timeout_ms},
        "repeats": args.repeats,
        "planned_runs": len(runs),
        "runs": summaries,
        "stopped": stopped,
        "temporary_leftovers": leftovers,
        "evaluator_exit": evaluator.returncode,
    }
    (out / "trial.json").write_text(json.dumps(trial, indent=1, sort_keys=True) + "\n")
    if not leftovers:
        shutil.rmtree(profile_root, ignore_errors=True)
    return 0 if evaluator.returncode == 0 and stopped is None else 1


if __name__ == "__main__":
    raise SystemExit(main())
