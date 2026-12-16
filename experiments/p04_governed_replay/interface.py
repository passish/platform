"""Typed pre-replay interface for #134 and its explicit mapping to the #120 interface.

``GovernedPreReplay.clear`` answers, before any replay side effect, whether a plan may
run for a request now, and names every reason it may not. It is pure. ``Reason``
keeps the distinctions both earlier gates lost: a lapsed decision, an equal-authority
dispute, a learner conflict and a second decision history each have their own member.

``to_replay_decision`` maps a ``Clearance`` field by field onto the unchanged #120
``ReplayDecision``, so the existing integrated pipeline and gate (which accept a #120
``PreReplay``) apply the same holds at replay, repair review and promotion. The gate
value is copied, never recomputed, so a refusal stays a refusal after mapping.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from experiments.p04_clarification.gate import Gate, HoldReason, ReplayDecision
from experiments.p04_clarification.gate import Hold as ReplayHold
from experiments.p04_replay.plan import Plan
from experiments.p04_replay.replay import Request

__all__ = [
    "Clearance",
    "GovernedPreReplay",
    "Hold",
    "Reason",
    "to_replay_decision",
    "to_replay_hold",
]


class Reason(StrEnum):
    # pause: the plan is valid; the subject waits for an authorized answer
    AMBIGUOUS = "ambiguous"
    REVIEW = "review"
    CONFLICT = "conflict"
    DISPUTE = "dispute"
    EXPIRED = "expired"
    LEARNER = "learner"  # the frozen learner holds an open conflict question
    # refuse: the plan or request is invalid now
    STALE = "stale"
    SCOPE = "scope"
    PIN = "pin"
    DIVERGED = "diverged"  # the frozen knowledge holds a decision of its own


REFUSING = frozenset({Reason.STALE, Reason.SCOPE, Reason.PIN, Reason.DIVERGED})


@dataclass(frozen=True, slots=True)
class Hold:
    """One reason a plan cannot run: the subject, the question or key, its revision."""

    subject: str
    key: str
    revision: int
    reason: Reason


@dataclass(frozen=True, slots=True)
class Clearance:
    """The governed answer for one plan and request at one tick of the history."""

    gate: Gate
    procedure: str
    digest: str
    tick: int
    subjects: tuple[str, ...]
    holds: tuple[Hold, ...]
    reverify: tuple[str, ...]


class GovernedPreReplay(Protocol):
    def clear(self, plan: Plan, request: Request) -> Clearance: ...


_REASONS: dict[Reason, HoldReason] = {
    Reason.AMBIGUOUS: HoldReason.AMBIGUOUS,
    Reason.REVIEW: HoldReason.REVIEW,
    Reason.CONFLICT: HoldReason.CONFLICT,
    Reason.DISPUTE: HoldReason.CONFLICT,
    Reason.EXPIRED: HoldReason.REVIEW,
    Reason.LEARNER: HoldReason.CONFLICT,
    Reason.STALE: HoldReason.STALE,
    Reason.SCOPE: HoldReason.SCOPE,
    Reason.PIN: HoldReason.PIN,
    Reason.DIVERGED: HoldReason.STALE,
}
if set(_REASONS) != set(Reason):  # pragma: no cover - import-time completeness check
    raise RuntimeError("every governed reason needs a #120 hold reason")


def to_replay_hold(hold: Hold) -> ReplayHold:
    """A governed hold to a #120 hold. Lossy only in the reason, which narrows."""
    return ReplayHold(
        subject=hold.subject,
        question=hold.key,
        revision=hold.revision,
        reason=_REASONS[hold.reason],
    )


def to_replay_decision(clearance: Clearance) -> ReplayDecision:
    """A governed clearance to the unchanged #120 ``ReplayDecision``."""
    return ReplayDecision(
        gate=clearance.gate,
        procedure=clearance.procedure,
        digest=clearance.digest,
        subjects=clearance.subjects,
        holds=tuple(to_replay_hold(hold) for hold in clearance.holds),
        reverify=clearance.reverify,
    )
