"""Decision expiry values for #129 (domain): limits, decisions, re-verification, audit log.

A decision is one authorized, revision-checked rule on one subject. It keeps the tick
it became effective, the tick it was recorded and an optional exclusive expiry: it is in
force for ``effective <= t < expires`` and not at ``expires``. The rule type is the
#120 ``Rule``, reused unchanged. The module uses only the standard library and frozen
value types.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from experiments.p04_clarification.model import Rule

__all__ = [
    "Action",
    "Answer",
    "Conflict",
    "Decision",
    "Entry",
    "Limits",
    "Outcome",
    "Retained",
    "Reverification",
    "Trigger",
]


def _positive(name: str, value: object) -> None:
    if type(value) is not int or value < 1:
        raise ValueError(f"{name} must be a positive integer")


@dataclass(frozen=True, slots=True)
class Limits:
    """Fixed bounds on decision time, in ticks of the ledger clock.

    ``max_lifetime`` bounds ``expires - effective``. ``max_backdate`` bounds how far
    ``effective`` may precede the tick the decision is recorded at. A decision is never
    effective after it is recorded.
    """

    max_lifetime: int = 64
    max_backdate: int = 8

    def __post_init__(self) -> None:
        _positive("max_lifetime", self.max_lifetime)
        _positive("max_backdate", self.max_backdate)


@dataclass(frozen=True, slots=True)
class Decision:
    """One approved revision of ``decision:<subject>`` with its actor and evidence."""

    subject: str
    revision: int
    rule: Rule
    actor: str
    effective: int
    recorded: int
    expires: int | None
    evidence: tuple[str, ...]


class Conflict(ValueError):
    """A write named a decision revision that is no longer current; nothing changed."""

    def __init__(self, subject: str, read: int, current: int) -> None:
        super().__init__(f"stale decision {subject}: read revision {read}, current {current}")
        self.subject = subject
        self.read = read
        self.current = current


class Trigger(StrEnum):
    DECISION = "decision"
    CORRECTION = "correction"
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
    APPROVED = "approved"
    CORRECTED = "corrected"
    EXPIRED = "expired"
    FEEDBACK = "feedback"
    RETAINED = "retained"


@dataclass(frozen=True, slots=True)
class Entry:
    """Append-only audit history: who did what, at which tick, on which evidence."""

    tick: int
    action: Action
    actor: str | None
    subject: str
    claim: str
    claim_revision: int
    decision_revision: int
    effective: int | None
    expires: int | None
    evidence: tuple[str, ...]


class Outcome(StrEnum):
    APPROVED = "approved"
    CORRECTED = "corrected"
    FEEDBACK = "feedback"


@dataclass(frozen=True, slots=True)
class Answer:
    """Result of an approval or correction. ``decision`` is ``None`` for feedback."""

    outcome: Outcome
    subject: str
    claim: str
    claim_revision: int
    decision: Decision | None
    queued: tuple[Reverification, ...]


@dataclass(frozen=True, slots=True)
class Retained:
    """Result of a lower-authority statement: kept under its own key, deciding nothing."""

    subject: str
    claim: str
    claim_revision: int
    decision_revision: int
    queued: tuple[Reverification, ...]
