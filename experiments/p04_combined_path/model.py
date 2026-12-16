"""Typed records of the combined path (#138): stages, guards, clearance bindings, refusals.

A ``ClearanceBinding`` ties one #134 ``Clearance`` to the exact history tick, plan
snapshot, procedure revision and digest, catalogue revision and evaluator attempts at
one stage. A ``CombinedRefusal`` records why a stage refused, as typed ``Finding``
values, and carries the #132 ``Refusal`` unchanged when the typed repair desk refused.
Guards are observations of system records; none is read from a message, a scenario
name or an expected answer.

This module has no target vocabulary and imports no target, scenario or harness.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from experiments.p04_governed_replay.interface import Clearance, Hold
from experiments.p04_refusals.model import Difference, Reason, Refusal

__all__ = [
    "ClearanceBinding",
    "CombinedRefusal",
    "Finding",
    "Guard",
    "Stage",
    "combined_reason",
]


class Stage(StrEnum):
    """The four stages at which typed clearance is bound."""

    DISPATCH = "dispatch"
    ADMISSION = "admission"
    APPROVAL = "approval"
    PROMOTION = "promotion"


class Guard(StrEnum):
    """What a combined check observed. Each refusal lists every guard that failed."""

    # provenance of a run
    UNBOUND = "unbound"  # no combined dispatch record: legacy, raw pipeline or other path
    SNAPSHOT = "snapshot"  # the run's or plan's snapshot is not the one this stage needs
    REQUEST = "request"  # the request is not the bound order's typed baseline
    ASSISTED = "assisted"  # an operator edit was applied to the run
    RESUBMITTED_EDIT = "resubmitted_edit"  # an edited value offered again as a planned input
    TICK = "tick"  # the replay decision was not the clearance bound at the same tick
    # governed history at this stage's tick
    CLEARANCE = "clearance"  # #134 paused or refused now; the typed holds are kept
    # catalogue and stage order
    CATALOGUE = "catalogue"  # the run's plan snapshot is not the catalogue's current plan
    STAGE_ORDER = "stage_order"  # the earlier stage was not bound through this path
    # evaluator-side role and rejection evidence (#136 seam)
    EVIDENCE = "evidence"
    # an existing layer refused after every combined check passed
    TYPED = "typed"  # the #132 typed desk refused; its ``Refusal`` is carried
    DELEGATED = "delegated"  # a #127 audit or the #127 v2/v3 entry point refused


@dataclass(frozen=True, slots=True)
class Finding:
    """One failed guard: where, what was required and what was observed.

    ``holds`` carries the #134 typed holds for a ``clearance`` finding, so
    ``expired``, ``dispute``, ``learner`` and ``diverged`` stay distinct. ``cause`` is
    the diagnostic of an evaluator call that raised (``evidence`` guard, observed
    ``evaluator_error``); it is for people and is never read by a check.
    """

    guard: Guard
    where: str
    expected: str
    observed: str
    holds: tuple[Hold, ...] = ()
    cause: str = ""


@dataclass(frozen=True, slots=True)
class ClearanceBinding:
    """One #134 clearance bound to a stage, a tick, a plan snapshot and attempts.

    ``catalogue`` is the catalogue's current (revision, digest) for the procedure at
    the tick, or ``None`` at dispatch of a plan the catalogue does not hold.
    ``attempts`` pairs each run id with its evaluator ledger seal ("" before sealing).
    ``reference`` names the order, admission or approval the binding belongs to.
    ``consistent`` records that the replay decision equalled the mapped clearance at
    the same tick (dispatch only; ``True`` at the other stages, which do not replay).
    ``observations`` is the evaluator's digest of its own observations of the run,
    committed when dispatch completed and checked against the run, seal, plan snapshot
    and initial records (dispatch only; "" when no seam or no valid commitment).
    """

    sequence: int
    stage: Stage
    tick: int
    clearance: Clearance
    plan: str
    procedure: str
    revision: int
    digest: str
    catalogue: tuple[int, str] | None
    attempts: tuple[tuple[str, str], ...]
    reference: str
    consistent: bool = True
    observations: str = ""


def combined_reason(findings: tuple[Finding, ...], preview: Reason | None) -> Reason:
    """One #132 reason for a combined refusal; never chooses between classes.

    Every combined guard has no prereg-3 class, so it counts as ``unclassified``. A
    ``typed`` finding carries the #132 desk's own reason. ``preview`` is the reason the
    #132 checks give for the same input, computed without mutation, or ``None`` when
    they find nothing. One class gives that class; more than one gives ``ambiguous``.
    """
    reasons: set[Reason] = set()
    for finding in findings:
        if finding.guard is not Guard.TYPED:
            reasons.add(Reason.UNCLASSIFIED)
    if preview is not None:
        reasons.add(preview)
    if len(reasons) == 1:
        return next(iter(reasons))
    return Reason.AMBIGUOUS if reasons else Reason.UNCLASSIFIED


@dataclass(frozen=True, slots=True)
class CombinedRefusal:
    """A refused stage. Nothing else changed: no seal, record, consumption or catalogue.

    ``reason`` uses the #132 vocabulary. ``preview`` keeps the #132 differences that a
    non-mutating preview or explicit typed comparison observed for the same input;
    ``typed`` is the #132 desk's own ``Refusal`` when the desk itself refused.
    """

    sequence: int
    stage: Stage
    tick: int
    reference: str
    findings: tuple[Finding, ...]
    reason: Reason
    preview: tuple[Difference, ...] = ()
    clearance: Clearance | None = None
    typed: Refusal | None = None
    note: str = ""

    @property
    def guards(self) -> frozenset[Guard]:
        return frozenset(f.guard for f in self.findings)
