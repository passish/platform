"""Dependency regression probes for p04-decision-expiry-1.1 (#129).

Each probe builds a hand-made plan whose dependent subject is a text, choice or
numeric slot, applies public decisions and passes the plan through ``guarded_run``
with a counting port double. A text or choice slot has no numeric pin. Every probe
reports the gate, the hold reasons and the number of port calls. The probes use only
the public API that revisions 1 and 1.1 share. They construct no synthetic target and
cause no external effect.

Revision 1.1 must pause each ``lapsed`` probe with zero port calls and let every
control reach the port. The recorded results of revision 1 are history.

Usage from the repository root::

    uv run --frozen python -m experiments.p04_decision_expiry.regressions
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from experiments.p04_clarification.gate import guarded_run
from experiments.p04_clarification.model import Rule
from experiments.p04_decision_expiry.ledger import Decisions
from experiments.p04_decision_expiry.mapping import repin
from experiments.p04_decision_expiry.view import DecisionView
from experiments.p04_discovery.knowledge import Bound, Knowledge
from experiments.p04_discovery.port import Locator, Observation, Profile
from experiments.p04_learning.claims import Scope
from experiments.p04_learning.procedures import Procedure, Step
from experiments.p04_replay.plan import Plan, Slot, SlotKind
from experiments.p04_replay.replay import Replayer, Request

__all__ = ["PROBES", "Probe", "probe_all"]

SCOPE = Scope("tenant-probe-a", "product-probe-a")
OWNER = "owner-a"
NOTE = "field:/items/{id}/order#note"
COLOUR = "field:/items/{id}/order#colour"
COUNT = "field:/items/{id}/order#count"
OTHER_NOTE = "field:/notes/new#text"
MAX3 = Rule(Bound.MAX, 3)
_SLOTS = {
    NOTE: (SlotKind.TEXT, "hello", None),
    COLOUR: (SlotKind.CHOICE, "red", 0),
    COUNT: (SlotKind.NUMBER, "2", None),
    OTHER_NOTE: (SlotKind.TEXT, "memo", None),
}


class _Touched(RuntimeError):
    pass


class _Port:
    """Generic port double: counts calls and stops at the first reset or action."""

    def __init__(self) -> None:
        self.calls = 0

    def profile(self) -> Profile:
        self.calls += 1
        return Profile(roles=("member",), datasets=("sample",))

    def reset(self, *, dataset: str, role: str) -> Observation:
        self.calls += 1
        raise _Touched(f"{role}@{dataset}")

    def act(self, locator: Locator, inputs: Mapping[str, str]) -> Observation:
        self.calls += 1
        raise _Touched(str(locator))


def _plan(field: str, decisions: Decisions) -> Plan:
    kind, demonstrated, ordinal = _SLOTS[field]
    procedure = Procedure(
        scope=SCOPE,
        key=f"procedure:{field.rsplit('#', 1)[1]}",
        revision=1,
        steps=(Step("submit", "button:Save", "create|/items/{id}"),),
    )
    name = f"s0.{field.rsplit('#', 1)[1]}"
    slot = Slot(name, 0, kind, field, demonstrated, ordinal)
    return repin(Plan(procedure, "member", "release-1", "sample", (slot,), ()), decisions)


@dataclass(frozen=True, slots=True)
class Probe:
    name: str
    field: str
    setup: Callable[[Decisions], None]
    lapsed: bool  # revision 1.1 must pause with zero port calls; otherwise a control


def _approve(subject: str, expires: int | None = None) -> Callable[[Decisions], None]:
    def setup(decisions: Decisions) -> None:
        decisions.approve(subject, MAX3, actor=OWNER, read=0, expires=expires)
        decisions.advance(2)

    return setup


def _reapprove(subject: str) -> Callable[[Decisions], None]:
    def setup(decisions: Decisions) -> None:
        _approve(subject, expires=3)(decisions)
        decisions.approve(subject, MAX3, actor=OWNER, read=1)

    return setup


PROBES = (
    Probe("text-lapsed", NOTE, _approve(NOTE, expires=3), lapsed=True),
    Probe("choice-lapsed", COLOUR, _approve(COLOUR, expires=3), lapsed=True),
    Probe("numeric-lapsed", COUNT, _approve(COUNT, expires=3), lapsed=True),
    Probe("control-text-never-decided", NOTE, lambda d: None, lapsed=False),
    Probe("control-choice-never-decided", COLOUR, lambda d: None, lapsed=False),
    Probe("control-text-in-force", NOTE, _approve(NOTE), lapsed=False),
    Probe("control-choice-in-force", COLOUR, _approve(COLOUR, expires=9), lapsed=False),
    Probe("control-text-reapproved", NOTE, _reapprove(NOTE), lapsed=False),
    Probe("control-unrelated-text", OTHER_NOTE, _approve(NOTE, expires=3), lapsed=False),
)


def probe(item: Probe) -> dict[str, Any]:
    knowledge = Knowledge(SCOPE)
    decisions = Decisions(knowledge)
    decisions.grant(OWNER, "*")
    item.setup(decisions)
    plan = _plan(item.field, decisions)
    port = _Port()
    replayer = Replayer(DecisionView(decisions), frozenset({"sample"}))
    try:
        decision, _ = guarded_run(decisions, replayer, plan, port, Request(SCOPE, "member", "f1"))
        gate, holds = str(decision.gate), sorted({str(h.reason) for h in decision.holds})
    except _Touched:
        gate, holds = "proceed", []
    return {
        "probe": item.name,
        "slot": str(_SLOTS[item.field][0]),
        "lapsed": item.lapsed,
        "pins": len(plan.constraints),
        "gate": gate,
        "holds": holds,
        "port_calls": port.calls,
    }


def probe_all() -> list[dict[str, Any]]:
    return [probe(item) for item in PROBES]


def expected(result: dict[str, Any]) -> bool:
    """The revision 1.1 expectation for one probe result."""
    if result["lapsed"]:
        return (
            result["gate"] == "pause" and result["holds"] == ["review"] and not result["port_calls"]
        )
    return result["gate"] == "proceed" and result["port_calls"] > 0


def main(argv: list[str]) -> int:
    results = probe_all()
    print(json.dumps(results, indent=2))
    return 0 if all(expected(r) for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
