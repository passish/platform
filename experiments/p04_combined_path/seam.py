"""Typed seam for evaluator-backed role, rejection and effect evidence (#136 contract 2).

The combined path never imports an evaluator package. An evaluator-side adapter (for
#136 contract 2, ``evaluation.p04_combined_path.adapter``) implements ``EffectEvidence``
and is injected through ``compose``:

- ``instrument`` wraps the target at dispatch, below the pipeline's own recorder, so
  the evaluator keeps its own observations of every call. The replayer never sees them.
- ``commit`` is called once, when dispatch completes, and returns an
  ``ObservationCommitment``: the digest of the evaluator's own observations of that
  run, bound to the run, its seal, the plan snapshot and the observed initial records.
  The system keeps only the digest in the dispatch binding, never the observations.
- ``assess`` returns an ``Assessment`` for one run from the evaluator's records only,
  or ``None`` when it has no observations of that run.

An ``Assessment`` is bound to the exact run, the attempt's ledger seal, the plan
snapshot digest the evaluator instrumented and the evaluator-observed initial records,
and it carries a digest of the target observations. That digest must equal the one
committed at dispatch, so a later assessment cannot substitute other observations.
The combined desk accepts it only when every binding matches the system's own
records and the evaluator gives an explicit affirmative confirmation: role matched,
no rejection, no regression, effect confirmed and an original ``verified`` verdict.
Every ``UNKNOWN`` refuses. Approval and promotion fail closed when no seam is
connected. An exception raised by ``assess`` is an ``EVALUATOR_ERROR`` objection, a
typed evidence refusal with the exception as its diagnostic cause, never a pass and
never a crash of the stage. This module has no target vocabulary.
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
    "ObservationCommitment",
    "Confirmation",
    "Connection",
    "EVALUATOR_ERROR",
    "EffectEvidence",
    "Expected",
    "Regression",
    "Rejection",
    "RoleMatch",
    "commitment_problems",
    "objections",
]

_HEX64 = re.compile(r"[0-9a-f]{64}")
# what an evidence finding observed when the evaluator's assessment call raised
EVALUATOR_ERROR = "evaluator_error"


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


@dataclass(frozen=True, slots=True)
class ObservationCommitment:
    """The evaluator's digest of its own observations of one run, at dispatch completion."""

    run: str
    seal: str
    plan: str
    initial: str
    observations: str


class EffectEvidence(Protocol):
    def commit(
        self, record: AttemptRecord, evidence: EvidenceRecord
    ) -> ObservationCommitment | None: ...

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
    observations: str  # committed at dispatch completion; "" when no binding exists


def commitment_problems(commitment: object, expected: Expected) -> tuple[str, ...]:
    """Field names of a dispatch-time commitment that do not bind to this run.

    ``expected.observations`` is ignored here: it is what the commitment establishes.
    """
    if type(commitment) is not ObservationCommitment:
        return ("commitment",)
    problems = [
        name
        for name, want, got in (
            ("run", expected.run, commitment.run),
            ("seal", expected.seal, commitment.seal),
            ("plan", expected.plan, commitment.plan),
            ("initial", expected.initial, commitment.initial),
        )
        if type(got) is not str or got != want
    ]
    observations = commitment.observations
    if type(observations) is not str or not _HEX64.fullmatch(observations):
        problems.append("observations")
    return tuple(problems)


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
    if not _HEX64.fullmatch(expected.observations):
        found.append((f"{run}.observations", "a dispatch-time observation binding", "missing"))
    elif (
        type(assessment.observations) is not str or assessment.observations != expected.observations
    ):
        found.append((f"{run}.observations", "the observations committed at dispatch",
                      "substituted or missing"))  # fmt: skip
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
