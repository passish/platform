"""Run the deterministic control against both loopback targets in a real browser.

Usage, from experiments/p03-browser with staged browsers (see README):

    uv run --frozen python -m p03browser.run --repeats 3 --evidence <file>

Each case resets its target, starts fresh browser contexts, runs the scripted procedure
through the action host and only then gives the evaluator the target's own snapshot and
records. Evidence keeps versions, counts, outcomes, digests and timings; never page text,
ports, paths or the answer key.
"""

import argparse
import hashlib
import json
import os
import platform
import sys
import tempfile
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict
from importlib.metadata import version
from pathlib import Path
from typing import Any

from p03eval import evaluate

from .envelope import Kind, Stream
from .host import Driver, Host, Policy
from .procedures import Result, booking, shop
from .server import TargetServer
from .targets import Product, Target, Variant, make_target

ACTORS = {Product.SHOP: frozenset({"shopper"}), Product.BOOKING: frozenset({"customer", "staff"})}
PROCEDURES: dict[Product, Callable[[Host], Result]] = {
    Product.SHOP: shop,
    Product.BOOKING: booking,
}
CASES = [(p, v) for p in Product for v in Variant]


def digest(value: object) -> str:
    data = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(data).hexdigest()[:16]


def run_case(
    session: Any,  # noqa: ANN401 - browser.Session; kept untyped so tests can pass a fake.
    server: TargetServer,
    run_id: str,
    attempt: int,
) -> dict[str, Any]:
    target: Target = server.target
    target.reset()
    reset_snapshot = target.snapshot()
    case_id = f"{target.product.value}-{target.variant.value}"
    stream = Stream(run_id, case_id, target.product.value, attempt)
    stream.append(Kind.TASK, {"procedure": f"scripted-{target.product.value}-v1"})
    drivers: dict[str, Driver] = {a: session.driver(server.origin) for a in ACTORS[target.product]}
    policy = Policy(origin=server.origin, actors=ACTORS[target.product])
    host = Host(policy, drivers, stream)
    started = time.perf_counter()
    try:
        result = PROCEDURES[target.product](host)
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
    }


def late_ack_case(session: Any, run_id: str) -> dict[str, Any]:  # noqa: ANN401
    """Commit succeeds but the browser never sees the acknowledgement in time."""
    target = make_target(Product.SHOP, Variant.CLEAN)
    target.ack_delays["/checkout"] = session.timeout_ms / 1000 * 1.5
    with TargetServer(target) as server:
        record = run_case(session, server, run_id, attempt=1)
    committed = any(e["kind"] == "order_placed" for e in record["target_events"])
    # Reconciliation reads the target's own records; the procedure is not asked to retry.
    record["reconciliation"] = {
        "uncertain_action": record["host"]["reconcile_required"],
        "uncertain_after_actions": record["host"]["actions_used"],
        "target_says": "committed" if committed else "not_committed",
        "retried": False,
    }
    return record


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--timeout-ms", type=int, default=5000)
    args = parser.parse_args(argv)
    if os.environ.get("PLAYWRIGHT_BROWSERS_PATH") is None:
        parser.error("set PLAYWRIGHT_BROWSERS_PATH to the run's staged browser directory")
    profile_root = Path(tempfile.mkdtemp(prefix="p03-tmp-"))
    os.environ["TMPDIR"] = str(profile_root)  # Playwright's launch profile lands here.
    tempfile.tempdir = None
    from .browser import Session  # Imported late so TMPDIR applies to the driver process.

    run_id = uuid.uuid4().hex
    servers = {case: TargetServer(make_target(*case)) for case in CASES}
    for server in servers.values():
        server.start()
    records: list[dict[str, Any]] = []
    try:
        launch = time.perf_counter()
        with Session(timeout_ms=args.timeout_ms) as session:
            launch_ms = round((time.perf_counter() - launch) * 1000)
            browser_version = session.version
            for attempt in range(1, args.repeats + 1):
                shift = (attempt - 1) % len(CASES)
                for case in CASES[shift:] + CASES[:shift]:  # Rotate order per repeat.
                    records.append(run_case(session, servers[case], run_id, attempt))
            late = late_ack_case(session, run_id)
            blocked = len(session.blocked)
    finally:
        for server in servers.values():
            server.stop()
    # Leftovers are reported by name prefix and never removed by pattern.
    leftovers = sorted(p.name.split("-")[0] for p in profile_root.iterdir())
    profile_clean = not leftovers
    if profile_clean:
        profile_root.rmdir()
    evidence = {
        "schema": "p03-browser-evidence/1",
        "run_id": run_id,
        "revision": "p03-browser-v1",
        "strategy": "deterministic-scripted",
        "environment": {
            "python": platform.python_version(),
            "platform": f"{platform.system()}-{platform.machine()}",
            "playwright": version("playwright"),
            "browser": f"chromium-headless-shell {browser_version}",
            "launch_ms": launch_ms,
        },
        "bounds": {"max_actions": 30, "max_seconds": 120, "timeout_ms": args.timeout_ms},
        "repeats": args.repeats,
        "cases": records,
        "late_ack": late,
        "blocked_requests": blocked,
        "temporary_profile_removed": profile_clean,
        "temporary_leftovers": leftovers,
    }
    args.evidence.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n")
    summary: dict[str, int] = {}
    for record in records:
        key = f"{record['case_id']}:{record['verdict']['outcome']}"
        summary[key] = summary.get(key, 0) + 1
    json.dump(summary, sys.stdout, indent=1, sort_keys=True)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
