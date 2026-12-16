"""Parameterize a learned procedure draft for replay on fresh data (#111).

A plan is built only from public discovery outputs: ``Session.drafts()``, the visible
observations in ``Session.evidence()`` and the approved decisions in the session's
knowledge. Demonstrated values become slots. Row labels are never kept as locators:
a row step is bound on fresh data by its visible position. Approved decisions become
constraints pinned to the decision revision that was read, so a later correction
makes the plan stale instead of silently changing it. This module has no target
vocabulary.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from enum import StrEnum

from experiments.p04_discovery.knowledge import Bound, Knowledge
from experiments.p04_discovery.learner import Origin, ProcedureDraft, Session, to_procedure
from experiments.p04_discovery.port import Control, InputKind, Observation
from experiments.p04_learning.claims import Scope
from experiments.p04_learning.procedures import Procedure

__all__ = [
    "Constraint",
    "Plan",
    "Slot",
    "SlotKind",
    "digest",
    "parse_locator",
    "plan",
]

ROW_SLOT = "{row-%d}"


class SlotKind(StrEnum):
    ROW = "row"
    NUMBER = "number"
    CHOICE = "choice"
    TEXT = "text"


@dataclass(frozen=True, slots=True)
class Slot:
    """One replay parameter. ``demonstrated`` is an example value, never a rule."""

    name: str
    step: int
    kind: SlotKind
    field: str
    demonstrated: str
    ordinal: int | None


@dataclass(frozen=True, slots=True)
class Constraint:
    """An approved decision read at a specific revision (0 means none was approved)."""

    subject: str
    revision: int
    bound: Bound | None
    value: int | None

    def allows(self, number: int) -> bool:
        if self.bound is None or self.value is None:
            return True
        return number <= self.value if self.bound is Bound.MAX else number >= self.value


@dataclass(frozen=True, slots=True)
class Plan:
    """A procedure revision plus the slots and constraints needed to replay it."""

    procedure: Procedure
    role: str
    release: str
    demonstration_dataset: str
    slots: tuple[Slot, ...]
    constraints: tuple[Constraint, ...]

    @property
    def digest(self) -> str:
        return digest(self.procedure)

    def slots_for(self, step: int) -> tuple[Slot, ...]:
        return tuple(slot for slot in self.slots if slot.step == step)

    def with_procedure(self, procedure: Procedure) -> Plan:
        return replace(self, procedure=procedure)


def digest(procedure: Procedure) -> str:
    """Content digest of one exact procedure revision, used to bind evidence to it."""
    body = {
        "tenant": procedure.scope.tenant,
        "product": procedure.scope.product,
        "key": procedure.key,
        "revision": procedure.revision,
        "steps": [[s.action, s.locator, s.assertion] for s in procedure.steps],
    }
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:16]


def parse_locator(text: str) -> tuple[Control, str]:
    control, _, label = text.partition(":")
    if not label:
        raise ValueError(f"locator {text!r} has no label")
    return Control(control), label


def constraint(knowledge: Knowledge, subject: str) -> Constraint:
    decided = knowledge.decision(subject)
    revision = knowledge.decision_revision(subject)
    if decided is None:
        return Constraint(subject, revision, None, None)
    return Constraint(subject, revision, decided[0], decided[1])


def _context(session: Session, draft: ProcedureDraft, index: int) -> tuple[Observation, str]:
    """The visible page the demonstrator acted on at ``index`` and its dataset."""
    prefix = tuple(
        (step.locator, tuple((p.name, p.demonstrated) for p in step.parameters))
        for step in draft.steps[:index]
    )
    step = draft.steps[index]
    for item in session.evidence():
        if (
            item.origin is Origin.DEMONSTRATION
            and item.role == draft.role
            and item.release == draft.release
            and item.path == prefix
            and item.locator == step.locator
            and item.before is not None
        ):
            return item.before, item.dataset
    raise ValueError(f"{draft.key}: no demonstration evidence for step {index}")


def _slot(observation: Observation, step: int, name: str, field: str, value: str) -> Slot:
    element = next(
        (e for e in observation.elements if e.control is Control.FIELD and e.name == name), None
    )
    if element is None or element.input is None:
        raise ValueError(f"field {name!r} was not visible at step {step}")
    if element.input is InputKind.CHOICE:
        ordinal = element.options.index(value) if value in element.options else None
        return Slot(f"s{step}.{name}", step, SlotKind.CHOICE, field, value, ordinal)
    kind = SlotKind.NUMBER if element.input is InputKind.NUMBER else SlotKind.TEXT
    return Slot(f"s{step}.{name}", step, kind, field, value, None)


def plan(session: Session, draft: ProcedureDraft, scope: Scope) -> Plan:
    """Parameterize one draft. Rows become positional slots; values become examples."""
    if session.scope != scope:
        raise ValueError("draft and plan scopes differ")
    if any(step.action == "unmapped" for step in draft.steps):
        raise ValueError(f"{draft.key}: a step has no semantic action")
    procedure = to_procedure(draft, scope)
    slots: list[Slot] = []
    steps = list(procedure.steps)
    dataset = ""
    for index, step in enumerate(draft.steps):
        observation, dataset = _context(session, draft, index)
        if step.locator.control is Control.ROW:
            rows = [e.label for e in observation.elements if e.control is Control.ROW]
            name = ROW_SLOT % index
            slots.append(
                Slot(
                    name,
                    index,
                    SlotKind.ROW,
                    "",
                    step.locator.label,
                    rows.index(step.locator.label),
                )
            )
            steps[index] = replace(steps[index], locator=f"{Control.ROW}:{name}")
        for parameter in step.parameters:
            slots.append(
                _slot(observation, index, parameter.name, parameter.field, parameter.demonstrated)
            )
    subjects = sorted({s.field for s in slots if s.kind is SlotKind.NUMBER})
    constraints = tuple(constraint(session.knowledge, subject) for subject in subjects)
    approved = {f"decision:{c.subject}" for c in constraints if c.bound is not None}
    if not set(draft.constraints) <= approved:
        raise ValueError(f"{draft.key}: draft constraints are not bound to number slots")
    return Plan(
        procedure=replace(procedure, steps=tuple(steps)),
        role=draft.role,
        release=draft.release,
        demonstration_dataset=dataset,
        slots=tuple(slots),
        constraints=constraints,
    )
