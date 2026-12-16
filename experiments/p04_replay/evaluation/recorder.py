"""Evaluator-owned recorder: passes visible observations through, logs true target records.

The replayer receives a ``Recorder`` as its port and cannot see what it records. The
recorder reads the synthetic target's in-memory records directly (white-box oracle
access through ``records``), so the evaluator can check actual effects, duplicate
writes and cleanup independently of what the replayer claims.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, fields, is_dataclass
from typing import Any

from experiments.p04_discovery.port import Application, Locator, LocatorError, Observation, Profile

__all__ = ["Event", "Recorder", "Snapshot", "fingerprint", "records"]

Snapshot = dict[str, list[dict[str, Any]]]


def records(target: object) -> Snapshot:
    """Copy every record list of a synthetic target's private state as plain data."""
    state = vars(target)["_state"]
    if not is_dataclass(state):
        raise TypeError("target state must be a dataclass of record lists")
    return {
        f.name: [
            asdict(item) if is_dataclass(item) and not isinstance(item, type) else {"value": item}
            for item in getattr(state, f.name)
        ]
        for f in fields(state)
    }


def fingerprint(snapshot: Snapshot) -> str:
    return hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()[:16]


@dataclass(frozen=True, slots=True)
class Event:
    kind: str  # "reset" or "act"
    dataset: str
    role: str
    locator: str
    inputs: tuple[tuple[str, str], ...]
    raised: str
    before: Snapshot
    after: Snapshot


class Recorder:
    """An ``Application`` wrapper. ``read`` returns the underlying target's records."""

    def __init__(self, app: Application, read: Callable[[], Snapshot]) -> None:
        self._app = app
        self._read = read
        self._dataset = ""
        self._role = ""
        self.events: list[Event] = []

    def profile(self) -> Profile:
        return self._app.profile()

    def reset(self, *, dataset: str, role: str) -> Observation:
        before = self._read()
        observation = self._app.reset(dataset=dataset, role=role)
        self._dataset, self._role = dataset, role
        self.events.append(Event("reset", dataset, role, "", (), "", before, self._read()))
        return observation

    def act(self, locator: Locator, inputs: Mapping[str, str]) -> Observation:
        before = self._read()
        try:
            observation = self._app.act(locator, inputs)
        except LocatorError as error:
            self.events.append(
                Event(
                    "act",
                    self._dataset,
                    self._role,
                    str(locator),
                    tuple(sorted(inputs.items())),
                    str(error),
                    before,
                    self._read(),
                )  # fmt: skip
            )
            raise
        self.events.append(
            Event(
                "act",
                self._dataset,
                self._role,
                str(locator),
                tuple(sorted(inputs.items())),
                "",
                before,
                self._read(),
            )  # fmt: skip
        )
        return observation

    def mark(self) -> int:
        return len(self.events)

    def since(self, mark: int) -> tuple[Event, ...]:
        return tuple(self.events[mark:])

    def references(self) -> dict[str, Snapshot]:
        """Records of every listed (non-fresh) dataset, read outside the event log."""
        profile = self._app.profile()
        found: dict[str, Snapshot] = {}
        for dataset in profile.datasets:
            self._app.reset(dataset=dataset, role=profile.roles[0])
            found[dataset] = self._read()
        return found
