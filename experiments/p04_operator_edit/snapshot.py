"""Strict typed snapshots of a whole replay plan and of a request (#127, version 3).

The #111 procedure digest covers scope, key, revision and the steps' action, locator
and assertion. It does not cover the plan's slots, defaults, ordinals, constraints,
pins, release or demonstration dataset. Version 2 checked an order against that
digest only. A review found that a plan rebuilt after binding, with only a number
slot's demonstrated value changed, still matched the order. The replayer then
dispatched the new default with no edit record, and the attempt was autonomous.

``plan_snapshot`` maps every typed field of a plan to canonical JSON. Before mapping,
it checks each field's exact type, so ``True`` and ``1.0`` never stand in for ``1``,
and a plain string never stands in for an enum member. Two snapshots are equal only
when every field has the same type and value. ``same_typed_request`` compares requests
field by field with the same strictness, without ``repr`` and without ``==`` on
mixed types. This module has no target vocabulary.
"""

from __future__ import annotations

import hashlib
import json
from enum import StrEnum

from experiments.p04_discovery.knowledge import Bound
from experiments.p04_learning.claims import Scope
from experiments.p04_learning.procedures import Procedure, Step
from experiments.p04_replay.plan import Constraint, Plan, Slot, SlotKind
from experiments.p04_replay.replay import Policy, Request

__all__ = [
    "plan_snapshot",
    "same_typed_request",
    "snapshot_differences",
    "snapshot_digest",
]


def _text(name: str, value: object) -> str:
    if type(value) is not str:
        raise ValueError(f"plan snapshot: {name} must be exactly text")
    return value


def _integer(name: str, value: object) -> int:
    if type(value) is not int:
        raise ValueError(f"plan snapshot: {name} must be exactly an int")
    return value


def _optional_integer(name: str, value: object) -> int | None:
    return None if value is None else _integer(name, value)


def _member[E: StrEnum](name: str, value: object, kind: type[E]) -> str:
    if type(value) is not kind:
        raise ValueError(f"plan snapshot: {name} must be a {kind.__name__} member")
    return value.value


def _tuple(name: str, value: object) -> tuple[object, ...]:
    if type(value) is not tuple:
        raise ValueError(f"plan snapshot: {name} must be a tuple")
    return value


def _scope(name: str, value: object) -> list[str]:
    if type(value) is not Scope:
        raise ValueError(f"plan snapshot: {name} must be a Scope")
    return [_text(f"{name}.tenant", value.tenant), _text(f"{name}.product", value.product)]


def _procedure(value: object) -> dict[str, object]:
    if type(value) is not Procedure:
        raise ValueError("plan snapshot: procedure must be a Procedure")
    steps = []
    for index, step in enumerate(_tuple("procedure.steps", value.steps)):
        if type(step) is not Step:
            raise ValueError(f"plan snapshot: step {index} must be a Step")
        steps.append(
            [
                _text(f"step {index} action", step.action),
                _text(f"step {index} locator", step.locator),
                _text(f"step {index} assertion", step.assertion),
            ]
        )
    return {
        "scope": _scope("procedure.scope", value.scope),
        "key": _text("procedure.key", value.key),
        "revision": _integer("procedure.revision", value.revision),
        "steps": steps,
    }


def _slot(index: int, slot: object) -> list[object]:
    if type(slot) is not Slot:
        raise ValueError(f"plan snapshot: slot {index} must be a Slot")
    return [
        _text(f"slot {index} name", slot.name),
        _integer(f"slot {index} step", slot.step),
        _member(f"slot {index} kind", slot.kind, SlotKind),
        _text(f"slot {index} field", slot.field),
        _text(f"slot {index} demonstrated", slot.demonstrated),
        _optional_integer(f"slot {index} ordinal", slot.ordinal),
    ]


def _constraint(index: int, value: object) -> list[object]:
    if type(value) is not Constraint:
        raise ValueError(f"plan snapshot: constraint {index} must be a Constraint")
    bound = (
        None if value.bound is None else _member(f"constraint {index} bound", value.bound, Bound)
    )
    return [
        _text(f"constraint {index} subject", value.subject),
        _integer(f"constraint {index} revision", value.revision),
        bound,
        _optional_integer(f"constraint {index} value", value.value),
    ]


def plan_snapshot(plan: object) -> str:
    """Canonical JSON of every typed plan field; raises ``ValueError`` on lookalikes."""
    if type(plan) is not Plan:
        raise ValueError("plan snapshot: plan must be a #111 Plan")
    document = {
        "procedure": _procedure(plan.procedure),
        "role": _text("role", plan.role),
        "release": _text("release", plan.release),
        "demonstration_dataset": _text("demonstration_dataset", plan.demonstration_dataset),
        "slots": [_slot(i, s) for i, s in enumerate(_tuple("slots", plan.slots))],
        "constraints": [
            _constraint(i, c) for i, c in enumerate(_tuple("constraints", plan.constraints))
        ],
    }
    return json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def snapshot_digest(snapshot: str) -> str:
    return hashlib.sha256(snapshot.encode()).hexdigest()


def snapshot_differences(bound: str, current: str) -> list[str]:
    """Names of the top-level plan fields that differ, never their values."""
    left, right = json.loads(bound), json.loads(current)
    return sorted(k for k in left.keys() | right.keys() if left.get(k) != right.get(k))


def same_typed_request(left: object, right: object) -> bool:
    """Field-by-field equality with exact types; no ``repr`` and no mixed-type ``==``."""
    if type(left) is not Request or type(right) is not Request:
        return False
    a_scope, b_scope = left.scope, right.scope
    if type(a_scope) is not Scope or type(b_scope) is not Scope:
        return False
    for part in ("tenant", "product"):
        x, y = getattr(a_scope, part), getattr(b_scope, part)
        if type(x) is not str or type(y) is not str or x != y:
            return False
    for name in ("role", "dataset"):
        a, b = getattr(left, name), getattr(right, name)
        if type(a) is not str or type(b) is not str or a != b:
            return False
    policy: object = left.policy
    if type(policy) is not Policy or policy is not right.policy:
        return False
    a, b = _pairs(left.overrides), _pairs(right.overrides)
    return a is not None and b is not None and a == b


def _pairs(value: object) -> list[tuple[str, str]] | None:
    """Overrides as exact (text, text) pairs in order, or None when any type differs."""
    if type(value) is not tuple:
        return None
    pairs: list[tuple[str, str]] = []
    for pair in value:
        if type(pair) is not tuple or len(pair) != 2:
            return None
        name, text = pair
        if type(name) is not str or type(text) is not str:
            return None
        pairs.append((name, text))
    return pairs
