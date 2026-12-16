"""Deterministic, bounded numeric alternatives and their records (frozen contract).

This module decides which numeric values to try and in which order, and how to read
the visible result of one submission. It knows only the port vocabulary and has no
target vocabulary, no target constants and no access to hidden data.

Candidate values for one field, in order, capped at ``SearchLimits.max_values``:

1. ``1``, the value the frozen learner already uses without a demonstration, so a
   form that accepts it behaves exactly as before;
2. a fixed growth ladder ``2, 3, 5, 8, 13, 21, 34, 55, 89``;
3. ``0``;
4. integers shown as visible element values on the form's own screen, ascending.

Several searchable fields on one form are combined by increasing sum of candidate
positions (the diagonals of the position grid), each diagonal in lexicographic order,
capped at ``SearchLimits.max_attempts`` submissions in total.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from enum import StrEnum

from experiments.p04_discovery.port import Control, Observation

__all__ = [
    "DEFAULT",
    "LADDER",
    "Search",
    "SearchLimits",
    "SearchOutcome",
    "Trial",
    "TrialOutcome",
    "assignments",
    "candidates",
    "classify",
    "stop",
    "visible_integers",
]

DEFAULT = 1
LADDER = (2, 3, 5, 8, 13, 21, 34, 55, 89)
ZERO = 0
_INTEGER = re.compile(r"^-?[0-9]+$")

Inputs = tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class SearchLimits:
    """Upper bounds for one numeric search on one form submission.

    ``max_values`` caps the candidate values per field; ``max_attempts`` caps the
    submissions per search, including the first one with the default value. Every
    submission still spends the session's action budget, prefix included.
    """

    max_values: int = 16
    max_attempts: int = 24

    def __post_init__(self) -> None:
        for name in ("max_values", "max_attempts"):
            value = getattr(self, name)
            if type(value) is not int or value < 1:
                raise ValueError(f"{name} must be a positive integer")


class TrialOutcome(StrEnum):
    """What one submission showed."""

    REJECTED = "rejected"  # same route with an alert: nothing was written
    ACCEPTED = "accepted"  # a visible change without an alert
    AMBIGUOUS = "ambiguous"  # no visible change, or a new route with an alert
    INTERRUPTED = "interrupted"  # the port raised; the effect is unknown
    UNREACHABLE = "unreachable"  # a locator no longer matched; nothing was sent


class SearchOutcome(StrEnum):
    FOUND = "found"
    EXHAUSTED = "exhausted"
    AMBIGUOUS = "ambiguous"
    INTERRUPTED = "interrupted"
    UNREACHABLE = "unreachable"
    BUDGET = "budget"


_STOP = {
    TrialOutcome.ACCEPTED: SearchOutcome.FOUND,
    TrialOutcome.AMBIGUOUS: SearchOutcome.AMBIGUOUS,
    TrialOutcome.INTERRUPTED: SearchOutcome.INTERRUPTED,
    TrialOutcome.UNREACHABLE: SearchOutcome.UNREACHABLE,
}


def stop(outcome: TrialOutcome) -> SearchOutcome | None:
    """The search outcome a trial ends with; ``None`` only after a rejection.

    Only a visible rejection lets the search continue. After an acceptance, an
    ambiguous effect or an interruption the action may have been committed, so no
    further value is submitted for that form in that search.
    """
    return _STOP.get(outcome)


@dataclass(frozen=True, slots=True)
class Trial:
    inputs: Inputs
    outcome: TrialOutcome
    evidence: str | None
    detail: str = ""


@dataclass(frozen=True, slots=True)
class Search:
    """One bounded search for one button on one screen, role and dataset."""

    role: str
    dataset: str
    release: str
    screen: str
    locator: str
    fields: tuple[str, ...]
    values: tuple[int, ...]
    trials: tuple[Trial, ...]
    outcome: SearchOutcome

    @property
    def accepted(self) -> Trial | None:
        return next((t for t in self.trials if t.outcome is TrialOutcome.ACCEPTED), None)


def visible_integers(observation: Observation) -> tuple[int, ...]:
    """Distinct integers shown as element values on one observation, ascending."""
    found = {
        int(element.value)
        for element in observation.elements
        if element.control is not Control.FIELD and _INTEGER.match(element.value)
    }
    return tuple(sorted(found))


def candidates(visible: Iterable[int], limits: SearchLimits) -> tuple[int, ...]:
    """The ordered, distinct candidate values for one field."""
    ordered = dict.fromkeys((DEFAULT, *LADDER, ZERO, *sorted(set(visible))))
    return tuple(ordered)[: limits.max_values]


def assignments(
    fields: tuple[str, ...], values: tuple[int, ...], limits: SearchLimits
) -> Iterator[dict[str, str]]:
    """Value assignments for the searchable fields, by increasing position sum."""
    if not fields or not values:
        return
    width = len(values)
    produced = 0
    for total in range(len(fields) * (width - 1) + 1):
        for positions in _compositions(total, len(fields), width - 1):
            yield {name: str(values[p]) for name, p in zip(fields, positions, strict=True)}
            produced += 1
            if produced >= limits.max_attempts:
                return


def _compositions(total: int, parts: int, ceiling: int) -> Iterator[tuple[int, ...]]:
    """Tuples of ``parts`` positions in ``0..ceiling`` summing to ``total``, in order."""
    if parts == 1:
        if total <= ceiling:
            yield (total,)
        return
    for first in range(min(total, ceiling) + 1):
        for rest in _compositions(total - first, parts - 1, ceiling):
            yield (first, *rest)


def classify(before: Observation, after: Observation) -> TrialOutcome:
    """Read one submission's visible result.

    A rejection matches the frozen learner's ``reject`` effect: the same route with an
    alert. Any other alert, or no visible change at all, is ambiguous.
    """
    alerted = any(element.control is Control.ALERT for element in after.elements)
    if after.route == before.route:
        if alerted:
            return TrialOutcome.REJECTED
        if after.elements == before.elements:
            return TrialOutcome.AMBIGUOUS
        return TrialOutcome.ACCEPTED
    return TrialOutcome.AMBIGUOUS if alerted else TrialOutcome.ACCEPTED
