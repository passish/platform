"""Paired calibration trial: plan, rotate, run one case at a time, evaluate separately.

Usage, from experiments/p03-agent with the isolated environment:

    python -m p03agent.trial --out RUN_DIR --driver playwright --repeats 3 \\
        --config configs/scripted.json --config configs/pydantic-ai-a.json \\
        --config configs/pydantic-ai-b.json --model-base-url http://127.0.0.1:PORT/v1

Every case resets its target (a fresh target process), starts a fresh temporary browser
and a fresh candidate process. Configurations of one case share the case revision, seed
schedule, tools and budgets; their order rotates per repeat and case, and case order
rotates per repeat. One inference request and one browser exist at a time. Nothing is
rerun automatically. The evaluator runs afterwards as its own process.
"""

import argparse
import hashlib
import json
import os
import platform
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any

from . import paths
from .host import CaseSpec, Product, python_executable, run_case

VARIANTS = ("clean", "defect", "ambiguous", "incomplete")
TRIAL_SCHEMA = "p03-agent-trial/1"
SEED_SCHEDULE = "p03-agent-seeds-1"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_config(path: Path) -> dict[str, Any]:
    raw = path.read_bytes()
    config = json.loads(raw)
    instructions = ""
    if config.get("instructions_file"):
        instructions = (paths.EXPERIMENT / config["instructions_file"]).read_text()
    digest = sha256_bytes(raw + b"\0" + instructions.encode())
    return {
        **config,
        "protocol": "p03-agent-candidate/1",
        "instructions": instructions,
        "sha256": digest,
        "instructions_sha256": sha256_bytes(instructions.encode()) if instructions else None,
    }


def source_digest(root: Path, suffixes: tuple[str, ...] = (".py", ".json", ".md", ".toml")) -> str:
    h = hashlib.sha256()
    for path in sorted(p for p in root.rglob("*") if p.is_file() and p.suffix in suffixes):
        if {"evidence", ".venv", "__pycache__"} & set(path.parts):
            continue
        h.update(path.relative_to(root).as_posix().encode() + b"\0" + path.read_bytes())
    return h.hexdigest()


def git(*args: str) -> str:
    try:
        done = subprocess.run(  # noqa: S603
            ["/usr/bin/git", *args], cwd=paths.REPO, capture_output=True, text=True, timeout=10
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


def package(name: str) -> str | None:
    try:
        return version(name)
    except PackageNotFoundError:
        return None


def plan_runs(
    configs: list[dict[str, Any]], products: list[str], variants: list[str], repeats: int
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    salt = secrets.token_hex(16)
    cases = [
        {
            "case_id": "case-" + hashlib.sha256(f"{salt}:{p}:{v}".encode()).hexdigest()[:12],
            "product": p,
            "variant": v,
        }
        for p in products
        for v in variants
    ]
    runs: list[dict[str, Any]] = []
    for repeat in range(repeats):
        shift = repeat % len(cases)
        for index, case in enumerate(cases[shift:] + cases[:shift]):
            turn = (repeat + index) % len(configs)
            for config in configs[turn:] + configs[:turn]:
                runs.append(
                    {
                        "run_id": "run-" + secrets.token_hex(8),
                        "case_id": case["case_id"],
                        "configuration": config["id"],
                        "attempt": repeat + 1,
                        "order": len(runs),
                        "seed_base": int(
                            hashlib.sha256(
                                f"{SEED_SCHEDULE}:{repeat}:{case['product']}:{case['variant']}".encode()
                            ).hexdigest()[:7],
                            16,
                        ),
                    }
                )
    return cases, runs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--driver", choices=["playwright", "http"], default="playwright")
    parser.add_argument("--config", type=Path, action="append", required=True)
    parser.add_argument("--product", action="append", choices=[p.value for p in Product])
    parser.add_argument("--variant", action="append", choices=VARIANTS)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--model-base-url", default=None)
    parser.add_argument("--no-sandbox", action="store_true")
    parser.add_argument("--timeout-ms", type=int, default=5000)
    parser.add_argument("--label", default="trial")
    args = parser.parse_args(argv)

    configs = [load_config(p) for p in args.config]
    model_port = None
    if args.model_base_url:
        model_port = int(args.model_base_url.rsplit(":", 1)[1].split("/")[0])
        for config in configs:
            if config.get("model"):
                config["model"] = {**config["model"], "base_url": args.model_base_url}
    products = args.product or [p.value for p in Product]
    variants = args.variant or list(VARIANTS)
    out: Path = args.out
    for sub in ("host", "evaluator/records"):
        (out / sub).mkdir(parents=True, exist_ok=False)
    cases, runs = plan_runs(configs, products, variants, args.repeats)
    plan = {"cases": cases, "runs": runs, "seed_schedule": SEED_SCHEDULE}
    (out / "evaluator" / "plan.json").write_text(json.dumps(plan, indent=1) + "\n")
    by_case = {c["case_id"]: c for c in cases}
    by_config = {c["id"]: c for c in configs}
    deny = [paths.REPO, out / "evaluator", out / "host"]
    sandbox = not args.no_sandbox and Path("/usr/bin/sandbox-exec").exists()

    profile_root = Path(tempfile.mkdtemp(prefix="p03-agent-tmp-"))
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
    browser_version = None
    blocked = 0
    for run in runs:
        case = by_case[run["case_id"]]
        spec = CaseSpec(
            run_id=run["run_id"],
            case_id=case["case_id"],
            product=Product(case["product"]),
            variant=case["variant"],
            attempt=run["attempt"],
            target_id="tgt-" + hashlib.sha256(case["case_id"].encode()).hexdigest()[:8],
            seed_base=run["seed_base"],
        )
        config = by_config[run["configuration"]]
        port = model_port if config["strategy"] != "scripted" else None
        launch = time.perf_counter()
        with Factory(timeout_ms=args.timeout_ms) as session:  # One temporary browser per run.
            launch_ms = round((time.perf_counter() - launch) * 1000)
            browser_version = session.version
            record = run_case(
                spec,
                config,
                session,
                python_executable(),
                out / "host",
                out / "evaluator" / "records",
                deny,
                port,
                sandbox,
            )
            blocked += len(session.blocked)
        summaries.append(
            {
                "run_id": run["run_id"],
                "order": run["order"],
                "configuration": config["id"],
                "runner_stop": record["outcome"]["status"],
                "proposer_stop": record["proposer"]["stop_reason"],
                "wall_ms": record["wall_ms"],
                "launch_ms": launch_ms,
            }
        )
        print(json.dumps(summaries[-1]), flush=True)
    leftovers = sorted(p.name.split("-")[0] for p in profile_root.iterdir())
    if not leftovers:
        profile_root.rmdir()
    if saved_tmpdir[0] is None:
        os.environ.pop("TMPDIR", None)
    else:
        os.environ["TMPDIR"] = saved_tmpdir[0]
    tempfile.tempdir = saved_tmpdir[1]
    evaluator = subprocess.run(  # noqa: S603
        [sys.executable, "-I", str(paths.EVALUATOR / "bridge.py"), str(out)],
        capture_output=True,
        text=True,
        timeout=600,
        env={"PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1"},
    )
    trial = {
        "schema": TRIAL_SCHEMA,
        "label": args.label,
        "started_unix": round(started),
        "duration_s": round(time.time() - started, 1),
        "source": {
            "commit": git("rev-parse", "HEAD") or "unknown",
            "uncommitted_paths": len(
                git("status", "--porcelain", "--", "experiments").splitlines()
            ),
            "experiment_sha256": source_digest(paths.EXPERIMENT),
            "browser_sha256": source_digest(paths.BROWSER),
            "runner_sha256": source_digest(paths.RUNNER),
            "observability_sha256": source_digest(paths.OBSERVABILITY, (".py",)),
        },
        "environment": {
            "python": platform.python_version(),
            "platform": f"{platform.system()}-{platform.machine()}",
            "playwright": package("playwright"),
            "pydantic_ai_slim": package("pydantic-ai-slim"),
            "openai": package("openai"),
            "browser": browser_version,
            "driver": args.driver,
            "sandbox": sandbox,
        },
        "configurations": [
            {k: c.get(k) for k in ("id", "strategy", "sha256", "instructions_sha256", "model")}
            for c in configs
        ],
        "bounds": {"max_actions": 30, "max_elapsed_ms": 120_000, "timeout_ms": args.timeout_ms},
        "repeats": args.repeats,
        "runs": summaries,
        "requests_aborted_by_context_route": blocked if args.driver == "playwright" else None,
        "temporary_leftovers": leftovers,
        "evaluator_exit": evaluator.returncode,
    }
    (out / "trial.json").write_text(json.dumps(trial, indent=1, sort_keys=True) + "\n")
    if evaluator.returncode != 0:
        sys.stderr.write("evaluator failed\n")
        return 1
    shutil.rmtree(profile_root, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
