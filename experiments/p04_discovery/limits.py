"""Exploration limits and the action budget (frozen learner contract)."""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["Budget", "BudgetExhausted", "Limits"]


@dataclass(frozen=True, slots=True)
class Limits:
    """Upper bounds for one exploration pass.

    `max_actions` counts every interaction sent through the port, including the
    replayed prefix of each path. Resets are not counted: they are free in a
    resettable synthetic target but still recorded as evidence.
    """

    max_actions: int = 2000
    max_depth: int = 6
    rows_per_list: int = 2
    max_probes: int = 6

    def __post_init__(self) -> None:
        for name in ("max_actions", "max_depth", "rows_per_list", "max_probes"):
            value = getattr(self, name)
            if type(value) is not int or value < 1:
                raise ValueError(f"{name} must be a positive integer")


class BudgetExhausted(RuntimeError):
    """Raised before an interaction that would exceed the action budget."""


class Budget:
    __slots__ = ("_limit", "_used")

    def __init__(self, limit: int) -> None:
        if type(limit) is not int or limit < 1:
            raise ValueError("limit must be a positive integer")
        self._limit = limit
        self._used = 0

    @property
    def used(self) -> int:
        return self._used

    @property
    def limit(self) -> int:
        return self._limit

    def spend(self) -> None:
        if self._used >= self._limit:
            raise BudgetExhausted(f"action budget of {self._limit} exhausted")
        self._used += 1
