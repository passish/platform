"""Explicit mappers between documents, frozen types and the typed components (#132).

``submission_from_document`` reads a JSON-compatible document field by field. It never
unpacks a dictionary into a constructor and never raises: a document it cannot read
returns ``shape`` differences that name every unreadable field. Integers must be
exactly ``int`` (``True`` and ``1.0`` are refused), text must be nonblank and unpadded
where it identifies something, and unknown fields are refused.

``submission_for`` maps a frozen #111 plan and candidate procedure to components, so a
harness can build an unchanged twin from the system's own diagnosis. The document
mappers for refusals produce the recorded evidence format.
"""

from __future__ import annotations

from collections.abc import Mapping

from experiments.p04_learning.procedures import Procedure
from experiments.p04_refusals.model import Difference, Dimension, Refusal, StepSpec, Submission
from experiments.p04_replay.plan import Plan

__all__ = [
    "SCHEMA",
    "refusal_to_document",
    "submission_for",
    "submission_from_document",
    "submission_to_document",
]

SCHEMA = "p04-refusals-submission-1"
_TEXT = ("tenant", "product", "procedure", "base_digest", "role", "failed_run")
_INTEGERS = ("base_revision", "revision")
_STEP = ("action", "locator", "assertion")
_FIELDS = frozenset({"schema", "steps", *_TEXT, *_INTEGERS})


def _shape(where: str, expected: str, value: object) -> Difference:
    return Difference(Dimension.SHAPE, where, expected, type(value).__name__)


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip()) and value == value.strip()


def submission_from_document(document: object) -> Submission | tuple[Difference, ...]:
    """Map a document to a ``Submission``, or return every shape problem found."""
    if not isinstance(document, Mapping):
        return (_shape("document", "mapping", document),)
    problems: list[Difference] = []
    if document.get("schema") != SCHEMA:
        problems.append(_shape("schema", SCHEMA, document.get("schema")))
    for name in sorted(set(document) - _FIELDS, key=str):
        problems.append(Difference(Dimension.SHAPE, str(name), "no such field", "present"))
    texts: dict[str, str] = {}
    for name in _TEXT:
        value = document.get(name)
        if isinstance(value, str) and _text(value):
            texts[name] = value
        else:
            problems.append(_shape(name, "nonblank unpadded text", value))
    integers: dict[str, int] = {}
    for name in _INTEGERS:
        value = document.get(name)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 1:
            integers[name] = value
        else:
            problems.append(_shape(name, "positive int", value))
    raw = document.get("steps")
    steps: list[StepSpec] = []
    if not isinstance(raw, list) or not raw:
        problems.append(_shape("steps", "nonempty list", raw))
    else:
        for index, item in enumerate(raw):
            if not isinstance(item, Mapping) or set(item) != set(_STEP):
                problems.append(_shape(f"steps[{index}]", "action, locator, assertion", item))
                continue
            values = [item[name] for name in _STEP]
            text = [value for value in values if isinstance(value, str) and _text(value)]
            for name, value in zip(_STEP, values, strict=True):
                if not _text(value):
                    problems.append(
                        _shape(f"steps[{index}].{name}", "nonblank unpadded text", value)
                    )
            if len(text) == len(_STEP):
                steps.append(StepSpec(*text))
    if problems:
        return tuple(problems)
    return Submission(
        tenant=texts["tenant"],
        product=texts["product"],
        procedure=texts["procedure"],
        base_revision=integers["base_revision"],
        base_digest=texts["base_digest"],
        revision=integers["revision"],
        role=texts["role"],
        steps=tuple(steps),
        failed_run=texts["failed_run"],
    )


def submission_to_document(submission: Submission) -> dict[str, object]:
    return {
        "schema": SCHEMA,
        "tenant": submission.tenant,
        "product": submission.product,
        "procedure": submission.procedure,
        "base_revision": submission.base_revision,
        "base_digest": submission.base_digest,
        "revision": submission.revision,
        "role": submission.role,
        "steps": [
            {"action": s.action, "locator": s.locator, "assertion": s.assertion}
            for s in submission.steps
        ],
        "failed_run": submission.failed_run,
    }


def submission_for(base: Plan, candidate: Procedure, failed_run: str) -> Submission:
    """Components of ``candidate`` as a repair of ``base``, in the base's role."""
    return Submission(
        tenant=candidate.scope.tenant,
        product=candidate.scope.product,
        procedure=candidate.key,
        base_revision=base.procedure.revision,
        base_digest=base.digest,
        revision=candidate.revision,
        role=base.role,
        steps=tuple(StepSpec(s.action, s.locator, s.assertion) for s in candidate.steps),
        failed_run=failed_run,
    )


def refusal_to_document(refusal: Refusal) -> dict[str, object]:
    return {
        "sequence": refusal.sequence,
        "stage": str(refusal.stage),
        "reason": str(refusal.reason),
        "subject": [refusal.tenant, refusal.product, refusal.procedure],
        "candidate": refusal.candidate,
        "base_revision": refusal.base_revision,
        "current": [refusal.current_revision, refusal.current_digest],
        "failure": list(refusal.failure),
        "evidence": [list(pair) for pair in refusal.evidence],
        "reviewer": refusal.reviewer,
        "differences": [
            [str(d.dimension), d.where, d.expected, d.observed] for d in refusal.differences
        ],
        "delegated": None if refusal.delegated is None else str(refusal.delegated),
        "note": refusal.note,
    }
