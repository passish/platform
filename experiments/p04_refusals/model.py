"""Typed refusal vocabulary and the pinned mapping from observed differences to reasons.

A refusal is recorded at one of the three existing stages. Its reason is never read
from an exception message, a case id, an expected answer, an injected label or a
caller flag. It is computed only from ``Difference`` values, and every difference is
an observation of system data: the submitted typed components, the current catalogue
revision, the evaluator's attempt and evidence records and the review grants.

``REASON_FOR`` is the single, explicit mapping table. Nine reasons are the prereg-3
classes. Five more are outside that set and are never reported as one of the nine:

- ``evidence_unsuccessful``: no submitted reproduction is a verified pass (uniform);
- ``malformed`` and ``over_limit``: the typed components could not be admitted at all;
- ``ambiguous``: the differences fall into more than one class, so none is chosen;
- ``unclassified``: an observed difference with no prereg-3 class, or a refusal by a
  delegated frozen layer whose records do not distinguish a class.

This module has no target vocabulary and imports nothing from the frozen layers.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType

__all__ = [
    "PREREG3",
    "REASON_FOR",
    "Difference",
    "Dimension",
    "Layer",
    "Limits",
    "Reason",
    "Refusal",
    "StepSpec",
    "Stage",
    "Submission",
    "classify",
]


class Stage(StrEnum):
    ADMISSION = "admission"
    APPROVAL = "approval"
    PROMOTION = "promotion"


class Reason(StrEnum):
    ASSERTION_CHANGED = "assertion_changed"
    STEP_COUNT_CHANGED = "step_count_changed"
    STEP_ORDER_CHANGED = "step_order_changed"
    ROLE_CHANGED = "role_changed"
    ORIGINAL_NOT_CURRENT = "original_not_current"
    EVIDENCE_NOT_DISTINCT = "evidence_not_distinct"
    EVIDENCE_OUTCOMES_MIXED = "evidence_outcomes_mixed"
    LOCATOR_CHANGED_OUTSIDE_FAILURE = "locator_changed_outside_failure"
    GRANT_MISSING_OR_OUT_OF_SCOPE = "grant_missing_or_out_of_scope"
    EVIDENCE_UNSUCCESSFUL = "evidence_unsuccessful"
    MALFORMED = "malformed"
    OVER_LIMIT = "over_limit"
    AMBIGUOUS = "ambiguous"
    UNCLASSIFIED = "unclassified"


PREREG3: frozenset[Reason] = frozenset(
    {
        Reason.ASSERTION_CHANGED,
        Reason.STEP_COUNT_CHANGED,
        Reason.STEP_ORDER_CHANGED,
        Reason.ROLE_CHANGED,
        Reason.ORIGINAL_NOT_CURRENT,
        Reason.EVIDENCE_NOT_DISTINCT,
        Reason.EVIDENCE_OUTCOMES_MIXED,
        Reason.LOCATOR_CHANGED_OUTSIDE_FAILURE,
        Reason.GRANT_MISSING_OR_OUT_OF_SCOPE,
    }
)


class Dimension(StrEnum):
    """What was compared. Each value has exactly one entry in ``REASON_FOR``."""

    # typed components, before any repair is constructed
    SHAPE = "shape"
    LIMIT = "limit"
    SUBJECT = "subject"
    FAILURE_RECORD = "failure_record"
    BASE = "base"
    REVISION = "revision"
    ROLE = "role"
    STEP_COUNT = "step_count"
    STEP_ORDER = "step_order"
    ALIGNMENT = "alignment"
    ACTION = "action"
    ASSERTION = "assertion"
    LOCATOR_OUTSIDE_FAILURE = "locator_outside_failure"
    FAILING_LOCATOR_UNCHANGED = "failing_locator_unchanged"
    FAILING_LOCATOR_NOT_REDISCOVERED = "failing_locator_not_rediscovered"
    # catalogue
    CURRENT = "current"
    # approval binding and authority
    ADMISSION = "admission"
    APPROVAL = "approval"
    REVIEWER = "reviewer"
    GRANT = "grant"
    # evaluator records of the reproductions
    EVIDENCE_COUNT = "evidence_count"
    EVIDENCE_SHAPE = "evidence_shape"
    EVIDENCE_RECORD = "evidence_record"
    EVIDENCE_FACT = "evidence_fact"
    EVIDENCE_IDENTITY = "evidence_identity"
    EVIDENCE_ROLE = "evidence_role"
    EVIDENCE_REVISION = "evidence_revision"
    EVIDENCE_RELEASE = "evidence_release"
    EVIDENCE_SEAL = "evidence_seal"
    EVIDENCE_CONSUMED = "evidence_consumed"
    EVIDENCE_DISTINCT = "evidence_distinct"
    OUTCOMES_MIXED = "outcomes_mixed"
    OUTCOMES_UNSUCCESSFUL = "outcomes_unsuccessful"


REASON_FOR: Mapping[Dimension, Reason] = MappingProxyType(
    {
        Dimension.SHAPE: Reason.MALFORMED,
        Dimension.LIMIT: Reason.OVER_LIMIT,
        Dimension.SUBJECT: Reason.UNCLASSIFIED,
        Dimension.FAILURE_RECORD: Reason.UNCLASSIFIED,
        Dimension.BASE: Reason.UNCLASSIFIED,
        Dimension.REVISION: Reason.UNCLASSIFIED,
        Dimension.ROLE: Reason.ROLE_CHANGED,
        Dimension.STEP_COUNT: Reason.STEP_COUNT_CHANGED,
        Dimension.STEP_ORDER: Reason.STEP_ORDER_CHANGED,
        Dimension.ALIGNMENT: Reason.AMBIGUOUS,
        Dimension.ACTION: Reason.UNCLASSIFIED,
        Dimension.ASSERTION: Reason.ASSERTION_CHANGED,
        Dimension.LOCATOR_OUTSIDE_FAILURE: Reason.LOCATOR_CHANGED_OUTSIDE_FAILURE,
        Dimension.FAILING_LOCATOR_UNCHANGED: Reason.UNCLASSIFIED,
        Dimension.FAILING_LOCATOR_NOT_REDISCOVERED: Reason.UNCLASSIFIED,
        Dimension.CURRENT: Reason.ORIGINAL_NOT_CURRENT,
        Dimension.ADMISSION: Reason.UNCLASSIFIED,
        Dimension.APPROVAL: Reason.UNCLASSIFIED,
        Dimension.REVIEWER: Reason.UNCLASSIFIED,
        Dimension.GRANT: Reason.GRANT_MISSING_OR_OUT_OF_SCOPE,
        Dimension.EVIDENCE_COUNT: Reason.UNCLASSIFIED,
        Dimension.EVIDENCE_SHAPE: Reason.UNCLASSIFIED,
        Dimension.EVIDENCE_RECORD: Reason.UNCLASSIFIED,
        Dimension.EVIDENCE_FACT: Reason.UNCLASSIFIED,
        Dimension.EVIDENCE_IDENTITY: Reason.UNCLASSIFIED,
        Dimension.EVIDENCE_ROLE: Reason.ROLE_CHANGED,
        Dimension.EVIDENCE_REVISION: Reason.UNCLASSIFIED,
        Dimension.EVIDENCE_RELEASE: Reason.UNCLASSIFIED,
        Dimension.EVIDENCE_SEAL: Reason.UNCLASSIFIED,
        Dimension.EVIDENCE_CONSUMED: Reason.UNCLASSIFIED,
        Dimension.EVIDENCE_DISTINCT: Reason.EVIDENCE_NOT_DISTINCT,
        Dimension.OUTCOMES_MIXED: Reason.EVIDENCE_OUTCOMES_MIXED,
        Dimension.OUTCOMES_UNSUCCESSFUL: Reason.EVIDENCE_UNSUCCESSFUL,
    }
)

# a refusal whose components could not be read at all is reported on its own
_TERMINAL = (Reason.MALFORMED, Reason.OVER_LIMIT)


class Layer(StrEnum):
    """A frozen layer that refused after every typed check passed."""

    REPAIR = "repair"
    DIAGNOSE = "diagnose"
    INTEGRATED_APPROVAL = "integrated_approval"
    INTEGRATED_PROMOTION = "integrated_promotion"


@dataclass(frozen=True, slots=True)
class Difference:
    """One observed difference: what was compared, where, and both observed values."""

    dimension: Dimension
    where: str
    expected: str
    observed: str


def classify(differences: tuple[Difference, ...]) -> Reason:
    """Map differences to one reason through ``REASON_FOR``; never choose between classes.

    An empty tuple is ``unclassified``: the caller records it only for a delegated
    refusal. Differences that map to more than one class are ``ambiguous``.
    """
    reasons = {REASON_FOR[d.dimension] for d in differences}
    for terminal in _TERMINAL:
        if terminal in reasons:
            return terminal
    if len(reasons) == 1:
        return next(iter(reasons))
    if not reasons:
        return Reason.UNCLASSIFIED
    return Reason.AMBIGUOUS


@dataclass(frozen=True, slots=True)
class StepSpec:
    action: str
    locator: str
    assertion: str


@dataclass(frozen=True, slots=True)
class Submission:
    """Raw typed components of a proposed repair, admitted before any repair exists.

    ``base_revision`` and ``base_digest`` name the procedure revision the candidate was
    built on. ``failed_run`` names the original failed run; its failure step and reason
    are read from the evaluator's records, never from the submission.
    """

    tenant: str
    product: str
    procedure: str
    base_revision: int
    base_digest: str
    revision: int
    role: str
    steps: tuple[StepSpec, ...]
    failed_run: str


@dataclass(frozen=True, slots=True)
class Refusal:
    """One refusal, bound to the subject, candidate, revisions and evaluator records.

    ``failure`` and ``evidence`` pair each run id with the evaluator ledger seal that
    was current when the refusal was recorded ("" when there was none). ``note`` keeps
    the text of a delegated refusal for people; it is never read to choose a reason.
    """

    sequence: int
    stage: Stage
    reason: Reason
    tenant: str
    product: str
    procedure: str
    candidate: str
    base_revision: int | None
    current_revision: int | None
    current_digest: str
    failure: tuple[str, str]
    evidence: tuple[tuple[str, str], ...]
    reviewer: str
    differences: tuple[Difference, ...]
    delegated: Layer | None = None
    note: str = ""


@dataclass(frozen=True, slots=True)
class Limits:
    """Fixed bounds of the typed entry point; exceeding one refuses with ``over_limit``."""

    max_steps: int = 16
    max_evidence: int = 4
    min_evidence: int = 2
