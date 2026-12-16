"""Starting-record preconditions checked before any dispatch (#121).

A procedure may need records to exist before it can run, for example an open item to
close. The replayer cannot see target records, so an evaluator-owned ``Inspector``
reads the starting records of the requested dataset and the core only checks typed
requirements against them. The inspector is consulted only for datasets the #111
admission would treat as fresh, so discovery data is still refused as not fresh and
never becomes a precondition source. This module has no target vocabulary.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

__all__ = ["Inspector", "Records", "Requirement", "unmet"]

Records = Mapping[str, Sequence[Mapping[str, object]]]


@dataclass(frozen=True, slots=True)
class Requirement:
    """At least ``minimum`` records of ``collection`` whose fields equal ``where``."""

    collection: str
    minimum: int
    where: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.collection, str) or not self.collection.strip():
            raise ValueError("a requirement names a collection")
        if type(self.minimum) is not int or self.minimum < 1:
            raise ValueError("minimum must be a positive integer")
        for pair in self.where:
            if len(pair) != 2 or not all(isinstance(part, str) and part for part in pair):
                raise ValueError("where holds (field, value) string pairs")

    def describe(self) -> str:
        condition = ", ".join(f"{name}={value}" for name, value in self.where)
        return f"{self.minimum} {self.collection}" + (f" with {condition}" if condition else "")

    def count(self, records: Records) -> int:
        return sum(
            all(str(item.get(name)) == value for name, value in self.where)
            for item in records.get(self.collection, ())
        )


class Inspector(Protocol):
    """Evaluator-owned read of a dataset's starting records; never shown to the replayer."""

    def inspect(self, dataset: str, role: str) -> Records: ...


def unmet(requirements: Sequence[Requirement], records: Records) -> tuple[str, ...]:
    """Descriptions of every requirement the starting records do not satisfy."""
    return tuple(
        f"needs {r.describe()}, found {found}"
        for r in requirements
        if (found := r.count(records)) < r.minimum
    )
