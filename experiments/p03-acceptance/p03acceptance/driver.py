"""Acceptance driver: gates, staging, one case at a time on the frozen host, evaluation.

    python -m p03acceptance.driver control    --cases FILE --sha256 HEX --run-dir DIR \\
        --config ../p03-agent/configs/scripted.json [--repeats 1] [--ack-delay /checkout=1.5]
    python -m p03acceptance.driver acceptance --commitment commitments/reviewed-1.json \\
        --cases FILE --approval FILE --run-dir DIR --config ...

The driver process is the host. It runs the frozen ``host.run_case`` unchanged and never
opens the case set, the evaluator plan, the fixtures or the target records. Three
processes keep those apart: the stager before the cases, the target process during each
case, and the evaluator after all of them.

For the duration of a run it substitutes two bindings in its own process. It does not
edit any file:

- ``host.TargetProcess`` → ``FreshTargetProcess``, which starts the acceptance target
  process. ``CaseSpec.variant`` carries the opaque fixture reference.
- ``host.sandbox_profile`` → ``boundary.profile_factory(frozen, deny_write)``, the frozen
  read profile plus write denials.

Gates, all checked before any target, browser or candidate starts:

- **Host side** (``preflight``):
    - the frozen manifest, with no drift in the bound files;
    - no change against the frozen commit in the frozen trees;
    - in acceptance mode, an approved and unexecuted commitment bound to this freeze,
      plus an execution approval for the same digest that lists every requested strategy
      and the driver;
    - in control mode, the scripted strategy only;
    - the HTTP driver only;
    - a candidate interpreter outside the repository;
    - a new run directory outside the repository;
    - the boundary probe, with every forbidden read, write and connection denied.
- **Evaluator side** (``stage.py``): digest, schema for the mode, store location and
  ``withheld_gaps``.
"""

import argparse
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import sysconfig
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import boundary, freeze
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
        return [] if strategies == {"scripted"} else ["control_allows_scripted_only"]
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
    return targets, deny, deny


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
        problems.append("inference_not_available_in_this_driver")
    problems += approval_problems(request, strategies, manifest)
    if request.driver != "http":
        problems.append("browser_not_approved")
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
                profile(deny_read, None), python, targets, ("write_own_workspace",)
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


def run(request: Request) -> dict[str, Any]:
    """Preflight, stage, every case, evaluate. Returns a summary without private values."""
    problems = preflight(request)
    if problems:
        return {"executed": False, "problems": problems}
    run_dir = request.run_dir.resolve()
    configs = [trial.load_config(p) for p in request.configs]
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
    schedule = json.loads((run_dir / "host/schedule.json").read_text())
    by_config = {c["id"]: c for c in configs}
    _, deny_read, deny_write = probe_targets(request)
    summaries = []
    with substituted(deny_write):
        for item in sorted(schedule, key=lambda r: r["order"]):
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
            with HttpSession(timeout_ms=request.timeout_ms) as session:
                record = host.run_case(
                    spec,
                    by_config[item["configuration"]],
                    session,
                    python,
                    run_dir / "host",
                    run_dir / "evaluator" / "records",
                    deny_read,
                    None,
                    True,
                )
            summaries.append(
                {
                    "run_id": item["run_id"],
                    "configuration": item["configuration"],
                    "runner_stop": record["outcome"]["status"],
                    "proposer_stop": record["proposer"]["stop_reason"],
                    "contract_check": record["contract_check"],
                    "raw_values_exported": record["telemetry"].get("raw_values_exported"),
                }
            )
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
    summary = {
        "executed": True,
        "mode": request.mode,
        "runs": summaries,
        "evaluator_exit": evaluator.returncode,
        "evaluator_stderr_tail": evaluator.stderr[-400:] if evaluator.returncode else "",
    }
    (run_dir / "driver.json").write_text(json.dumps(summary, indent=1) + "\n")
    return summary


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
    )
    result = run(request)
    print(
        json.dumps(
            {k: v for k, v in result.items() if k != "runs"} | {"runs": len(result.get("runs", []))}
        )
    )
    return 0 if result.get("executed") and result.get("evaluator_exit") == 0 else 1


if __name__ == "__main__":
    os.umask(0o077)
    sys.exit(main())
