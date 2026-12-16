"""Typed, scoped validation of one operator input replacement before dispatch (#127).

An ``Edit`` names one existing replay input of one exact procedure revision: tenant and
product, procedure key and digest, role, dataset, step and slot, the value the operator
expects to replace and the replacement. ``validate`` refuses before anything is
dispatched when any rule fails:

- the kind is not ``EditKind.REPLACE_INPUT`` or the actor is blank, padded or the
  automation identity;
- scope, procedure, revision digest, role or dataset differ from the plan and request;
- the actor holds no active operator grant for that exact scope, procedure and role;
- the request already carries overrides (current limit: one replacement per attempt);
- the step does not exist, the slot is unknown or belongs to another step;
- the slot's current value depends on the visible page (row and choice slots) or on a
  decision whose pinned revision is no longer current, so it is unresolved before
  dispatch;
- the expected value is not the value the replayer would dispatch (a stale edit);
- the replacement is not a permitted value for the slot: same as the current value,
  padded, too long, not printable, not a plain decimal number for a number slot, or
  outside the current approved decision bound.

A validated edit changes only the request overrides. The plan, its digest and its
assertions are unchanged. The ``EditRecord`` carries the actor, step, slot, kind and
salted SHA-256 commitments to the before and after values, never the raw values. This
module has no target vocabulary.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, replace
from enum import StrEnum

from experiments.p04_discovery.knowledge import Knowledge
from experiments.p04_learning.claims import Scope
from experiments.p04_replay.plan import Plan, Slot, SlotKind, constraint
from experiments.p04_replay.replay import Policy, Request
from experiments.p04_resilient_replay.attempt import is_automation

__all__ = [
    "MAX_LENGTH",
    "Edit",
    "EditKind",
    "EditRecord",
    "OperatorGrant",
    "Operators",
    "Validated",
    "assertions_digest",
    "canonical_operator",
    "commitment",
    "current_value",
    "validate",
]

MAX_LENGTH = 64
"""Longest permitted replacement, in characters."""

_NUMBER = re.compile(r"0|[1-9][0-9]*")


class EditKind(StrEnum):
    REPLACE_INPUT = "replace_input"


def canonical_operator(value: object) -> str:
    """Return the operator name, refusing blank, padded or automation identities."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("operator must be a nonblank name")
    if value != value.strip():
        raise ValueError("operator name must not be padded")
    if is_automation(value):
        raise ValueError("the automation identity cannot edit an input")
    return value


@dataclass(frozen=True, slots=True)
class OperatorGrant:
    scope: Scope
    procedure: str
    role: str
    operator: str
    revision: int
    active: bool


_Key = tuple[Scope, str, str, str]


class Operators:
    """Append-only operator grants per (scope, procedure, role, operator); no wildcards."""

    def __init__(self) -> None:
        self._history: dict[_Key, list[OperatorGrant]] = {}

    def _append(
        self, scope: Scope, procedure: str, role: str, operator: str, active: bool
    ) -> OperatorGrant:
        if not isinstance(scope, Scope):
            raise ValueError("scope must be a Scope")
        for name, value in (("procedure", procedure), ("role", role)):
            if not isinstance(value, str) or not value.strip() or value != value.strip():
                raise ValueError(f"{name} must be a nonblank, unpadded key")
        name = canonical_operator(operator)
        history = self._history.setdefault((scope, procedure, role, name), [])
        entry = OperatorGrant(scope, procedure, role, name, len(history) + 1, active)
        history.append(entry)
        return entry

    def grant(self, scope: Scope, procedure: str, role: str, operator: str) -> OperatorGrant:
        return self._append(scope, procedure, role, operator, True)

    def revoke(self, scope: Scope, procedure: str, role: str, operator: str) -> OperatorGrant:
        current = self.current(scope, procedure, role, operator)
        if current is None or not current.active:
            raise ValueError("there is no active operator grant to revoke")
        return self._append(scope, procedure, role, operator, False)

    def current(
        self, scope: Scope, procedure: str, role: str, operator: str
    ) -> OperatorGrant | None:
        history = self._history.get((scope, procedure, role, operator))
        return history[-1] if history else None


@dataclass(frozen=True, slots=True)
class Edit:
    """An operator's request to replace one existing input of one attempt."""

    scope: Scope
    procedure: str
    digest: str
    role: str
    dataset: str
    step: int
    slot: str
    expected: str
    replacement: str
    actor: str
    kind: EditKind = EditKind.REPLACE_INPUT


@dataclass(frozen=True, slots=True)
class EditRecord:
    """The attributable intervention record. It holds commitments, not raw values."""

    id: str
    scope: Scope
    procedure: str
    revision: int
    digest: str
    role: str
    dataset: str
    step: int
    slot: str
    kind: EditKind
    actor: str
    grant_revision: int
    before: str
    after: str
    assertions: str

    def document(self) -> dict[str, object]:
        """Plain JSON-compatible document, field by field."""
        return {
            "id": self.id,
            "tenant": self.scope.tenant,
            "product": self.scope.product,
            "procedure": self.procedure,
            "revision": self.revision,
            "digest": self.digest,
            "role": self.role,
            "dataset": self.dataset,
            "step": self.step,
            "slot": self.slot,
            "kind": str(self.kind),
            "actor": self.actor,
            "grant_revision": self.grant_revision,
            "before": self.before,
            "after": self.after,
            "assertions": self.assertions,
        }


@dataclass(frozen=True, slots=True)
class Validated:
    """A validated edit: the edited request, the record and what the hook must see."""

    request: Request
    record: EditRecord
    field: str
    replacement: str


def commitment(edit_id: str, slot: str, value: str) -> str:
    """Salted SHA-256 of one value. Low-entropy values remain guessable from it."""
    return hashlib.sha256(f"{edit_id}\x00{slot}\x00{value}".encode()).hexdigest()


def assertions_digest(plan: Plan) -> str:
    body = "\x00".join(step.assertion for step in plan.procedure.steps)
    return hashlib.sha256(body.encode()).hexdigest()


def current_value(plan: Plan, slot: Slot, request: Request) -> str:
    """The value the #111 replayer dispatches for a number or text slot with no override.

    Mirrors ``Replayer._default`` and ``Replayer._number``; a contract test compares
    it with the bindings of real runs under both policies.
    """
    if slot.kind is SlotKind.TEXT:
        return f"{slot.demonstrated} {request.dataset}"
    if slot.kind is not SlotKind.NUMBER:
        raise ValueError(f"{slot.name}: depends on the visible page and is unresolved")
    if request.policy is Policy.BOUNDARY:
        for pinned in plan.constraints:
            if pinned.subject == slot.field and pinned.value is not None:
                return str(pinned.value)
    return slot.demonstrated


def _permitted(plan: Plan, slot: Slot, current: str, value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("replacement must be text")
    if not value or value != value.strip():
        raise ValueError("replacement must be nonblank and unpadded")
    if len(value) > MAX_LENGTH or not value.isprintable():
        raise ValueError(f"replacement must be printable and at most {MAX_LENGTH} characters")
    if value == current:
        raise ValueError("replacement equals the current value")
    if slot.kind is SlotKind.NUMBER:
        if not _NUMBER.fullmatch(value):
            raise ValueError("replacement for a number slot must be a plain decimal number")
        for pinned in plan.constraints:
            if pinned.subject == slot.field and not pinned.allows(int(value)):
                raise ValueError(
                    f"replacement violates the approved {pinned.bound} "
                    f"(decision revision {pinned.revision})"
                )
    return value


def validate(
    edit: Edit,
    plan: Plan,
    request: Request,
    *,
    operators: Operators,
    knowledge: Knowledge,
    edit_id: str,
) -> Validated:
    """Check one edit against the plan, request, grants and current decisions.

    Raises ``ValueError`` naming the first failed rule. Messages never contain the
    expected, current or replacement value.
    """
    if type(edit) is not Edit:
        raise ValueError("edit must be an Edit")
    if not isinstance(edit.kind, EditKind) or edit.kind is not EditKind.REPLACE_INPUT:
        raise ValueError("edit kind must be EditKind.REPLACE_INPUT")
    actor = canonical_operator(edit.actor)
    procedure = plan.procedure
    if edit.scope != request.scope or edit.scope != procedure.scope:
        raise ValueError("edit scope differs from the request or procedure scope")
    if edit.procedure != procedure.key:
        raise ValueError("edit names another procedure")
    if edit.digest != plan.digest:
        raise ValueError("edit names another procedure revision (stale plan)")
    if edit.role != request.role or request.role != plan.role:
        raise ValueError("edit role differs from the request or demonstrated role")
    if edit.dataset != request.dataset:
        raise ValueError("edit names another attempt dataset")
    grant = operators.current(edit.scope, edit.procedure, edit.role, actor)
    if grant is None or not grant.active:
        raise ValueError("actor holds no active operator grant for this scope, procedure and role")
    if request.overrides:
        raise ValueError("limit: the request already carries overrides")
    if type(edit.step) is not int or not 0 <= edit.step < len(procedure.steps):
        raise ValueError("edit step does not exist")
    slots = {slot.name: slot for slot in plan.slots}
    if not isinstance(edit.slot, str) or edit.slot not in slots:
        raise ValueError("edit names an unknown input")
    slot = slots[edit.slot]
    if slot.step != edit.step:
        raise ValueError("edit input belongs to another step")
    if slot.kind in (SlotKind.ROW, SlotKind.CHOICE):
        raise ValueError(f"unresolved dependency: {slot.kind} input depends on the visible page")
    for pinned in plan.constraints:
        if pinned.subject == slot.field and constraint(knowledge, pinned.subject) != pinned:
            raise ValueError("unresolved dependency: the pinned decision is no longer current")
    current = current_value(plan, slot, request)
    if not isinstance(edit.expected, str) or edit.expected != current:
        raise ValueError("stale edit: expected value differs from the value to be dispatched")
    value = _permitted(plan, slot, current, edit.replacement)
    record = EditRecord(
        id=edit_id,
        scope=edit.scope,
        procedure=procedure.key,
        revision=procedure.revision,
        digest=plan.digest,
        role=edit.role,
        dataset=edit.dataset,
        step=edit.step,
        slot=slot.name,
        kind=edit.kind,
        actor=actor,
        grant_revision=grant.revision,
        before=commitment(edit_id, slot.name, current),
        after=commitment(edit_id, slot.name, value),
        assertions=assertions_digest(plan),
    )
    edited = replace(request, overrides=((slot.name, value),))
    return Validated(edited, record, slot.name.split(".", 1)[1], value)
