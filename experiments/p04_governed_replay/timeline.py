"""Scripted ledger timelines for the p04-governed-replay-1.1 as-of evaluator (#134).

``drive`` runs one scripted sequence of ledger calls on a fresh discovery session and
returns only what it observed: the clock after each step, the decision history, the
log, the queue and the answers to the requested as-of probes. It knows no expected
value. Timeline ``T1`` repeats the state-changing ledger calls of the frozen
``p04-governed-replay-1`` replay study in the same order (the rejected probes there
change nothing and are left out). ``T2`` differs in one input only: the late intruder
answer names a new rule instead of repeating the earlier one.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from experiments.p04_clarification.mapping import format_rule
from experiments.p04_clarification.model import Rule
from experiments.p04_governed_replay.history import GovernedDecisions
from experiments.p04_governed_replay.mapping import (
    decision_record,
    entry_record,
    reverification_record,
)
from experiments.p04_governed_replay.run import _explore, _requirement
from experiments.p04_governed_replay.scenario import Case
from experiments.p04_learning.claims import Kind

__all__ = ["Observed", "drive", "late_rule"]


@dataclass(frozen=True, slots=True)
class Observed:
    ticks: dict[str, int]
    history: list[dict[str, Any]]
    log: list[dict[str, Any]]
    queue: list[dict[str, Any]]
    probes: list[dict[str, Any]]


def late_rule(case: Case, role: str) -> Rule:
    """The scenario rule named by role; the only timeline input that varies."""
    base = case.expiry.base
    roles = {"approve": base.approve, "correction": base.correction}
    return roles[role]


def _seen(h: GovernedDecisions, subject: str) -> int:
    question = h.open_question(subject)
    return question.revision if question else 0


def drive(case: Case, late: Rule, probes: list[tuple[int, int]]) -> Observed:
    """Run the scripted calls; probe ``as_of`` at each ``(effective, recorded)`` at the end."""
    base, peer = case.expiry.base, case.expiry.peer
    session, h = _explore(case)
    subject = base.subject
    ticks: dict[str, int] = {}

    def statement(source: str, kind: Kind, rule: Rule | None, text: str):  # noqa: ANN202
        return _requirement(case, session, source, kind, text, rule)

    h.submit(statement(base.source, Kind.INFERRED, None, base.vague), evidence=("guide:vague",))
    ticks["vague"] = h.now
    h.submit(
        statement(base.source, Kind.INFERRED, base.review_rule, base.vague),
        evidence=("guide:restated",),
    )
    ticks["restated"] = h.now
    h.approve(subject, base.approve, actor=base.intruder, read=0, seen=2)
    ticks["feedback"] = h.now
    h.approve(subject, base.approve, actor=base.owner, read=0, seen=2, evidence=("answer:owner-1",))
    ticks["approve"] = h.now
    h.dispute(subject, case.disputed, actor=peer, read=1, evidence=("answer:peer-0",))
    ticks["dispute"] = h.now
    h.approve(
        subject,
        base.approve,
        actor=base.owner,
        read=1,
        seen=_seen(h, subject),
        evidence=("answer:owner-confirm",),
    )
    ticks["confirm"] = h.now
    h.submit(
        statement(base.observer, Kind.OBSERVED, base.observed, "Seen at the desk."),
        evidence=("note:desk-1",),
    )
    ticks["observed"] = h.now
    expires = h.now + 1 + case.expiry.lifetime
    h.correct(
        subject, base.correction, actor=peer, read=1, expires=expires, evidence=("answer:peer-1",)
    )
    ticks["correct"] = h.now
    h.advance(case.expiry.lifetime - 1)
    ticks["advance_to_last"] = h.now
    h.advance(1)
    ticks["advance_to_expiry"] = h.now
    h.submit(statement(f"{base.observer}-2", Kind.OBSERVED, base.agreeing, "Seen again."))
    ticks["agreeing"] = h.now
    h.approve(subject, late, actor=base.intruder, read=2, seen=_seen(h, subject))
    ticks["late_feedback"] = h.now
    start = h.now + 1 - h.limits.max_backdate
    h.approve(
        subject,
        base.approve,
        actor=base.owner,
        read=2,
        seen=_seen(h, subject),
        effective=start,
        expires=start + h.limits.max_lifetime,
        evidence=("answer:owner-2",),
    )
    ticks["reapprove"] = h.now

    answers = []
    for effective, recorded in probes:
        found = h.as_of(subject, effective=effective, recorded=recorded)
        answers.append(
            {
                "effective": effective,
                "recorded": recorded,
                "revision": None if found is None else found.revision,
                "rule": None if found is None else format_rule(found.rule),
            }
        )
    return Observed(
        ticks=ticks,
        history=[decision_record(d) for d in h.history(subject)],
        log=[entry_record(e) for e in h.log],
        queue=[reverification_record(q) for q in h.queue],
        probes=answers,
    )
