"""Explicit shape checks for submitted #111 runs, before any other use (#132, 1.1).

A submitted run is caller-held data. Before its id is hashed, its facts are mapped,
its fingerprint is taken or it is bound into a refusal record, every field is checked
by exact type: ``Run`` itself, nonblank ``str`` ids and texts, exact ``int`` revisions,
indices and pin revisions (``bool`` and ``float`` refused), the ``Status`` and
``Policy`` enums, exact ``bool`` for ``cleaned``, tuples of the declared element types
and a ``Request`` with a ``Scope``. The checks only read attributes declared by the
frozen slotted dataclasses; nothing is caught. A run that fails is reported as
``evidence_shape`` differences naming its position and field and is not used further.
This module has no target vocabulary.
"""

from __future__ import annotations

from experiments.p04_learning.claims import Scope
from experiments.p04_refusals.model import Difference, Dimension, StepSpec, Submission
from experiments.p04_replay.replay import Policy, Request, Run, Status, StepRecord

__all__ = ["is_id", "run_shape", "submission_shape"]


def is_id(value: object) -> bool:
    """A nonblank, unpadded ``str`` (``str`` subclasses refused)."""
    return type(value) is str and bool(value.strip()) and value == value.strip()


def _text(value: object) -> bool:
    return type(value) is str


def _int(value: object) -> bool:
    return type(value) is int


def _pairs(value: object, second: type) -> bool:
    return type(value) is tuple and all(
        type(item) is tuple and len(item) == 2 and _text(item[0]) and type(item[1]) is second
        for item in value
    )


def _request(value: object) -> list[str]:
    if type(value) is not Request:
        return ["request"]
    bad: list[str] = []
    if (
        type(value.scope) is not Scope
        or not is_id(value.scope.tenant)
        or not is_id(value.scope.product)
    ):
        bad.append("request.scope")
    for name in ("role", "dataset"):
        if not is_id(getattr(value, name)):
            bad.append(f"request.{name}")
    if not isinstance(value.policy, Policy):
        bad.append("request.policy")
    if not _pairs(value.overrides, str):
        bad.append("request.overrides")
    return bad


def _step(value: object) -> bool:
    return (
        type(value) is StepRecord
        and _int(value.index)
        and all(_text(getattr(value, n)) for n in ("action", "locator", "expected", "observed"))
        and _pairs(value.inputs, str)
    )


def run_shape(position: int, run: object) -> tuple[Difference, ...]:
    """Every shape problem of one submitted run; empty when it may be used."""
    where = f"runs[{position}]"
    if type(run) is not Run:
        return (Difference(Dimension.EVIDENCE_SHAPE, where, "Run", type(run).__name__),)
    bad: list[str] = []
    for name in ("id", "key", "digest"):
        if not is_id(getattr(run, name)):
            bad.append(name)
    for name in ("goal", "release", "reason"):
        if not _text(getattr(run, name)):
            bad.append(name)
    if not _int(run.revision):
        bad.append("revision")
    bad += _request(run.request)
    if type(run.status) is not Status:
        bad.append("status")
    if run.failed_step is not None and not _int(run.failed_step):
        bad.append("failed_step")
    if type(run.steps) is not tuple or not all(_step(s) for s in run.steps):
        bad.append("steps")
    if not _pairs(run.bindings, str):
        bad.append("bindings")
    if not _pairs(run.decisions, int):
        bad.append("decisions")
    if type(run.cleaned) is not bool:
        bad.append("cleaned")
    return tuple(
        Difference(
            Dimension.EVIDENCE_SHAPE,
            f"{where}.{name}",
            "declared type",
            type(_field(run, name)).__name__,
        )
        for name in bad
    )


def _field(run: Run, name: str) -> object:
    value: object = run
    for part in name.split("."):
        value = getattr(value, part, None)
    return value


def submission_shape(submission: Submission) -> tuple[Difference, ...]:
    """Type problems of a caller-built ``Submission``, checked before it is mapped."""
    bad = [
        name
        for name in ("tenant", "product", "procedure", "base_digest", "role", "failed_run")
        if not _text(getattr(submission, name))
    ]
    bad += [name for name in ("base_revision", "revision") if not _int(getattr(submission, name))]
    steps = submission.steps
    if type(steps) is not tuple or not all(
        type(step) is StepSpec
        and all(_text(getattr(step, n)) for n in ("action", "locator", "assertion"))
        for step in steps
    ):
        bad.append("steps")
    return tuple(
        Difference(Dimension.SHAPE, name, "declared type", type(getattr(submission, name)).__name__)
        for name in bad
    )
