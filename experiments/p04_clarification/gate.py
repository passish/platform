"""Stable pre-replay decision interface for #120.

``PreReplay.decide`` answers one question before any replay side effect: may this plan
run for this request now? It is pure. It records no tick, writes no claim and never
touches the target. ``guarded_run`` calls the frozen replayer only when the decision
is ``proceed``, so a paused or refused plan causes no reset and no action.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from experiments.p04_discovery.port import Application
from experiments.p04_replay.plan import Plan
from experiments.p04_replay.replay import Replayer, Request, Run

__all__ = ["Gate", "Hold", "HoldReason", "PreReplay", "ReplayDecision", "guarded_run"]


class Gate(StrEnum):
    PROCEED = "proceed"
    PAUSE = "pause"  # waits for an authorized answer; nothing is wrong with the plan
    REFUSE = "refuse"  # the request or plan is invalid now; rebuild or rescope it


class HoldReason(StrEnum):
    AMBIGUOUS = "ambiguous"
    REVIEW = "review"
    CONFLICT = "conflict"
    STALE = "stale"
    SCOPE = "scope"
    PIN = "pin"  # a decision pin is malformed, missing, duplicated or extraneous (1.1)


@dataclass(frozen=True, slots=True)
class Hold:
    """One reason a plan cannot run: the subject, the question or key, its revision."""

    subject: str
    question: str
    revision: int
    reason: HoldReason


@dataclass(frozen=True, slots=True)
class ReplayDecision:
    gate: Gate
    procedure: str
    digest: str
    subjects: tuple[str, ...]
    holds: tuple[Hold, ...]
    reverify: tuple[str, ...]


class PreReplay(Protocol):
    def decide(self, plan: Plan, request: Request) -> ReplayDecision: ...


def guarded_run(
    gate: PreReplay, replayer: Replayer, plan: Plan, app: Application, request: Request
) -> tuple[ReplayDecision, Run | None]:
    """Decide first; replay through the frozen replayer only when the gate proceeds."""
    decision = gate.decide(plan, request)
    if decision.gate is not Gate.PROCEED:
        return decision, None
    return decision, replayer.run(plan, app, request)
