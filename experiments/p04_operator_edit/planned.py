"""Evaluator-owned planned orders and operator edits from a planned baseline (#127, v2).

A planned replay predeclares dataset parameters as ``Request.overrides``. The first
version (``edit.validate``) refuses any request that already carries overrides, so a
planned number cannot be edited, while a raw override sent straight to the pipeline
passes as autonomous. This module binds the typed baseline request to an immutable,
sealed ``PlannedOrder`` before replay:

- ``bind_order`` checks the exact scope, procedure, digest, revision, role, dataset,
  policy and arguments. Arguments must name known slots once each, as unpadded
  printable text; numbers must be plain decimals within the current approved bound.
- ``PlannedOrder.request()`` is the only request that counts as the baseline. Any
  other request is an unattributed difference.
- ``validate_planned_edit`` replaces one number or text slot from that baseline. The
  expected value must be the planned value, or the replayer's default when the slot
  is not planned. Every other planned value, including row and choice values, is kept.
  Grants, current decisions and permitted replacements are checked as in version 1.

This module has no target vocabulary and changes no frozen file.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace

from experiments.p04_discovery.knowledge import Knowledge
from experiments.p04_learning.claims import Scope
from experiments.p04_operator_edit.edit import (
    MAX_LENGTH,
    Edit,
    EditKind,
    EditRecord,
    Operators,
    Validated,
    _permitted,  # frozen v1 rule for permitted replacements, reused unchanged
    assertions_digest,
    canonical_operator,
    commitment,
    current_value,
)
from experiments.p04_replay.plan import Plan, Slot, SlotKind, constraint
from experiments.p04_replay.replay import Policy, Request

__all__ = [
    "Arguments",
    "PlannedOrder",
    "bind_order",
    "check_plan",
    "order_seal",
    "same_request",
    "validate_planned_edit",
]

Arguments = tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class PlannedOrder:
    """The exact baseline of one planned replay, sealed by the evaluator."""

    id: str
    scope: Scope
    procedure: str
    revision: int
    digest: str
    role: str
    dataset: str
    policy: Policy
    arguments: Arguments
    seal: str

    def request(self) -> Request:
        return Request(self.scope, self.role, self.dataset, self.policy, self.arguments)

    def document(self) -> dict[str, object]:
        return {
            "id": self.id,
            "tenant": self.scope.tenant,
            "product": self.scope.product,
            "procedure": self.procedure,
            "revision": self.revision,
            "digest": self.digest,
            "role": self.role,
            "dataset": self.dataset,
            "policy": str(self.policy),
            "arguments": [list(pair) for pair in self.arguments],
            "seal": self.seal,
        }


def order_seal(order: PlannedOrder) -> str:
    """SHA-256 of the order document without its seal."""
    body = order.document()
    body.pop("seal")
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def same_request(left: Request, right: Request) -> bool:
    """Exact equality: types, enum members and argument order, not just ``==``."""
    return type(left) is Request and type(right) is Request and repr(left) == repr(right)


def _text(name: str, value: object) -> str:
    if type(value) is not str:
        raise ValueError(f"{name} must be text")
    if not value or value != value.strip():
        raise ValueError(f"{name} must be nonblank and unpadded")
    if len(value) > MAX_LENGTH or not value.isprintable():
        raise ValueError(f"{name} must be printable and at most {MAX_LENGTH} characters")
    return value


def _current_pins(plan: Plan, slot: Slot, knowledge: Knowledge) -> None:
    for pinned in plan.constraints:
        if pinned.subject == slot.field and constraint(knowledge, pinned.subject) != pinned:
            raise ValueError(f"{slot.name}: the pinned decision is no longer current")


def _arguments(plan: Plan, overrides: object, knowledge: Knowledge) -> Arguments:
    if not isinstance(overrides, tuple):
        raise ValueError("arguments must be a tuple of (slot, value) pairs")
    slots = {slot.name: slot for slot in plan.slots}
    seen: dict[str, str] = {}
    for pair in overrides:
        if not isinstance(pair, tuple) or len(pair) != 2:
            raise ValueError("each argument must be a (slot, value) pair")
        name, value = pair
        if type(name) is not str or name not in slots:
            raise ValueError("argument names an unknown input")
        if name in seen:
            raise ValueError(f"duplicate argument {name}")
        slot = slots[name]
        value = _text(f"argument {name}", value)
        if slot.kind is SlotKind.NUMBER:
            _current_pins(plan, slot, knowledge)
            if not value.isascii() or not value.isdigit() or (len(value) > 1 and value[0] == "0"):
                raise ValueError(f"argument {name} must be a plain decimal number")
            for pinned in plan.constraints:
                if pinned.subject == slot.field and not pinned.allows(int(value)):
                    raise ValueError(f"argument {name} violates the approved {pinned.bound}")
        seen[name] = value
    return tuple(sorted(seen.items()))


def bind_order(
    plan: Plan, request: Request, *, knowledge: Knowledge, order_id: str
) -> PlannedOrder:
    """Check one typed baseline request against the plan and seal it as an order."""
    if type(plan) is not Plan or type(request) is not Request:
        raise ValueError("an order needs a #111 Plan and Request")
    procedure = plan.procedure
    if request.scope != procedure.scope or request.scope != knowledge.scope:
        raise ValueError("request scope differs from the procedure or knowledge scope")
    if request.role != plan.role:
        raise ValueError("request role is not the demonstrated role")
    _text("dataset", request.dataset)
    if not isinstance(request.policy, Policy):
        raise ValueError("policy must be a Policy")
    arguments = _arguments(plan, request.overrides, knowledge)
    order = PlannedOrder(
        order_id, request.scope, procedure.key, procedure.revision, plan.digest,
        request.role, request.dataset, request.policy, arguments, "",
    )  # fmt: skip
    return replace(order, seal=order_seal(order))


def check_plan(order: PlannedOrder, plan: Plan) -> None:
    procedure = plan.procedure
    if (procedure.scope, procedure.key, procedure.revision, plan.digest, plan.role) != (
        order.scope,
        order.procedure,
        order.revision,
        order.digest,
        order.role,
    ):
        raise ValueError("plan differs from the order's procedure revision or role")


def validate_planned_edit(
    edit: Edit,
    order: PlannedOrder,
    plan: Plan,
    *,
    operators: Operators,
    knowledge: Knowledge,
    edit_id: str,
) -> Validated:
    """Replace one number or text slot of the planned baseline, keeping the rest.

    Raises ``ValueError`` naming the first failed rule, never a value.
    """
    if type(edit) is not Edit:
        raise ValueError("edit must be an Edit")
    if not isinstance(edit.kind, EditKind) or edit.kind is not EditKind.REPLACE_INPUT:
        raise ValueError("edit kind must be EditKind.REPLACE_INPUT")
    actor = canonical_operator(edit.actor)
    check_plan(order, plan)
    if edit.scope != order.scope:
        raise ValueError("edit scope differs from the order scope")
    if edit.procedure != order.procedure:
        raise ValueError("edit names another procedure")
    if edit.digest != order.digest:
        raise ValueError("edit names another procedure revision (stale plan)")
    if edit.role != order.role:
        raise ValueError("edit role differs from the order role")
    if edit.dataset != order.dataset:
        raise ValueError("edit names another order dataset")
    grant = operators.current(edit.scope, edit.procedure, edit.role, actor)
    if grant is None or not grant.active:
        raise ValueError("actor holds no active operator grant for this scope, procedure and role")
    if type(edit.step) is not int or not 0 <= edit.step < len(plan.procedure.steps):
        raise ValueError("edit step does not exist")
    slots = {slot.name: slot for slot in plan.slots}
    if type(edit.slot) is not str or edit.slot not in slots:
        raise ValueError("edit names an unknown input")
    slot = slots[edit.slot]
    if slot.step != edit.step:
        raise ValueError("edit input belongs to another step")
    if slot.kind in (SlotKind.ROW, SlotKind.CHOICE):
        raise ValueError(f"{slot.kind} input is planned or page-bound and cannot be edited")
    try:
        _current_pins(plan, slot, knowledge)
    except ValueError as error:
        raise ValueError(f"unresolved dependency: {error}") from error
    baseline = order.request()
    planned = dict(order.arguments)
    prior = planned.get(slot.name) or current_value(plan, slot, baseline)
    if type(edit.expected) is not str or edit.expected != prior:
        raise ValueError("stale edit: expected value differs from the planned value")
    value = _permitted(plan, slot, prior, edit.replacement)
    record = EditRecord(
        id=edit_id,
        scope=order.scope,
        procedure=order.procedure,
        revision=order.revision,
        digest=order.digest,
        role=order.role,
        dataset=order.dataset,
        step=edit.step,
        slot=slot.name,
        kind=edit.kind,
        actor=actor,
        grant_revision=grant.revision,
        before=commitment(edit_id, slot.name, prior),
        after=commitment(edit_id, slot.name, value),
        assertions=assertions_digest(plan),
    )
    edited = replace(baseline, overrides=tuple(sorted({**planned, slot.name: value}.items())))
    return Validated(edited, record, slot.name.split(".", 1)[1], value)
