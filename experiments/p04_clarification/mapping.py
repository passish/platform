"""Explicit, typed mappers between #120 values and the frozen learner and replay types.

Each mapper names its input and return types and maps fields one by one. Claim values
use the frozen ``"<bound> <value>"`` text that ``Knowledge.decision`` parses. Records
are plain JSON-compatible data for evidence; they are never read back as domain input.
"""

from __future__ import annotations

from experiments.p04_clarification.gate import Hold, ReplayDecision
from experiments.p04_clarification.model import (
    Clarification,
    Entry,
    Requirement,
    Reverification,
    Rule,
)
from experiments.p04_discovery.knowledge import Bound
from experiments.p04_discovery.learner import ProcedureDraft
from experiments.p04_learning.claims import Kind, Scope
from experiments.p04_replay.plan import Constraint, Plan, SlotKind

__all__ = [
    "clarification_record",
    "decision_record",
    "entry_record",
    "format_rule",
    "parse_rule",
    "plan_subjects",
    "requirement_from_slot",
    "reverification_record",
    "rule_from_constraint",
]


def format_rule(rule: Rule) -> str:
    """Rule to the frozen claim value, for example ``Rule(Bound.MAX, 3)`` to ``"max 3"``."""
    return f"{rule.bound} {rule.value}"


def parse_rule(value: str) -> Rule:
    """Frozen claim value to a rule. Rejects anything but ``"<bound> <integer>"``."""
    parts = value.split(" ")
    if len(parts) != 2 or parts[0] not in {str(b) for b in Bound}:
        raise ValueError(f"{value!r} is not a '<bound> <integer>' rule")
    number = parts[1]
    if not number.lstrip("-").isdigit():
        raise ValueError(f"{value!r} has no integer value")
    return Rule(bound=Bound(parts[0]), value=int(number))


def rule_from_constraint(constraint: Constraint) -> Rule | None:
    """A pinned plan constraint to its rule; ``None`` when no decision was approved."""
    if constraint.bound is None or constraint.value is None:
        return None
    return Rule(bound=constraint.bound, value=constraint.value)


def plan_subjects(plan: Plan) -> tuple[str, ...]:
    """Every subject a plan submits or is constrained by, in a stable order."""
    fields = {slot.field for slot in plan.slots if slot.kind is not SlotKind.ROW}
    fields |= {pinned.subject for pinned in plan.constraints}
    return tuple(sorted(field for field in fields if field))


def requirement_from_slot(
    scope: Scope,
    draft: ProcedureDraft,
    plan: Plan,
    slot: str,
    *,
    source: str,
    kind: Kind,
    text: str,
    rule: Rule | None,
) -> Requirement:
    """Anchor a statement to the demonstrated input that a plan slot parameterizes."""
    if plan.procedure.key != draft.key:
        raise ValueError("plan and draft describe different procedures")
    if plan.procedure.scope != scope:
        raise ValueError("plan scope differs from the requirement scope")
    found = next((s for s in plan.slots if s.name == slot), None)
    if found is None or found.kind is SlotKind.ROW or not found.field:
        raise ValueError(f"{slot!r} is not an input slot of {plan.procedure.key}")
    return Requirement(
        scope=scope,
        subject=found.field,
        source=source,
        kind=kind,
        text=text,
        rule=rule,
        demonstration=draft.demonstration,
        step=found.step,
        name=found.name.split(".", 1)[1],
    )


def _rule(rule: Rule | None) -> str | None:
    return None if rule is None else format_rule(rule)


def _hold(hold: Hold) -> dict[str, object]:
    return {
        "subject": hold.subject,
        "question": hold.question,
        "revision": hold.revision,
        "reason": str(hold.reason),
    }


def decision_record(decision: ReplayDecision) -> dict[str, object]:
    return {
        "gate": str(decision.gate),
        "procedure": decision.procedure,
        "digest": decision.digest,
        "subjects": list(decision.subjects),
        "holds": [_hold(hold) for hold in decision.holds],
        "reverify": list(decision.reverify),
    }


def clarification_record(question: Clarification) -> dict[str, object]:
    return {
        "key": question.key,
        "revision": question.revision,
        "subject": question.subject,
        "kind": str(question.kind),
        "sources": list(question.sources),
        "claims": list(question.claims),
        "proposals": [format_rule(rule) for rule in question.proposals],
        "impact": list(question.impact),
        "owner": question.owner,
        "status": str(question.status),
        "decision": _rule(question.decision),
        "tick": question.tick,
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
        "question": entry.question,
        "claim": entry.claim,
        "claim_revision": entry.claim_revision,
        "decision_revision": entry.decision_revision,
        "evidence": list(entry.evidence),
    }
