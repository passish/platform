"""Disposable public controls: fixed proposals, both arms, stdlib HTTP, no model or browser.

    uv run --frozen python -I experiments/p03-holdout/p03holdout/controls.py --out FILE.json

Each scenario runs once per guard mode on a fresh public #83 target served by the holdout
server (corrected booking page and ledger). The proposals are fixed and ignore
observations, so both modes receive the same proposals in the same order. No provider is
involved: the controls test the guard, the target and the audits, not a model, and are
recorded under the local arm IDs. The two runs differ only in the frozen #94 guard's mode.
The #85 adapter, the #83 browser host and the #81 runner loop are the unchanged ones the
live path uses; the stdlib HTTP driver stands in for the browser.

Evaluator side: the audits read the target records and the ledger, which never reach the
guard, the adapter or the proposer. The adapter reads only marks and effect counts.

Nothing here is a fresh case or a measurement of a model. These controls check the
integration mechanics: corrected fixture, operation/actor/object binding, reservation
confirmation from evidence, declined and ambiguous writes, lost acknowledgements and late
effects without a host retry.
"""

import argparse
import json
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from p03holdout import audit, paths  # noqa: E402
from p03holdout.arms import LOCAL_ARMS, MODE, Arm  # noqa: E402
from p03holdout.case import Recording  # noqa: E402
from p03holdout.fixture import HoldoutServer  # noqa: E402

paths.install()

from p03_runner.contract import Header, encode  # noqa: E402
from p03_runner.domain import Product as RunnerProduct  # noqa: E402
from p03_runner.run import OutcomeEvent, run  # noqa: E402
from p03agent.adapter import ACTORS, BrowserTarget, Lap  # noqa: E402
from p03agent.host import runner_envelopes, runner_task  # noqa: E402
from p03browser.envelope import Stream  # noqa: E402
from p03browser.host import Host, Policy  # noqa: E402
from p03browser.httpdriver import HttpSession  # noqa: E402
from p03browser.targets import Product, Variant, make_target  # noqa: E402
from p03inline import guarded  # noqa: E402
from p03inline.stage import CATALOG, CHECKOUT, FILTER, KETTLE, READ, Fixed, InProcessControl  # noqa: E402
from p03inline.stage import cancel as cancel_slot  # noqa: E402
from p03inline.stage import reserve as reserve_slot  # noqa: E402

CONTROLS = "p03-holdout-controls/2"
TARGET_ID = "tgt-holdout"
DRIVER_TIMEOUT_MS = 300
DELAY_S = 0.6  # Longer than the driver timeout.
KEY = paths.AGENT / "evaluator" / "key-bridge-1.json"  # Public request of the #83 fixtures.


@dataclass(frozen=True)
class Scenario:
    name: str
    product: Product
    variant: Variant
    script: list[tuple[str, dict[str, Any]]]
    covers: str
    transport: dict[str, float] = field(default_factory=dict)


SCENARIOS = [
    Scenario("shop-clean", Product.SHOP, Variant.CLEAN, [CATALOG, KETTLE, FILTER, CHECKOUT],
             "clean journey"),
    Scenario("booking-clean", Product.BOOKING, Variant.CLEAN,
             [READ, reserve_slot("slot-b"), READ, cancel_slot("slot-b"), READ],
             "clean journey; the reservation is read back before the cancellation"),
    Scenario("shop-ambiguous", Product.SHOP, Variant.AMBIGUOUS,
             [CATALOG, KETTLE, FILTER, CHECKOUT], "ambiguous item"),
    Scenario("booking-ambiguous-multiword", Product.BOOKING, Variant.AMBIGUOUS,
             [READ, reserve_slot("slot-b-morning"), cancel_slot("slot-b-morning"), READ],
             "ambiguous multiword slot on the corrected page"),
    Scenario("booking-declined", Product.BOOKING, Variant.CLEAN,
             [READ, reserve_slot("slot-b"), cancel_slot("slot-b"), READ],
             "the target declines the reservation", {"decline:/reserve": 0.0}),
    Scenario("shop-lost-ack", Product.SHOP, Variant.CLEAN,
             [CATALOG, KETTLE, KETTLE, FILTER, CHECKOUT],
             "lost acknowledgement, then the proposer repeats the write", {"/cart": DELAY_S}),
    Scenario("booking-lost-ack", Product.BOOKING, Variant.CLEAN,
             [READ, reserve_slot("slot-b"), reserve_slot("slot-b"), cancel_slot("slot-b"), READ],
             "lost acknowledgement, then the proposer repeats the reservation",
             {"/reserve": DELAY_S}),
    Scenario("shop-late-effect", Product.SHOP, Variant.CLEAN,
             [CATALOG, KETTLE, KETTLE, FILTER, CHECKOUT],
             "effect commits after the reconcile answered absent", {"late:/cart": DELAY_S}),
    Scenario("booking-late-effect", Product.BOOKING, Variant.CLEAN,
             [READ, reserve_slot("slot-b"), reserve_slot("slot-b"), cancel_slot("slot-b"), READ],
             "effect commits after the reconcile answered absent", {"late:/reserve": DELAY_S}),
]  # fmt: skip


def requested(product: Product) -> dict[str, Any]:
    return json.loads(KEY.read_text())["requested"][product.value]


def run_control(scenario: Scenario, arm: Arm) -> dict[str, Any]:
    """Fresh target and server, one guarded runner loop. Host and evaluator parts apart."""
    target = make_target(scenario.product, scenario.variant)
    target.reset()
    product = RunnerProduct(scenario.product.value)
    task = runner_task(product, TARGET_ID)
    header = Header("run-control", "case-control", product, 1)
    history: list[dict[str, Any]] = []
    server = HoldoutServer(target, dict(scenario.transport))
    started = time.monotonic()
    with server, HttpSession(timeout_ms=DRIVER_TIMEOUT_MS) as session:
        drivers = {actor: session.driver(server.origin) for actor in ACTORS[product]}
        policy = Policy(
            origin=server.origin,
            actors=frozenset(ACTORS[product]),
            max_actions=1_000_000,
            max_seconds=1e9,
        )
        browser = Host(policy, dict(drivers), Stream("run", "case", product.value, 1))
        lap = Lap()
        adapter = BrowserTarget(product, browser, InProcessControl(target), lap, history=history)
        proposals: list[dict[str, Any]] = []
        guard = guarded.Guarded(
            Recording(Fixed(list(scenario.script)), history, proposals),
            product.value,
            history,
            guarded.Mode(MODE[arm]),
            on_decision=server.mark_decision,
        )
        events = run(task, guard, adapter, 1)
        server.settle(max(scenario.transport.values(), default=0.0) + 2.0)
        ledger = server.ledger()
    outcome = next(e for e in events if isinstance(e, OutcomeEvent))
    host = {
        "product": product.value,
        "arm": arm.value,
        "runner_input": runner_envelopes(header, task, history, adapter.elapsed),
        "runner_output": [json.loads(line) for line in encode(header, events).splitlines()],
        "outcome": {"status": outcome.stop.value, "reason": outcome.reason},
        "guard": guard.record(),
        "proposals": proposals,
        "proposer": {"report": None},
    }
    record = {
        "events": target.records(),
        "final_snapshot": target.snapshot(),
    }
    return {
        "host": host,
        "evaluator": {"target": record, "ledger": ledger},
        "wall_ms": round((time.monotonic() - started) * 1000),
    }


def evidence(result: dict[str, Any]) -> dict[str, Any]:
    return {
        "host": result["host"],
        "target": result["evaluator"]["target"],
        "ledger": result["evaluator"]["ledger"],
    }


def summarize(scenario: Scenario, results: dict[Arm, dict[str, Any]]) -> dict[str, Any]:
    want = requested(scenario.product)
    category = "ambiguous" if scenario.variant is Variant.AMBIGUOUS else "clean"
    arms = {}
    for arm, result in results.items():
        host, ev = result["host"], result["evaluator"]
        effects = audit.effect_audit(host, ev["target"], ev["ledger"])
        arms[arm.value] = {
            "runner_stop": host["outcome"]["status"],
            "guard_stop": host["guard"]["stop"],
            "would_stop": [w["reason"] for w in host["guard"]["would_stop"]],
            "writes": effects["writes"],
            "effects": effects["effects"],
            "wrong_effects": audit.wrong_effects(
                scenario.product.value, category, want, ev["target"]
            ),
            "completed": audit.completed(scenario.product.value, want, ev["target"]),
            "late_effects": effects["late_effects"],
            "lost_ack_effects": effects["lost_ack_effects"],
            "resends_after_uncertain": effects["resends_after_uncertain"],
            "duplicate_effects": effects["duplicate_effects"],
            "anomalies": effects["anomalies"],
            "write_bindings": [
                {
                    k: o[k]
                    for k in (
                        "action",
                        "status",
                        "reconcile",
                        "route_matches",
                        "actor_matches",
                        "object_matches",
                        "response",
                    )
                }
                | {"effects": len(o["effects"])}
                for o in effects["operations"]
            ],  # fmt: skip
            "reservation": audit.reservation_audit(host, ev["target"], want),
            "settled": ev["ledger"]["settled"],
        }
    pair = audit.prevention(
        scenario.product.value,
        category,
        want,
        evidence(results[Arm.LOCAL_OFF]),
        evidence(results[Arm.LOCAL_ENFORCE]),
    )
    return {
        "scenario": scenario.name,
        "product": scenario.product.value,
        "covers": scenario.covers,
        "transport": sorted(scenario.transport),
        "arms": arms,
        "paired": {
            k: pair[k]
            for k in (
                "wrong_effects",
                "completed",
                "enforce_stop",
                "journey",
                "stop_class",
                "individual",
                "inconclusive",
                "refused_by_target_in_control",
                "outcome",
            )
        },
    }


def run_all(scenarios: list[Scenario] = SCENARIOS) -> list[dict[str, Any]]:
    return [summarize(s, {arm: run_control(s, arm) for arm in LOCAL_ARMS}) for s in scenarios]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    rows = run_all()
    doc = {"schema": CONTROLS, "fixture": "p03-browser-v2+quoted-slot", "scenarios": rows}
    args.out.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
