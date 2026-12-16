"""Negative regression probes for p04-clarification-1.1 (#120).

Each probe feeds one malformed input to the public API that both the frozen
p04-clarification-1 implementation and revision 1.1 expose. It reports what
happened, how often a counting port double was called and whether ledger and
knowledge state stayed unchanged. The probes construct no synthetic target and
cause no external effect. Revision 1.1 must reject or refuse every probe with zero
port calls and unchanged state; the recorded results of revision 1 are history.

Usage from the repository root::

    uv run --frozen python -m experiments.p04_clarification.regressions
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Any

from experiments.p04_clarification.gate import guarded_run
from experiments.p04_clarification.ledger import Clarifications
from experiments.p04_clarification.model import Requirement, Rule
from experiments.p04_discovery.knowledge import Bound, Knowledge
from experiments.p04_discovery.port import Locator, Observation, Profile
from experiments.p04_learning.claims import Kind, Scope
from experiments.p04_learning.procedures import Procedure, Step
from experiments.p04_replay.plan import Constraint, Plan, Slot, SlotKind, constraint
from experiments.p04_replay.replay import Replayer, Request

__all__ = ["PROBES", "probe_all"]

SCOPE = Scope("tenant-probe-a", "product-probe-a")
COUNT = "field:/items/{id}/order#count"
NOTE = "field:/items/{id}/order#note"
OWNER = "owner-a"
QUESTION = f"clarification:{COUNT}"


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
        raise _Touched(f"{locator}{sorted(inputs)}")


class _World:
    def __init__(self, stage: str) -> None:
        self.knowledge = Knowledge(SCOPE)
        self.ledger = Clarifications(self.knowledge)
        self.ledger.grant(OWNER, COUNT)
        self.port = _Port()
        self.replayer = Replayer(self.knowledge, frozenset({"sample"}))
        if stage in ("open", "approved"):
            self.ledger.submit(self.requirement(Kind.INFERRED))
        if stage == "approved":
            self.ledger.approve(QUESTION, Rule(Bound.MAX, 3), actor=OWNER, read=0, seen=1)

    @staticmethod
    def requirement(kind: object, subject: str = COUNT, source: str = "guide") -> Requirement:
        name = subject.rsplit("#", 1)[1]
        text = "Keep orders small."
        return Requirement(SCOPE, subject, source, kind, text, None, 0, 0, name)  # ty: ignore[invalid-argument-type]

    def plan(self) -> Plan:
        procedure = Procedure(
            scope=SCOPE,
            key="procedure:probe",
            revision=1,
            steps=(Step("submit", "button:Order", "create|/orders/{id}"),),
        )
        slots = (
            Slot("s0.count", 0, SlotKind.NUMBER, COUNT, "2", None),
            Slot("s0.note", 0, SlotKind.TEXT, NOTE, "hello", None),
        )
        pins = (constraint(self.knowledge, COUNT),)
        return Plan(procedure, "member", "release-1", "sample", slots, pins)

    def state(self) -> str:
        return repr(
            (
                self.ledger.log,
                self.ledger.queue,
                self.ledger.questions(),
                self.knowledge.assertions(),
                self.knowledge.alternatives(COUNT),
                self.replayer.runs,
            )
        )


def _approve(seen: object = 1, read: object = 0) -> Callable[[_World], object]:
    return lambda w: w.ledger.approve(
        QUESTION,
        Rule(Bound.MAX, 3),
        actor=OWNER,
        read=read,  # ty: ignore[invalid-argument-type]
        seen=seen,  # ty: ignore[invalid-argument-type]
    )


def _pins(build: Callable[[_World, Constraint], tuple[Any, ...]]) -> Callable[[_World], object]:
    def run(world: _World) -> object:
        plan = world.plan()
        pins = build(world, plan.constraints[0])
        changed = replace(plan, constraints=pins)
        request = Request(SCOPE, "member", "fresh-1")
        decision, _ = guarded_run(world.ledger, world.replayer, changed, world.port, request)
        return decision.gate

    return run


def _submit(kind: object) -> Callable[[_World], object]:
    # Constructing the requirement is part of the probe: revision 1 accepts a string.
    # A new subject and source make every accepted submission a visible state change.
    return lambda w: w.ledger.submit(_World.requirement(kind, NOTE, "late-guide"))


# id -> (stage before the probe: none, open or approved; action)
PROBES: dict[str, tuple[str, Callable[[_World], object]]] = {
    "control-valid-pins": ("none", _pins(lambda w, p: (p,))),
    "seen-bool": ("open", _approve(seen=True)),
    "seen-float": ("open", _approve(seen=1.0)),
    "seen-text": ("open", _approve(seen="1")),
    "read-bool": ("open", _approve(read=False)),
    "read-float": ("open", _approve(read=0.0)),
    "pin-missing-after-approval": ("approved", _pins(lambda w, p: ())),
    "pin-missing-revision-zero": ("none", _pins(lambda w, p: ())),
    "pin-duplicate": ("approved", _pins(lambda w, p: (p, p))),
    "pin-extraneous": ("approved", _pins(lambda w, p: (p, Constraint(NOTE, 0, None, None)))),
    "pin-bool-revision": ("approved", _pins(lambda w, p: (replace(p, revision=True),))),
    "pin-float-value": ("approved", _pins(lambda w, p: (replace(p, value=3.0),))),
    "pin-float-revision": ("approved", _pins(lambda w, p: (replace(p, revision=1.0),))),
    "pin-bool-revision-zero": ("none", _pins(lambda w, p: (replace(p, revision=False),))),
    "pin-not-a-constraint": ("approved", _pins(lambda w, p: ((p.subject, p.revision),))),
    "pin-unpaired-bound": ("none", _pins(lambda w, p: (replace(p, bound=Bound.MAX),))),
    "kind-text": ("none", _submit("inferred")),
    "kind-approved": ("none", _submit(Kind.APPROVED)),
}


def _probe(stage: str, action: Callable[[_World], object]) -> dict[str, object]:
    world = _World(stage)
    before = world.state()
    try:
        result = action(world)
    except _Touched:
        outcome = "touched target"
    except (ValueError, TypeError, AttributeError) as error:
        outcome = f"rejected: {type(error).__name__}"
    else:
        outcome = f"accepted: {getattr(result, 'value', type(result).__name__)}"
    return {
        "outcome": outcome,
        "port_calls": world.port.calls,
        "state_unchanged": world.state() == before,
    }


def probe_all() -> dict[str, dict[str, object]]:
    return {name: _probe(stage, action) for name, (stage, action) in PROBES.items()}


def main(argv: list[str]) -> int:
    del argv
    print(json.dumps(probe_all(), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
