"""Independently provisioned fresh fixtures and the record inspector (#121).

``Provisioned`` wraps a synthetic target. After a reset to an unlisted (fresh) dataset
it adds the starting records a procedure needs, built only from that fresh dataset's
own generated records. Listed discovery datasets pass through unchanged, so they keep
their discovery content and the #111 admission still refuses them as not fresh. The
adapter is white-box, like the #111 recorder: it writes the target's private state and
re-renders the page. A real system would need a fixture API owned by the evaluator.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping

from experiments.p04_discovery.port import Application, Locator, Observation, Profile
from experiments.p04_replay.evaluation.recorder import Snapshot, records

__all__ = ["Provisioned", "RecordInspector", "reader"]

Provision = Callable[[Application], None]


class Provisioned:
    """An ``Application`` that seeds fresh datasets; ``provisioned`` lists what it seeded."""

    def __init__(self, target: Application, provision: Provision) -> None:
        self._target = target
        self._provision = provision
        self.provisioned: list[str] = []

    def profile(self) -> Profile:
        return self._target.profile()

    def reset(self, *, dataset: str, role: str) -> Observation:
        observation = self._target.reset(dataset=dataset, role=role)
        if dataset in self._target.profile().datasets:
            return observation
        self._provision(self._target)
        self.provisioned.append(dataset)
        render = vars(type(self._target))["_render"]
        return render(self._target)

    def act(self, locator: Locator, inputs: Mapping[str, str]) -> Observation:
        return self._target.act(locator, inputs)


class RecordInspector:
    """Reads a dataset's starting records through the evaluator's white-box access."""

    def __init__(self, app: Application, read: Callable[[], Snapshot]) -> None:
        self._app = app
        self._read = read
        self.inspected: list[str] = []

    def inspect(self, dataset: str, role: str) -> Snapshot:
        self._app.reset(dataset=dataset, role=role)
        self.inspected.append(dataset)
        return self._read()


def reader(target: object) -> Callable[[], Snapshot]:
    return lambda: records(target)
