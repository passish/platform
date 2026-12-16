"""Offline contract for governed procedure repair and promotion.

A failing step may only be repaired by replacing its locator. Repairs bump the
revision by exactly one and are promoted only against the exact current
procedure, after human review and fresh, fully passing replay evidence.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from experiments.p04_learning.claims import Scope

__all__ = ["Failure", "Procedure", "Repair", "Step", "promote", "propose"]

MIN_REPLAYS = 2


def _text(name: str, value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a nonblank string")
    return value


def _integer(name: str, value: object) -> int:
    if type(value) is not int:
        raise ValueError(f"{name} must be an integer, not {type(value).__name__}")
    return value


@dataclass(frozen=True, slots=True)
class Step:
    action: str
    locator: str
    assertion: str

    def __post_init__(self) -> None:
        _text("action", self.action)
        _text("locator", self.locator)
        _text("assertion", self.assertion)


@dataclass(frozen=True, slots=True)
class Procedure:
    scope: Scope
    key: str
    revision: int
    steps: tuple[Step, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.scope, Scope):
            raise ValueError("scope must be a Scope")
        _text("key", self.key)
        if _integer("revision", self.revision) < 1:
            raise ValueError("revision must be positive")
        if not isinstance(self.steps, tuple):
            raise ValueError("steps must be a tuple")
        for step in self.steps:
            if not isinstance(step, Step):
                raise ValueError("steps must contain only Step values")


@dataclass(frozen=True, slots=True)
class Failure:
    procedure: Procedure
    index: int
    reason: str

    def __post_init__(self) -> None:
        if not isinstance(self.procedure, Procedure):
            raise ValueError("procedure must be a Procedure")
        index = _integer("index", self.index)
        if not 0 <= index < len(self.procedure.steps):
            raise ValueError("index is out of range for the procedure steps")
        _text("reason", self.reason)


def _check_repair(failure: object, candidate: object) -> None:
    if not isinstance(failure, Failure):
        raise ValueError("failure must be a Failure")
    if not isinstance(candidate, Procedure):
        raise ValueError("candidate must be a Procedure")
    original = failure.procedure
    if candidate.scope != original.scope:
        raise ValueError("repair must not change scope")
    if candidate.key != original.key:
        raise ValueError("repair must not change key")
    if candidate.revision != original.revision + 1:
        raise ValueError("repair must increment revision by exactly one")
    if len(candidate.steps) != len(original.steps):
        raise ValueError("repair must not change the step count")
    for position, (before, after) in enumerate(zip(original.steps, candidate.steps, strict=True)):
        if after.action != before.action:
            raise ValueError("repair must not change actions")
        if after.assertion != before.assertion:
            raise ValueError("repair must not change assertions")
        if position == failure.index:
            if after.locator == before.locator:
                raise ValueError("repair must change the failing locator")
        elif after.locator != before.locator:
            raise ValueError("repair must only change the failing locator")


@dataclass(frozen=True, slots=True)
class Repair:
    failure: Failure
    candidate: Procedure

    def __post_init__(self) -> None:
        _check_repair(self.failure, self.candidate)


def propose(failure: Failure, locator: str) -> Repair:
    """Replace only the failing step's locator and bump the revision once."""
    if not isinstance(failure, Failure):
        raise ValueError("failure must be a Failure")
    _text("locator", locator)
    original = failure.procedure
    steps = tuple(
        replace(step, locator=locator) if position == failure.index else step
        for position, step in enumerate(original.steps)
    )
    candidate = replace(original, revision=original.revision + 1, steps=steps)
    return Repair(failure=failure, candidate=candidate)


def promote(
    repair: Repair,
    *,
    current: Procedure,
    replays: tuple[str, ...],
    outcomes: tuple[bool, ...],
    reviewed: bool,
) -> Procedure:
    """Return the reviewed candidate when replay evidence fully passes."""
    if not isinstance(repair, Repair):
        raise ValueError("repair must be a Repair")
    _check_repair(repair.failure, repair.candidate)
    if not isinstance(current, Procedure):
        raise ValueError("current must be a Procedure")
    if current != repair.failure.procedure:
        raise ValueError("repair is stale: current procedure differs from the original")
    if reviewed is not True:
        raise ValueError("repair must be reviewed before promotion")
    if not isinstance(replays, tuple):
        raise ValueError("replays must be a tuple")
    for dataset in replays:
        _text("replay dataset", dataset)
    if len(replays) < MIN_REPLAYS:
        raise ValueError(f"at least {MIN_REPLAYS} replay datasets are required")
    if len({dataset.strip() for dataset in replays}) != len(replays):
        raise ValueError("replay datasets must be distinct")
    if not isinstance(outcomes, tuple):
        raise ValueError("outcomes must be a tuple")
    if len(outcomes) != len(replays):
        raise ValueError("exactly one outcome is required per replay dataset")
    if any(outcome is not True for outcome in outcomes):
        raise ValueError("every replay outcome must be literally True")
    return repair.candidate
