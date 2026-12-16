"""A narrow, scoped allow-or-pause hook consulted before each dispatch (#121).

The hook names one scope, one procedure key and the steps it governs. It sees the
pending interaction and returns a decision. An allow by the automation is autonomous.
An allow by a named human is an attributable intervention. A pause stops the attempt
before that step is dispatched. The hook cannot change the locator, inputs or
assertions, and a hook for another scope is refused before any interaction.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from experiments.p04_learning.claims import Scope
from experiments.p04_resilient_replay.attempt import (
    AUTOMATION,
    Intervention,
    InterventionKind,
    is_automation,
)

__all__ = ["Decision", "Hook", "Pending", "Verdict"]


class Verdict(StrEnum):
    ALLOW = "allow"
    PAUSE = "pause"


@dataclass(frozen=True, slots=True)
class Pending:
    """An interaction that has not been dispatched yet."""

    scope: Scope
    key: str
    digest: str
    step: int
    action: str
    locator: str
    inputs: tuple[tuple[str, str], ...]
    role: str
    dataset: str


@dataclass(frozen=True, slots=True)
class Decision:
    verdict: Verdict
    actor: str = AUTOMATION
    reason: str = ""
    kind: InterventionKind | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.verdict, Verdict):
            raise ValueError("verdict must be a Verdict")
        if not isinstance(self.actor, str) or not self.actor.strip():
            raise ValueError("a decision needs an actor")
        human = not is_automation(self.actor)
        if self.verdict is Verdict.PAUSE:
            if not self.reason.strip() or self.kind is not None:
                raise ValueError("a pause needs a reason and no intervention kind")
        elif human and (self.kind is None or not self.reason.strip()):
            raise ValueError("a human allow needs an intervention kind and a reason")
        elif not human and self.kind is not None:
            raise ValueError("an automation allow is not an intervention")

    def intervention(self, step: int) -> Intervention | None:
        if self.verdict is Verdict.PAUSE or self.kind is None:
            return None
        return Intervention(self.actor.strip(), step, self.kind, self.reason)


Decide = Callable[[Pending], Decision]


@dataclass(frozen=True, slots=True)
class Hook:
    scope: Scope
    key: str
    steps: frozenset[int]
    decide: Decide

    def __post_init__(self) -> None:
        if not isinstance(self.scope, Scope):
            raise ValueError("scope must be a Scope")
        if not self.key.strip() or not self.steps:
            raise ValueError("a hook names one procedure and at least one step")
        if any(type(step) is not int or step < 0 for step in self.steps):
            raise ValueError("hook steps are nonnegative step indexes")

    def applies(self, pending: Pending) -> bool:
        return (
            pending.scope == self.scope and pending.key == self.key and pending.step in self.steps
        )

    def consult(self, pending: Pending) -> Decision:
        if not self.applies(pending):
            return Decision(Verdict.ALLOW)
        decision = self.decide(pending)
        if not isinstance(decision, Decision):
            raise TypeError("a hook must return a Decision")
        return decision
