"""Typed attempt records for resilient replay (#121).

An attempt wraps one #111 ``Run`` and states what the run record cannot: an explicit
outcome including paused, interrupted and unmet preconditions, the stop reason, the
acting identity, whether every dispatch was confirmed, what cleanup did and which
attributable human interventions took part. A passed attempt with any intervention
is assisted, never autonomous. This module has no target vocabulary.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from experiments.p04_replay.replay import Run

__all__ = [
    "AUTOMATION",
    "Attempt",
    "Cleanup",
    "Completion",
    "Delivery",
    "Dispatch",
    "Intervention",
    "InterventionKind",
    "Outcome",
    "Phase",
    "autonomous",
    "is_automation",
]

AUTOMATION = "replayer"
"""Identity of the automation. It equals the #111 gate's automation identity."""


def is_automation(actor: str) -> bool:
    return actor.strip().casefold() == AUTOMATION


class Outcome(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    INCONCLUSIVE = "inconclusive"
    REFUSED = "refused"
    PRECONDITION_UNMET = "precondition_unmet"
    PAUSED = "paused"
    INTERRUPTED = "interrupted"


class Phase(StrEnum):
    """Journal phases. An ``intent`` is written before the port is called."""

    INTENT = "intent"
    RETURNED = "returned"
    REJECTED = "rejected"
    LOST = "lost"


class Delivery(StrEnum):
    """What the replayer can say about its dispatches, without reading the target."""

    NONE = "none"
    CONFIRMED = "confirmed"
    UNCONFIRMED = "unconfirmed"


class Cleanup(StrEnum):
    CLEANED = "cleaned"
    NOT_NEEDED = "not_needed"
    SKIPPED = "skipped"
    FAILED = "failed"


class Completion(StrEnum):
    AUTONOMOUS = "autonomous"
    ASSISTED = "assisted"
    INCOMPLETE = "incomplete"


class InterventionKind(StrEnum):
    APPROVED = "approved"
    PERFORMED = "performed"


@dataclass(frozen=True, slots=True)
class Dispatch:
    """One journal entry for an interaction with the target."""

    attempt: str
    sequence: int
    phase: Phase
    step: int
    action: str
    locator: str
    inputs: tuple[tuple[str, str], ...]
    actor: str
    detail: str = ""


@dataclass(frozen=True, slots=True)
class Intervention:
    """A named human decided or performed one step of an attempt."""

    actor: str
    step: int
    kind: InterventionKind
    reason: str

    def __post_init__(self) -> None:
        if not isinstance(self.actor, str) or not self.actor.strip():
            raise ValueError("an intervention needs a named actor")
        if is_automation(self.actor):
            raise ValueError("the automation identity cannot intervene")
        if not isinstance(self.kind, InterventionKind):
            raise ValueError("kind must be an InterventionKind")
        if not isinstance(self.reason, str) or not self.reason.strip():
            raise ValueError("an intervention needs a reason")


@dataclass(frozen=True, slots=True)
class Attempt:
    id: str
    run: Run
    outcome: Outcome
    stop_reason: str
    actor: str
    delivery: Delivery
    cleanup: Cleanup
    dispatches: tuple[Dispatch, ...]
    interventions: tuple[Intervention, ...]
    unmet: tuple[str, ...] = ()

    @property
    def completion(self) -> Completion:
        if self.outcome is not Outcome.PASSED:
            return Completion.INCOMPLETE
        return Completion.ASSISTED if self.interventions else Completion.AUTONOMOUS

    @property
    def actors(self) -> tuple[str, ...]:
        """Every identity that dispatched or decided a step, automation first."""
        names = [self.actor, *(d.actor for d in self.dispatches)]
        names += [i.actor for i in self.interventions]
        return tuple(dict.fromkeys(names))


def autonomous(attempts: Iterable[Attempt]) -> tuple[Run, ...]:
    """Runs that passed with no intervention: the only autonomous evidence."""
    return tuple(a.run for a in attempts if a.completion is Completion.AUTONOMOUS)
