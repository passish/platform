"""#93 pilot driver: one synthetic smoke request, then one shop and one booking defect.

    python -I p03codex/pilot.py --work PRIVATE_DIR --backend codex --model MODEL \\
        --driver playwright --evidence OUT.json

Phases run in order, each with its own relay process and request budget (smoke 1, shop
9, booking 10); the shared ledger caps the total at 20 hosted requests. A phase starts
only when no earlier phase halted on a provider failure. The cases reuse the #85 host,
candidate (``direct`` strategy, prompt B), browser targets and evaluator bridge without
modification, through ``p03agent.trial`` with ``configs/codex-b.json``.

The work directory must be outside the repository; it is the only place written apart
from the curated evidence file.

The hosted backend runs only with the macOS sandbox for the relay and the candidate:
it is refused when ``sandbox-exec`` is missing or ``--no-sandbox`` is given, before the
work directory or any relay exists. The stub backend stays portable and records whether
the sandbox was used.

Evidence is written whatever happens. Its ``integrity`` block covers execution only:
every required phase ran, no provider halt, relay refusal or phase error, each trial
and its evaluator exited 0, and each case has a verdict, a valid contract check and no
raw telemetry values. The exit status is 0 only when integrity is complete. Model
performance (findings, claims, claim mismatches, invalid output) is recorded per case
and never changes the exit status.
"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from p03codex.allowlist import AGENT, EXPERIMENT, REPO, load_candidate, public_tasks  # noqa: E402

EVIDENCE_SCHEMA = "p03-codex-pilot/1"
CONFIG = EXPERIMENT / "configs" / "codex-b.json"
RELAY = EXPERIMENT / "p03codex" / "relay.py"
PHASES = (("smoke", None, 1), ("shop", "shop", 9), ("booking", "booking", 10))
MIN_FREE_BYTES = 20 * 1024**3
SANDBOX_EXEC = Path("/usr/bin/sandbox-exec")
REQUIRED_PHASES = tuple(p for p, _, _ in PHASES)
CASE_TIMEOUT_S = 600


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_digest() -> str:
    h = hashlib.sha256()
    for path in sorted(EXPERIMENT.rglob("*")):
        if (
            path.is_file()
            and path.suffix in {".py", ".json", ".md"}
            and "evidence" not in path.parts
        ):
            if "__pycache__" in path.parts:
                continue
            h.update(path.relative_to(EXPERIMENT).as_posix().encode() + b"\0" + path.read_bytes())
    return h.hexdigest()


def relay_profile(home: Path) -> str:
    """Relay sandbox: the Codex CLI login directory can be read but never written."""
    return f'(version 1)(allow default)(deny file-write* (subpath "{(home / ".codex").resolve()}"))'


class RelayProcess:
    def __init__(
        self, args: argparse.Namespace, phase: str, budget: int, stub: list[str] | None
    ) -> None:
        self.dir = args.work / "relay" / phase
        self.dir.mkdir(parents=True)
        port_file = self.dir / "port"
        argv = [
            args.python,
            "-I",
            str(RELAY),
            "--backend",
            args.backend,
            "--model",
            args.model,
            "--ledger",
            str(args.work / "ledger.jsonl"),
            "--port-file",
            str(port_file),
            "--budget",
            str(budget),
            "--phase",
            phase,
        ]
        if stub is not None:
            (self.dir / "stub.json").write_text(json.dumps(stub))
            argv += ["--stub-script", str(self.dir / "stub.json")]
        home = Path.home()
        env = {
            "PATH": "/usr/bin:/bin",
            "HOME": str(home),  # The provider finds the standard CLI login from here itself.
            "TMPDIR": str(self.dir),
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYDANTIC_AI_NO_VERSION_CHECK": "1",
            "DO_NOT_TRACK": "1",
            "OTEL_SDK_DISABLED": "true",
        }
        if args.sandbox:
            argv = [str(SANDBOX_EXEC), "-p", relay_profile(home), *argv]
        self.stderr = (self.dir / "stderr").open("wb")
        self.proc = subprocess.Popen(argv, env=env, stdout=subprocess.DEVNULL, stderr=self.stderr)  # noqa: S603
        deadline = time.monotonic() + 60
        while not port_file.exists() or not port_file.read_text():
            if self.proc.poll() is not None or time.monotonic() > deadline:
                self.stop()
                raise RuntimeError("relay did not start")
            time.sleep(0.05)
        self.port = int(port_file.read_text())
        self.base_url = f"http://127.0.0.1:{self.port}/v1"

    def stop(self) -> int | None:
        self.proc.terminate()
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=10)
        self.stderr.close()
        return self.proc.returncode


def smoke(relay: RelayProcess, config: dict[str, Any]) -> dict[str, Any]:
    """One allowlisted request: the candidate's own first shop request, no browser."""
    candidate = load_candidate()
    task = public_tasks()["shop"]
    instructions = (AGENT / config["instructions_file"]).read_text()
    model = config["model"]
    body = {
        "model": model["name"],
        "messages": candidate.messages({"instructions": instructions}, task, {"history": []}),
        "max_tokens": candidate.MAX_OUTPUT_TOKENS,
        "temperature": model["temperature"],
        "top_p": model["top_p"],
        "top_k": model["top_k"],
        "seed": 1,
    }
    request = urllib.request.Request(
        relay.base_url + "/chat/completions",
        data=json.dumps(body).encode(),
        headers={"content-type": "application/json"},
    )
    started = time.monotonic()
    try:
        with urllib.request.urlopen(request, timeout=70) as response:  # noqa: S310 - loopback
            reply = json.loads(response.read(1_000_000))
        status = 200
    except urllib.error.HTTPError as error:
        status, reply = error.code, None
    except (urllib.error.URLError, OSError):
        status, reply = 0, None
    wall = round((time.monotonic() - started) * 1000)
    result: dict[str, Any] = {"http_status": status, "wall_ms": wall}
    if reply is not None:
        text = reply["choices"][0]["message"]["content"] or ""
        output = candidate.validate_output(task, candidate.parse_json_object(text))
        result["typed_output"] = (
            "invalid" if output is None else ("finish" if "finish" in output else "action")
        )
        if output is not None and "action" in output:
            result["action"] = output["action"]
    return result


def run_case(args: argparse.Namespace, relay: RelayProcess, product: str) -> tuple[Path, int]:
    out = args.work / "runs" / product
    argv = [
        args.python,
        "-m",
        "p03agent.trial",
        "--out",
        str(out),
        "--driver",
        args.driver,
        "--repeats",
        "1",
        "--config",
        str(CONFIG),
        "--product",
        product,
        "--variant",
        "defect",
        "--model-base-url",
        relay.base_url,
        "--label",
        f"p03-codex-{product}",
    ]
    if not args.sandbox:
        argv.append("--no-sandbox")
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(args.work / "home"),
        "TMPDIR": str(args.work / "tmp"),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYDANTIC_AI_NO_VERSION_CHECK": "1",
        "DO_NOT_TRACK": "1",
        "OTEL_SDK_DISABLED": "true",
    }
    if os.environ.get("PLAYWRIGHT_BROWSERS_PATH"):
        env["PLAYWRIGHT_BROWSERS_PATH"] = os.environ["PLAYWRIGHT_BROWSERS_PATH"]
    if args.driver == "http":
        env["PYTHONPATH"] = os.pathsep.join(sys.path[1:])
    (args.work / "home").mkdir(exist_ok=True)
    (args.work / "tmp").mkdir(exist_ok=True)
    log = (args.work / f"trial-{product}.log").open("wb")
    try:
        done = subprocess.run(  # noqa: S603
            argv, cwd=AGENT, env=env, stdout=log, stderr=log, timeout=CASE_TIMEOUT_S, check=False
        )
    finally:
        log.close()
    return out, done.returncode


def curate(run: Path) -> dict[str, Any]:
    """Run facts that carry no message text, reply text, identifiers or local paths."""
    trial = json.loads((run / "trial.json").read_text())
    verdicts = json.loads((run / "evaluator" / "verdicts.json").read_text())
    [verdict] = verdicts["verdicts"]
    [record_path] = sorted((run / "host").glob("*.host.json"))
    record = json.loads(record_path.read_text())
    proposer = record["proposer"]
    invalid = proposer.get("invalid_output")
    keep = ("index", "answer", "requests", "latency_ms", "input_tokens", "output_tokens", "wall_ms")
    return {
        "product": verdict["product"],
        "variant": verdict["variant"],
        "configuration": record["configuration"],
        "configuration_sha256": record["configuration_sha256"],
        "runner_stop": record["outcome"]["status"],
        "proposer_stop": proposer["stop_reason"],
        "report": proposer["report"],
        "invalid_output_category": invalid.get("category") if isinstance(invalid, dict) else None,
        "actions": [
            {"step": e["step"], "action": e["payload"]["action"], "args": e["payload"]["args"]}
            for e in record["runner_output"]
            if e["kind"] == "action"
        ],
        "observations": [e["payload"]["status"] for e in record["runner_input"][1:]],
        "requests": [{k: r[k] for k in keep if k in r} for r in proposer["requests"]],
        "wall_ms": record["wall_ms"],
        "contract_check": record["contract_check"],
        "telemetry_raw_values_exported": record["telemetry"].get("raw_values_exported"),
        "browser_failures": len(record["browser"]["failures"]),
        "verdict": {
            k: verdict.get(k)
            for k in ("status", "findings", "counts", "claimed_complete", "claim_mismatch")
            if k in verdict
        },
        "bridge_counts": verdict.get("bridge_counts"),
        "evaluator_exit": trial["evaluator_exit"],
        "environment": trial["environment"],
        "bounds": trial["bounds"],
        "agent_experiment_sha256": trial["source"]["experiment_sha256"],
        "temporary_leftovers": trial["temporary_leftovers"],
    }


def wait(path: Path, limit_s: float = 3600) -> bool:
    deadline = time.monotonic() + limit_s
    while not path.exists():
        if time.monotonic() > deadline:
            return False
        time.sleep(2)
    return True


def ledger_lines(work: Path) -> list[dict[str, Any]]:
    path = work / "ledger.jsonl"
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text().splitlines() if x]


def run_phase(
    args: argparse.Namespace,
    phase: str,
    product: str | None,
    budget: int,
    stubs: dict[str, list[str]],
    config: dict[str, Any],
) -> dict[str, Any]:
    """One phase; any failure becomes a fixed ``error`` category in the entry, not a crash."""
    entry: dict[str, Any] = {"phase": phase, "budget": budget}
    try:
        relay = RelayProcess(args, phase, budget, stubs.get(phase) if stubs else None)
    except (RuntimeError, OSError):
        return entry | {"error": "relay_not_started"}
    try:
        if product is None:
            entry |= smoke(relay, config)
        else:
            try:
                run, code = run_case(args, relay, product)
            except subprocess.TimeoutExpired:
                entry["error"] = "trial_timeout"
            else:
                entry["trial_exit"] = code
                try:
                    entry["case"] = curate(run)
                except (OSError, ValueError, KeyError, TypeError):
                    entry["error"] = "evidence_missing"
    finally:
        entry["relay_exit"] = relay.stop()
    entry["ledger"] = [x for x in ledger_lines(args.work) if x.get("phase") == phase]
    return entry


def integrity(phases: list[dict[str, Any]]) -> dict[str, Any]:
    """Execution integrity only. Findings, claims and invalid output are not judged here."""
    problems: list[str] = []
    seen = {p["phase"]: p for p in phases}
    for name in REQUIRED_PHASES:
        entry = seen.get(name)
        if entry is None or "skipped" in entry:
            problems.append(f"{name}:skipped")
            continue
        if "error" in entry:
            problems.append(f"{name}:{entry['error']}")
        ledger = entry.get("ledger", [])
        if any(x.get("halt") for x in ledger):
            problems.append(f"{name}:provider_halt")
        if any(
            str(x.get("outcome", "")).startswith(("refused_", "budget_", "halted")) for x in ledger
        ):
            problems.append(f"{name}:relay_refusal")
        if name == "smoke":
            if entry.get("http_status") != 200:
                problems.append("smoke:not_ok")
            continue
        if entry.get("trial_exit") not in (None, 0):
            problems.append(f"{name}:trial_exit")
        case = entry.get("case")
        if case is None:
            if "error" not in entry:
                problems.append(f"{name}:evidence_missing")
            continue
        if case.get("evaluator_exit") != 0:
            problems.append(f"{name}:evaluator_failed")
        if case.get("verdict", {}).get("status") not in ("complete", "inconclusive"):
            problems.append(f"{name}:verdict_missing")
        if case.get("contract_check") != "ok":
            problems.append(f"{name}:contract_check")
        if case.get("telemetry_raw_values_exported") != 0:
            problems.append(f"{name}:telemetry_raw_values")
    return {"complete": not problems, "problems": problems}


def performance(phases: list[dict[str, Any]]) -> dict[str, Any]:
    """Model behavior as measured; reported beside integrity, never folded into it."""
    out: dict[str, Any] = {}
    for entry in phases:
        case = entry.get("case")
        if case is None:
            continue
        verdict = case.get("verdict", {})
        out[entry["phase"]] = {
            "proposer_stop": case.get("proposer_stop"),
            "invalid_output_category": case.get("invalid_output_category"),
            "findings": verdict.get("findings"),
            "matched_defects": verdict.get("counts", {}).get("matched_defects"),
            "claimed_complete": verdict.get("claimed_complete"),
            "claim_mismatch": verdict.get("claim_mismatch"),
        }
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--backend", choices=["codex", "stub"], required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--driver", choices=["playwright", "http"], default="playwright")
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument("--no-sandbox", dest="sandbox", action="store_false")
    parser.add_argument("--stub-scripts", type=Path, default=None)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument(
        "--wait-for",
        type=Path,
        default=None,
        help="hold after the smoke until this file exists (browser slot coordination), max 1 h",
    )
    args = parser.parse_args(argv)
    if args.backend == "codex":
        # Checked before the work directory, a relay or any request exists.
        if not args.sandbox:
            parser.error("the hosted backend requires the sandbox; --no-sandbox is refused")
        if not SANDBOX_EXEC.exists():
            parser.error("the hosted backend requires macOS sandbox-exec, which is unavailable")
    args.work = args.work.resolve()
    if args.work.is_relative_to(REPO.resolve()):
        parser.error("--work must be outside the repository")
    args.work.mkdir(parents=True, exist_ok=False)
    free = shutil.disk_usage(args.work).free
    if free < MIN_FREE_BYTES:
        parser.error("less than 20 GiB free")
    args.sandbox = args.sandbox and SANDBOX_EXEC.exists()  # Stub only: portable.
    if args.driver == "playwright" and not os.environ.get("PLAYWRIGHT_BROWSERS_PATH"):
        parser.error("set PLAYWRIGHT_BROWSERS_PATH to the pilot's staged browser directory")
    stubs = json.loads(args.stub_scripts.read_text()) if args.stub_scripts else {}
    config = json.loads(CONFIG.read_text())
    if config["model"]["name"] != args.model:
        parser.error("--model must match configs/codex-b.json")

    phases: list[dict[str, Any]] = []
    try:
        stopped = None
        for phase, product, budget in PHASES:
            if stopped is not None:
                phases.append({"phase": phase, "skipped": f"after_{stopped}"})
                continue
            if product is not None and args.wait_for is not None and not wait(args.wait_for):
                phases.append({"phase": phase, "skipped": "browser_slot_not_granted"})
                stopped = "browser_slot_not_granted"
                continue
            entry = run_phase(args, phase, product, budget, stubs, config)
            phases.append(entry)
            if any(x.get("halt") for x in entry["ledger"]):
                stopped = phase + "_provider_failure"
            elif "error" in entry:
                stopped = phase + "_" + entry["error"]
            elif product is None and entry.get("http_status") != 200:
                stopped = phase + "_failed"
    finally:
        # Written on every path, including an unexpected exception above.
        evidence = {
            "schema": EVIDENCE_SCHEMA,
            "date_utc": time.strftime("%Y-%m-%d", time.gmtime()),
            "backend": args.backend,
            "requested_model": args.model,
            "driver": args.driver,
            "sandbox": args.sandbox,
            "source": {
                "codex_experiment_sha256": source_digest(),
                "config_sha256": sha256_file(CONFIG),
                "candidate_sha256": sha256_file(AGENT / "p03agent" / "candidate.py"),
                "instructions_sha256": sha256_file(AGENT / config["instructions_file"]),
            },
            "budgets": {"total_cap": 20, "phases": {p: b for p, _, b in PHASES}},
            "hosted_attempts": sum(1 for x in ledger_lines(args.work) if x.get("attempted")),
            "phases": phases,
            "integrity": integrity(phases),
            "performance": performance(phases),
        }
        args.evidence.write_text(json.dumps(evidence, indent=1, sort_keys=True) + "\n")
    return 0 if evidence["integrity"]["complete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
