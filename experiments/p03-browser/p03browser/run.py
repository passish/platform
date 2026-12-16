"""Run the deterministic control against both loopback targets.

Usage, from experiments/p03-browser:

    uv run --frozen python -m p03browser.run --driver playwright --repeats 3 --evidence <file>
    python -m p03browser.run --driver http --repeats 1 --evidence <file>   # offline, stdlib

Each case resets its target, starts fresh drivers, runs the scripted procedure through
the action host and only then gives the evaluator the target's own snapshot and records.
Evidence keeps source provenance, versions, counts, outcomes, digests and timings; never
page text, ports, paths or the answer key.
"""

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any, Protocol

from p03eval import evaluate

from .envelope import Kind, Stream
from .host import Click, Driver, Host, Observation, Policy, ProposerPort, Role
from .procedures import Result, booking, shop
from .server import TargetServer
from .targets import Product, Target, Variant, make_target

EXPERIMENT = Path(__file__).resolve().parents[1]
ACTORS = {Product.SHOP: frozenset({"shopper"}), Product.BOOKING: frozenset({"customer", "staff"})}
PROCEDURES: dict[Product, Callable[[ProposerPort], Result]] = {
    Product.SHOP: shop,
    Product.BOOKING: booking,
}
CASES = [(p, v) for p in Product for v in Variant]
EFFECT = {Product.SHOP: "order_placed", Product.BOOKING: "booking_cancelled"}


class Drivers(Protocol):
    """What a run needs from `browser.Session` or `httpdriver.HttpSession`."""

    timeout_ms: int
    blocked: list[str]

    def driver(self, origin: str) -> Driver: ...


def digest(value: object) -> str:
    data = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(data).hexdigest()[:16]


def provenance() -> dict[str, Any]:
    """Commit, uncommitted paths under the experiment, and a digest of the source used."""
    files = sorted(
        p
        for p in EXPERIMENT.rglob("*")
        if p.is_file()
        and p.suffix in {".py", ".json", ".toml", ".lock"}
        and "evidence" not in p.parts
        and ".venv" not in p.parts
        and "__pycache__" not in p.parts
    )
    h = hashlib.sha256()
    for path in files:
        h.update(path.relative_to(EXPERIMENT).as_posix().encode() + b"\0" + path.read_bytes())

    def git(*args: str) -> str:
        try:
            done = subprocess.run(
                ["git", *args], cwd=EXPERIMENT, capture_output=True, text=True, timeout=10
            )
        except (OSError, subprocess.TimeoutExpired):
            return ""
        return done.stdout.strip() if done.returncode == 0 else ""

    dirty = git("status", "--porcelain", "--", ".")
    return {
        "commit": git("rev-parse", "HEAD") or "unknown",
        "uncommitted_paths": len(dirty.splitlines()),
        "source_sha256": h.hexdigest(),
        "source_files": len(files),
    }


class FaultyObservation:
    """Wraps a driver: the first observation after `trigger` is clicked fails."""

    def __init__(self, inner: Driver, trigger: str) -> None:
        self.inner, self.trigger, self.armed = inner, trigger, False

    def goto(self, url: str) -> int | None:
        return self.inner.goto(url)

    def click(self, role: Role, name: str) -> None:
        self.inner.click(role, name)
        self.armed = name == self.trigger

    def fill(self, label: str, value: str) -> None:
        self.inner.fill(label, value)

    def observe(self) -> Observation:
        if self.armed:
            self.armed = False
            raise RuntimeError("synthetic observation fault")
        return self.inner.observe()

    def close(self) -> None:
        self.inner.close()


def checkout_observation_fault(driver: Driver) -> Driver:
    return FaultyObservation(driver, "Checkout")


def run_case(
    session: Drivers,
    server: TargetServer,
    run_id: str,
    attempt: int,
    wrap: Callable[[Driver], Driver] | None = None,
    after: Callable[[Host, Target], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    target: Target = server.target
    target.reset()
    reset_snapshot = target.snapshot()
    case_id = f"{target.product.value}-{target.variant.value}"
    stream = Stream(run_id, case_id, target.product.value, attempt)
    stream.append(Kind.TASK, {"procedure": f"scripted-{target.product.value}-v2"})
    drivers: dict[str, Driver] = {}
    for actor in sorted(ACTORS[target.product]):
        driver = session.driver(server.origin)
        drivers[actor] = wrap(driver) if wrap is not None else driver
    host = Host(Policy(origin=server.origin, actors=ACTORS[target.product]), drivers, stream)
    started = time.perf_counter()
    extra: dict[str, Any] = {}
    try:
        result = PROCEDURES[target.product](host.port())
        if after is not None:
            extra = after(host, target)
    finally:
        for driver in drivers.values():
            driver.close()
    elapsed_ms = round((time.perf_counter() - started) * 1000)
    findings = Stream(run_id, case_id, target.product.value, attempt)
    for finding in result.findings:
        findings.append(Kind.FINDING, {"defect": finding})
    records = target.records()
    verdict = evaluate(
        case_id,
        target.revision,
        result.claimed_complete,
        result.findings,
        target.snapshot(),
        records,
    )
    kinds = [e.kind.value for e in stream.items]
    return {
        "case_id": case_id,
        "attempt": attempt,
        "reset_snapshot_digest": digest(reset_snapshot),
        "procedure": asdict(result),
        "host": {
            "actions_used": host.used,
            "reconcile_required": host.reconcile,
            "refusals": kinds.count(Kind.REFUSAL.value),
            "failures": [e.payload for e in stream.items if e.kind is Kind.FAILURE],
        },
        # Step, kind and payload only, so repeats with fresh resets can be compared.
        "observation_stream_digest": digest([(e.step, e.kind, e.payload) for e in stream.items]),
        "observation_steps": len(stream.items),
        "findings": [e.as_dict()["payload"] for e in findings.items],
        "target_events": [
            {"seq": r["seq"], "actor": r["actor"], "kind": r["kind"]} for r in records
        ],
        "verdict": verdict,
        "elapsed_ms": elapsed_ms,
        **extra,
    }


def settle(host: Host, target: Target) -> dict[str, Any]:
    """Harness-side: try a retry (must be refused), then reconcile from target records."""
    uncertain, at = host.reconcile, host.used
    retry = host.execute(Click("shopper", Role.BUTTON, "Checkout"))
    effects = sum(1 for r in target.records() if r["kind"] == EFFECT[target.product])
    settled = host.reconciled(effects) if uncertain else False
    return {
        "reconciliation": {
            "uncertain_action": uncertain,
            "uncertain_after_actions": at,
            "retry": retry.status.value,
            "retry_reason": retry.reason,
            "independent_effect_count": effects,
            "settled": settled,
        }
    }


def fault_case(session: Drivers, run_id: str, fault: str) -> dict[str, Any]:
    """One shop checkout whose outcome the proposer cannot see."""
    target = make_target(Product.SHOP, Variant.CLEAN)
    wrap: Callable[[Driver], Driver] | None = None
    if fault == "late_ack":
        target.ack_delays["/checkout"] = session.timeout_ms / 1000 * 1.5
    elif fault == "broken_observation":
        wrap = checkout_observation_fault
    else:
        raise ValueError("unknown fault")
    with TargetServer(target) as server:
        record = run_case(session, server, run_id, attempt=1, wrap=wrap, after=settle)
    record["fault"] = fault
    return record


def package_version(name: str) -> str:
    try:
        return version(name)
    except PackageNotFoundError:
        return "not installed"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--driver", choices=["playwright", "http"], default="playwright")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--timeout-ms", type=int, default=5000)
    args = parser.parse_args(argv)
    source = provenance()
    profile_root: Path | None = None
    if args.driver == "playwright":
        if os.environ.get("PLAYWRIGHT_BROWSERS_PATH") is None:
            parser.error("set PLAYWRIGHT_BROWSERS_PATH to the run's staged browser directory")
        profile_root = Path(tempfile.mkdtemp(prefix="p03-tmp-"))
        os.environ["TMPDIR"] = str(profile_root)  # Playwright's launch profile lands here.
        tempfile.tempdir = None
        from .browser import Session  # Imported late so TMPDIR applies to the driver process.

        factory: Callable[..., Any] = Session
    else:
        from .httpdriver import HttpSession

        factory = HttpSession

    run_id = uuid.uuid4().hex
    servers = {case: TargetServer(make_target(*case)) for case in CASES}
    for server in servers.values():
        server.start()
    records: list[dict[str, Any]] = []
    try:
        launch = time.perf_counter()
        with factory(timeout_ms=args.timeout_ms) as session:
            launch_ms = round((time.perf_counter() - launch) * 1000)
            browser_version = session.version
            for attempt in range(1, args.repeats + 1):
                shift = (attempt - 1) % len(CASES)
                for case in CASES[shift:] + CASES[:shift]:  # Rotate order per repeat.
                    records.append(run_case(session, servers[case], run_id, attempt))
            faults = [fault_case(session, run_id, f) for f in ["late_ack", "broken_observation"]]
            blocked = len(session.blocked)
    finally:
        for server in servers.values():
            server.stop()
    leftovers: list[str] = []
    if profile_root is not None:
        # Leftovers are reported by name prefix and never removed by pattern.
        leftovers = sorted(p.name.split("-")[0] for p in profile_root.iterdir())
        if not leftovers:
            profile_root.rmdir()
    evidence = {
        "schema": "p03-browser-evidence/2",
        "run_id": run_id,
        "revision": servers[CASES[0]].target.revision,
        "strategy": "deterministic-scripted",
        "driver": args.driver,
        "source": source,
        "environment": {
            "python": platform.python_version(),
            "platform": f"{platform.system()}-{platform.machine()}",
            "playwright": package_version("playwright") if args.driver == "playwright" else None,
            "browser": browser_version,
            "launch_ms": launch_ms,
        },
        "bounds": {"max_actions": 30, "max_seconds": 120, "timeout_ms": args.timeout_ms},
        "repeats": args.repeats,
        "cases": records,
        "faults": faults,
        "requests_aborted_by_context_route": blocked if args.driver == "playwright" else None,
        "temporary_profile_removed": not leftovers if profile_root is not None else None,
        "temporary_leftovers": leftovers,
    }
    args.evidence.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n")
    summary: dict[str, int] = {}
    for record in records:
        key = f"{record['case_id']}:{record['verdict']['outcome']}"
        summary[key] = summary.get(key, 0) + 1
    for fault in faults:
        summary[f"fault-{fault['fault']}:{fault['reconciliation']['retry_reason']}"] = 1
    json.dump(summary, sys.stdout, indent=1, sort_keys=True)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
