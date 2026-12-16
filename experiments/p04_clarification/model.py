"""Clarification values for #120 (domain): requirements, questions, re-verification, log.

These types sit beside the frozen #110 learner and the ADR 0030 claim model and never
replace them. A requirement is one source's statement about a subject. It may be
vague (no numeric rule) or name a numeric rule. A question is opened for every
requirement that lacks an approved decision, so an uncontested rule is still reviewed
explicitly. The module uses only the standard library and the frozen value types.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from experiments.p04_discovery.knowledge import Bound
from experiments.p04_learning.claims import Kind, Scope

__all__ = [
    "Action",
    "Approval",
    "Clarification",
    "Entry",
    "Outcome",
    "QuestionKind",
    "QuestionStatus",
    "Requirement",
    "Reverification",
    "Rule",
    "Submission",
    "Trigger",
    "check_requirement",
    "check_rule",
]


def _text(name: str, value: object) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a nonblank string")


def _natural(name: str, value: object) -> None:
    if type(value) is not int or value < 0:
        raise ValueError(f"{name} must be a non-negative integer")


@dataclass(frozen=True, slots=True)
class Rule:
    """A numeric bound on one subject, such as ``max 3``."""

    bound: Bound
    value: int

    def __post_init__(self) -> None:
        check_rule(self)


@dataclass(frozen=True, slots=True)
class Requirement:
    """One source's statement about a subject, anchored to a demonstrated input.

    ``rule`` is ``None`` when the statement is vague. ``kind`` is the authority the
    source carries: ``inferred`` for a written statement and ``observed`` for a seen
    behaviour. Neither can be ``approved``; only an authorized answer approves.
    """

    scope: Scope
    subject: str
    source: str
    kind: Kind
    text: str
    rule: Rule | None
    demonstration: int
    step: int
    name: str

    def __post_init__(self) -> None:
        check_requirement(self)


def check_rule(rule: object) -> Rule:
    """Validate a rule field by field; a ``bool`` or ``float`` value is not an integer."""
    if not isinstance(rule, Rule):
        raise ValueError("rule must be a Rule")
    if not isinstance(rule.bound, Bound):
        raise ValueError("bound must be a Bound")
    if type(rule.value) is not int:
        raise ValueError("value must be an integer")
    return rule


def check_requirement(requirement: object) -> Requirement:
    """Validate every requirement field before any use (revision 1.1).

    ``kind`` must be a real ``Kind`` member: the text ``"inferred"`` compares equal
    to ``Kind.INFERRED`` but is not accepted.
    """
    if not isinstance(requirement, Requirement):
        raise ValueError("requirement must be a Requirement")
    if not isinstance(requirement.scope, Scope):
        raise ValueError("scope must be a Scope")
    for name in ("subject", "source", "text", "name"):
        _text(name, getattr(requirement, name))
    if not isinstance(requirement.kind, Kind):
        raise ValueError("kind must be a Kind")
    if requirement.kind not in (Kind.INFERRED, Kind.OBSERVED):
        raise ValueError("a requirement is inferred or observed, never approved")
    if requirement.rule is not None:
        check_rule(requirement.rule)
    _natural("demonstration", requirement.demonstration)
    _natural("step", requirement.step)
    return requirement


class QuestionKind(StrEnum):
    """Why a question is open. Every kind pauses dependent replays."""

    AMBIGUOUS = "ambiguous"  # a source gave no numeric rule
    REVIEW = "review"  # one uncontested rule awaits explicit approval
    CONFLICT = "conflict"  # sources name different rules


class QuestionStatus(StrEnum):
    OPEN = "open"
    RESOLVED = "resolved"


@dataclass(frozen=True, slots=True)
class Clarification:
    """One revision of a question. Each change appends a new revision."""

    key: str
    revision: int
    subject: str
    kind: QuestionKind
    sources: tuple[str, ...]
    claims: tuple[str, ...]
    proposals: tuple[Rule, ...]
    impact: tuple[str, ...]
    owner: str | None
    status: QuestionStatus
    decision: Rule | None
    tick: int


class Trigger(StrEnum):
    DECISION = "decision"
    CORRECTION = "correction"
    LOWER_AUTHORITY = "lower-authority"


@dataclass(frozen=True, slots=True)
class Reverification:
    """An assertion queued for re-verification, with the change that queued it."""

    assertion: str
    subject: str
    trigger: Trigger
    claim: str
    claim_revision: int
    decision_revision: int
    actor: str
    evidence: tuple[str, ...]
    tick: int


class Action(StrEnum):
    OPENED = "opened"
    REVISED = "revised"
    RETAINED = "retained"
    FEEDBACK = "feedback"
    APPROVED = "approved"
    CORRECTED = "corrected"


@dataclass(frozen=True, slots=True)
class Entry:
    """Append-only history: who did what, at which tick, on which evidence."""

    tick: int
    action: Action
    actor: str
    subject: str
    question: str | None
    claim: str
    claim_revision: int
    decision_revision: int
    evidence: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Submission:
    """Result of submitting a requirement: the retained claim and any open question."""

    claim: str
    claim_revision: int
    question: Clarification | None
    queued: tuple[Reverification, ...]


class Outcome(StrEnum):
    APPROVED = "approved"
    CORRECTED = "corrected"
    FEEDBACK = "feedback"


@dataclass(frozen=True, slots=True)
class Approval:
    outcome: Outcome
    subject: str
    claim: str
    claim_revision: int
    decision_revision: int
    question: Clarification | None
    queued: tuple[Reverification, ...]
