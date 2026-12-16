"""Typed seam for evaluator-backed role, rejection and effect evidence (#136 contract 2).

The combined path never imports an evaluator package. An evaluator-side adapter (for
#136 contract 2, ``evaluation.p04_combined_path.adapter``) implements ``EffectEvidence``
and is injected through ``compose``:

- ``instrument`` wraps the target at dispatch, below the pipeline's own recorder, so
  the evaluator keeps its own observations of every call. The replayer never sees them.
- ``assess`` returns an ``Assessment`` for one run from the evaluator's records only,
  or ``None`` when it has no observations of that run.

An ``Assessment`` is bound to the exact run, the attempt's ledger seal, the plan
snapshot digest the evaluator instrumented and the evaluator-observed initial records,
and it carries a digest of the target observations. The combined desk accepts it only
when every binding matches the system's own records and the evaluator gives an
explicit affirmative confirmation: role matched, no rejection, no regression, effect
confirmed and an original ``verified`` verdict. Every ``UNKNOWN`` refuses. Approval and
promotion fail closed when no seam is connected. This module has no target vocabulary.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from experiments.p04_discovery.port import Application
from experiments.p04_integration.attempts import AttemptRecord
from experiments.p04_promotion.evidence import EvidenceRecord, Verdict
from experiments.p04_replay.evaluation.recorder import Snapshot
from experiments.p04_replay.plan import Plan
from experiments.p04_replay.replay import Request

__all__ = [
    "Assessment",
    "Basis",
    "Confirmation",
    "Connection",
    "EffectEvidence",
    "Expected",
    "Regression",
    "Rejection",
    "RoleMatch",
    "objections",
]

_HEX64 = re.compile(r"[0-9a-f]{64}")


class Connection(StrEnum):
    CONNECTED = "connected"
    UNCONNECTED = "unconnected"


class Basis(StrEnum):
    """What the evaluator's confirmation rests on."""

    TEMPLATE = "template_classification"  # #136 contract 2 classification of a template
    RECORDED = "recorded_verification"  # the evaluator's recorded #111 verification
    NONE = "none"  # no evaluator check covers the run's final action


class RoleMatch(StrEnum):
    MATCHED = "matched"
    OTHER_ROLE = "other_role"
    UNKNOWN = "unknown"


class Rejection(StrEnum):
    NONE = "none"
    VISIBLE = "visible"
    SILENT = "silent"
    UNKNOWN = "unknown"


class Regression(StrEnum):
    NONE = "none"
    OBSERVED = "observed"
    UNKNOWN = "unknown"


class Confirmation(StrEnum):
    CONFIRMED = "confirmed"
    NOT_CONFIRMED = "not_confirmed"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class Assessment:
    run: str
    seal: str
    plan: str  # plan snapshot SHA-256 the evaluator instrumented
    initial: str  # fingerprint of the first records the evaluator itself observed
    observations: str  # SHA-256 over the evaluator's own observations of the run
    verdict: Verdict  # the original sealed #119 verdict
    basis: Basis
    role: RoleMatch
    rejection: Rejection
    regression: Regression
    effect: Confirmation
    detail: str = ""  # for people only; never read


class EffectEvidence(Protocol):
    def instrument(
        self, plan: Plan, request: Request, app: Application, read: Callable[[], Snapshot]
    ) -> Application: ...

    def assess(self, record: AttemptRecord, evidence: EvidenceRecord) -> Assessment | None: ...


@dataclass(frozen=True, slots=True)
class Expected:
    """What the system's own records say the assessment must be bound to."""

    run: str
    seal: str
    plan: str
    initial: str
    verdict: Verdict


def objections(assessment: object, expected: Expected) -> tuple[tuple[str, str, str], ...]:
    """(where, expected, observed) for every binding or value that cannot support promotion.

    An empty tuple is the only affirmative answer.
    """
    run = expected.run
    if assessment is None:
        return ((run, "an evaluator assessment", "missing"),)
    if type(assessment) is not Assessment:
        return ((run, "an evaluator assessment", type(assessment).__name__),)
    found: list[tuple[str, str, str]] = []
    for name, want, got in (
        ("run", expected.run, assessment.run),
        ("seal", expected.seal, assessment.seal),
        ("plan", expected.plan, assessment.plan),
        ("initial", expected.initial, assessment.initial),
    ):
        if type(got) is not str or got != want:
            found.append((f"{run}.{name}", "bound to this run's records", "stale or mismatched"))
    if type(assessment.observations) is not str or not _HEX64.fullmatch(assessment.observations):
        found.append((f"{run}.observations", "an observation digest", "missing"))
    if assessment.verdict is not Verdict.VERIFIED or expected.verdict is not Verdict.VERIFIED:
        found.append((f"{run}.verdict", str(Verdict.VERIFIED), str(assessment.verdict)))
    for name, value, good in (
        ("basis", assessment.basis, (Basis.TEMPLATE, Basis.RECORDED)),
        ("role", assessment.role, (RoleMatch.MATCHED,)),
        ("rejection", assessment.rejection, (Rejection.NONE,)),
        ("regression", assessment.regression, (Regression.NONE,)),
        ("effect", assessment.effect, (Confirmation.CONFIRMED,)),
    ):
        if not any(value is member for member in good):
            found.append((f"{run}.{name}", str(good[0]), str(value)))
    return tuple(found)
