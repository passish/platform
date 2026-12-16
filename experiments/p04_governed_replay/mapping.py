"""Explicit, typed mappers between #134 values, frozen plans and evidence records.

``repin`` replaces a frozen plan's decision pins with the pins the governed history
holds now. Record mappers produce plain JSON-compatible data for evidence; they are
never read back as domain input. Decision records reuse the #129 mapper because the
``Decision`` type is reused unchanged.
"""

from __future__ import annotations

from dataclasses import replace

from experiments.p04_clarification.mapping import format_rule
from experiments.p04_decision_expiry.mapping import decision_record
from experiments.p04_governed_replay.history import GovernedDecisions
from experiments.p04_governed_replay.interface import Clearance, Hold
from experiments.p04_governed_replay.model import Answer, Entry, Question, Reverification
from experiments.p04_replay.plan import Plan, SlotKind

__all__ = [
    "answer_record",
    "clearance_record",
    "decision_record",
    "entry_record",
    "question_record",
    "repin",
    "reverification_record",
]


def repin(plan: Plan, history: GovernedDecisions) -> Plan:
    """Pin each numeric slot subject of ``plan`` to the decision ``history`` has now."""
    if plan.procedure.scope != history.scope:
        raise ValueError("plan scope differs from the history scope")
    subjects = sorted({s.field for s in plan.slots if s.kind is SlotKind.NUMBER})
    return replace(plan, constraints=tuple(history.pin(subject) for subject in subjects))


def _hold(hold: Hold) -> dict[str, object]:
    return {
        "subject": hold.subject,
        "key": hold.key,
        "revision": hold.revision,
        "reason": str(hold.reason),
    }


def clearance_record(clearance: Clearance) -> dict[str, object]:
    return {
        "gate": str(clearance.gate),
        "procedure": clearance.procedure,
        "digest": clearance.digest,
        "tick": clearance.tick,
        "subjects": list(clearance.subjects),
        "holds": [_hold(hold) for hold in clearance.holds],
        "reverify": list(clearance.reverify),
    }


def question_record(question: Question) -> dict[str, object]:
    return {
        "key": question.key,
        "revision": question.revision,
        "subject": question.subject,
        "kind": str(question.kind),
        "sources": list(question.sources),
        "claims": list(question.claims),
        "proposals": [format_rule(rule) for rule in question.proposals],
        "impact": list(question.impact),
        "status": str(question.status),
        "decision": question.decision,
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
        "question_revision": entry.question_revision,
        "claim": entry.claim,
        "claim_revision": entry.claim_revision,
        "decision_revision": entry.decision_revision,
        "evidence": list(entry.evidence),
    }


def answer_record(answer: Answer) -> dict[str, object]:
    return {
        "outcome": str(answer.outcome),
        "subject": answer.subject,
        "claim": answer.claim,
        "claim_revision": answer.claim_revision,
        "decision": None if answer.decision is None else decision_record(answer.decision),
        "question": None if answer.question is None else question_record(answer.question),
        "queued": [reverification_record(item) for item in answer.queued],
    }
