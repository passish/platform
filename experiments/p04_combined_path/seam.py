"""Typed integration seam for evaluator-side role and rejection evidence (#136 pending).

#136 is in progress separately. The combined path does not depend on its code. It
names the interface a role and rejection classifier must provide, so #136 can be
connected without changing this package:

- ``EffectEvidence.assess`` reads only the evaluator's own ``AttemptRecord`` and
  ``EvidenceRecord`` of one run, never the learner, the plan's expected answer or a
  scenario name, and returns an ``Assessment``.
- ``Assessment`` keeps role, rejection and regression apart as typed values.
  ``UNKNOWN`` members exist so that an assessor that cannot decide says so; the
  combined desk treats every ``UNKNOWN`` as a refusal (fail closed).

``Connection`` records whether a seam was connected. With no seam, the combined desk
still enforces the #119 observed-role check and the #132 ``evidence_role`` check, and
records the seam as ``unconnected`` next to every stage. This module has no target
vocabulary.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from experiments.p04_integration.attempts import AttemptRecord
from experiments.p04_promotion.evidence import EvidenceRecord

__all__ = [
    "Assessment",
    "Connection",
    "EffectEvidence",
    "Regression",
    "Rejection",
    "RoleMatch",
    "objections",
]


class Connection(StrEnum):
    CONNECTED = "connected"
    UNCONNECTED = "unconnected"


class RoleMatch(StrEnum):
    """Did the target act for the role the order requested?"""

    MATCHED = "matched"
    OTHER_ROLE = "other_role"
    UNKNOWN = "unknown"


class Rejection(StrEnum):
    """Did the target reject the business effect the run attempted?"""

    NONE = "none"
    VISIBLE = "visible"  # the target showed a rejection
    SILENT = "silent"  # no visible rejection, and the expected effect is absent
    UNKNOWN = "unknown"


class Regression(StrEnum):
    """Did an effect outside the procedure's own expectation change?"""

    NONE = "none"
    OBSERVED = "observed"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class Assessment:
    run: str
    role: RoleMatch
    rejection: Rejection
    regression: Regression


class EffectEvidence(Protocol):
    def assess(self, record: AttemptRecord, evidence: EvidenceRecord) -> Assessment: ...


def objections(assessment: Assessment, run_id: str) -> tuple[tuple[str, str, str], ...]:
    """(where, expected, observed) for every value that cannot support promotion."""
    found: list[tuple[str, str, str]] = []
    if type(assessment) is not Assessment or assessment.run != run_id:
        return ((run_id, "an assessment of this run", type(assessment).__name__),)
    if assessment.role is not RoleMatch.MATCHED:
        found.append((f"{run_id}.role", str(RoleMatch.MATCHED), str(assessment.role)))
    if assessment.rejection is not Rejection.NONE:
        found.append((f"{run_id}.rejection", str(Rejection.NONE), str(assessment.rejection)))
    if assessment.regression is not Regression.NONE:
        found.append((f"{run_id}.regression", str(Regression.NONE), str(assessment.regression)))
    return tuple(found)
