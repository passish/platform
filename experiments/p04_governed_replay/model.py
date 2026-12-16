"""Governed decision values for #134 (domain): questions, history entries, re-verification.

One subject has one question key and one decision key. The question records why a
subject waits for an authorized answer. The decision is the #129 ``Decision``, reused
unchanged, with an exclusive expiry. The #120 ``Rule`` and ``Requirement`` are reused
unchanged. New here are the question kinds that combine both experiments (a lapsed
decision and an equal-authority dispute become question kinds), the triggers and log
actions that cover both, and their records. The module uses only the standard library
and frozen value types.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from experiments.p04_clarification.model import Rule
from experiments.p04_decision_expiry.model import Decision

__all__ = [
    "Action",
    "Answer",
    "Entry",
    "Outcome",
    "Question",
    "QuestionKind",
    "QuestionStatus",
    "Retained",
    "Reverification",
    "Trigger",
]


class QuestionKind(StrEnum):
    """Why a subject waits for an authorized answer. Every kind pauses dependents."""

    AMBIGUOUS = "ambiguous"  # a source gave no numeric rule
    REVIEW = "review"  # one uncontested rule awaits explicit approval
    CONFLICT = "conflict"  # sources name different rules and nothing is in force
    DISPUTE = "dispute"  # an equal-authority actor disagrees with the decision in force
    EXPIRED = "expired"  # the latest decision lapsed and nobody has spoken since


class QuestionStatus(StrEnum):
    OPEN = "open"
    RESOLVED = "resolved"


@dataclass(frozen=True, slots=True)
class Question:
    """One revision of ``question:<subject>``. Each change appends a new revision.

    ``sources`` and ``claims`` list every statement or dispute since the last
    resolution, in arrival order, one per source. ``decision`` is the revision of
    ``decision:<subject>`` that was latest when this question revision was written.
    """

    key: str
    revision: int
    subject: str
    kind: QuestionKind
    sources: tuple[str, ...]
    claims: tuple[str, ...]
    proposals: tuple[Rule, ...]
    impact: tuple[str, ...]
    status: QuestionStatus
    decision: int
    tick: int


class Trigger(StrEnum):
    DECISION = "decision"
    CORRECTION = "correction"
    DISPUTE = "dispute"
    EXPIRY = "expiry"
    LOWER_AUTHORITY = "lower-authority"


@dataclass(frozen=True, slots=True)
class Reverification:
    """An assertion queued for re-verification and the change that queued it.

    ``actor`` is ``None`` for an expiry: time passed, nobody acted.
    """

    assertion: str
    subject: str
    trigger: Trigger
    claim: str
    claim_revision: int
    decision_revision: int
    actor: str | None
    evidence: tuple[str, ...]
    tick: int


class Action(StrEnum):
    OPENED = "opened"
    REVISED = "revised"
    RETAINED = "retained"
    FEEDBACK = "feedback"
    DISPUTED = "disputed"
    APPROVED = "approved"
    CORRECTED = "corrected"
    CONFIRMED = "confirmed"
    EXPIRED = "expired"


@dataclass(frozen=True, slots=True)
class Entry:
    """Append-only audit history: who did what, at which tick, on which evidence."""

    tick: int
    action: Action
    actor: str | None
    subject: str
    question: str | None
    question_revision: int
    claim: str
    claim_revision: int
    decision_revision: int
    evidence: tuple[str, ...]


class Outcome(StrEnum):
    APPROVED = "approved"
    CORRECTED = "corrected"
    CONFIRMED = "confirmed"
    DISPUTED = "disputed"
    FEEDBACK = "feedback"


@dataclass(frozen=True, slots=True)
class Answer:
    """Result of an authorized or unauthorized answer.

    ``decision`` is the revision written, or the one confirmed; ``None`` for feedback
    and for a dispute.
    """

    outcome: Outcome
    subject: str
    claim: str
    claim_revision: int
    decision: Decision | None
    question: Question | None
    queued: tuple[Reverification, ...]


@dataclass(frozen=True, slots=True)
class Retained:
    """Result of a lower-authority statement: kept under its own key, deciding nothing."""

    subject: str
    claim: str
    claim_revision: int
    decision_revision: int
    question: Question | None
    queued: tuple[Reverification, ...]
