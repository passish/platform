"""Explicit, typed mappers between #129 values, frozen plans and evidence records.

``repin`` replaces a frozen plan's decision pins with the pins in force in a
``Decisions`` ledger now. ``bound_assertion`` anchors the assertion a decision
protects to the demonstrated input a plan slot parameterizes. Records are plain
JSON-compatible data for evidence. They are never read back as domain input.
"""

from __future__ import annotations

from dataclasses import replace

from experiments.p04_clarification.mapping import format_rule
from experiments.p04_decision_expiry.ledger import Decisions
from experiments.p04_decision_expiry.model import Answer, Decision, Entry, Reverification
from experiments.p04_discovery.knowledge import Assertion, AssertionKind
from experiments.p04_discovery.learner import ProcedureDraft
from experiments.p04_replay.plan import Plan, SlotKind

__all__ = [
    "answer_record",
    "bound_assertion",
    "decision_record",
    "entry_record",
    "repin",
    "reverification_record",
]


def repin(plan: Plan, decisions: Decisions) -> Plan:
    """Pin each numeric slot subject of ``plan`` to the decision ``decisions`` has now."""
    if plan.procedure.scope != decisions.scope:
        raise ValueError("plan scope differs from the decision scope")
    subjects = sorted({s.field for s in plan.slots if s.kind is SlotKind.NUMBER})
    return replace(plan, constraints=tuple(decisions.pin(subject) for subject in subjects))


def bound_assertion(draft: ProcedureDraft, plan: Plan, slot: str) -> Assertion:
    """The bound assertion on the subject of a numeric plan slot, anchored to its step."""
    if plan.procedure.key != draft.key:
        raise ValueError("plan and draft describe different procedures")
    found = next((s for s in plan.slots if s.name == slot), None)
    if found is None or found.kind is not SlotKind.NUMBER:
        raise ValueError(f"{slot!r} is not a numeric slot of {plan.procedure.key}")
    name = found.name.split(".", 1)[1]
    return Assertion(
        key=f"assertion:{found.field}",
        kind=AssertionKind.BOUND,
        description=f"{found.field} enforces the approved rule",
        subjects=(found.field,),
        demonstration=draft.demonstration,
        expected=f"{found.step}|{name}",
    )


def decision_record(decision: Decision) -> dict[str, object]:
    return {
        "subject": decision.subject,
        "revision": decision.revision,
        "rule": format_rule(decision.rule),
        "actor": decision.actor,
        "effective": decision.effective,
        "recorded": decision.recorded,
        "expires": decision.expires,
        "evidence": list(decision.evidence),
    }


def reverification_record(item: Reverification) -> dict[str, object]:
    return {
        "assertion": item.assertion,
        "subject": item.subject,
        "trigger": str(item.trigger),
        "claim": item.claim,
        "claim_revision": item.claim_revision,
        "decision_revision": item.decision_revision,
        "actor": item.actor,
        "evidence": list(item.evidence),
        "tick": item.tick,
    }


def entry_record(entry: Entry) -> dict[str, object]:
    return {
        "tick": entry.tick,
        "action": str(entry.action),
        "actor": entry.actor,
        "subject": entry.subject,
        "claim": entry.claim,
        "claim_revision": entry.claim_revision,
        "decision_revision": entry.decision_revision,
        "effective": entry.effective,
        "expires": entry.expires,
        "evidence": list(entry.evidence),
    }


def answer_record(answer: Answer) -> dict[str, object]:
    return {
        "outcome": str(answer.outcome),
        "subject": answer.subject,
        "claim": answer.claim,
        "claim_revision": answer.claim_revision,
        "decision": None if answer.decision is None else decision_record(answer.decision),
        "queued": [reverification_record(item) for item in answer.queued],
    }
