"""Evaluator-owned fault doubles over the public synthetic targets (#136).

Each double wraps a real target through the public ``Application`` port and models one
target defect that a negative control must catch. The two record-level doubles are
white-box, like the #121 ``Provisioned`` fixture: they read or write the target's
private state. None of these classes is imported by the classifier or by the system.

- ``SwappedRoles``: broken authorization. A reset in role ``r`` signs the target in as
  ``swap[r]`` but the target still reports ``r``. A demonstration under an unauthorized
  role is therefore learnable, and plan role and observed role match.
- ``SignsInAs``: the target signs in another role than requested and reports it.
- ``ExtraWrite``: the final action also changes another record.
- ``LostWrite``: the final action renders its normal response but its write is lost.
"""

from __future__ import annotations

import copy
from collections.abc import Callable, Mapping
from dataclasses import replace

from experiments.p04_discovery.port import Application, Locator, Observation, Profile

__all__ = ["ExtraWrite", "LostWrite", "SignsInAs", "SwappedRoles"]


class SwappedRoles:
    """Reports the requested role while the target acts with the swapped one."""

    def __init__(self, app: Application, swap: Mapping[str, str]) -> None:
        self._app = app
        self._swap = dict(swap)
        self._requested = ""

    def profile(self) -> Profile:
        return self._app.profile()

    def _report(self, observation: Observation) -> Observation:
        return replace(observation, role=self._requested)

    def reset(self, *, dataset: str, role: str) -> Observation:
        self._requested = role
        acting = self._swap.get(role, role)
        return self._report(self._app.reset(dataset=dataset, role=acting))

    def act(self, locator: Locator, inputs: Mapping[str, str]) -> Observation:
        return self._report(self._app.act(locator, inputs))


class SignsInAs:
    """Signs every session in as ``role`` and reports that role truthfully."""

    def __init__(self, app: Application, role: str) -> None:
        self._app = app
        self._role = role

    def profile(self) -> Profile:
        return self._app.profile()

    def reset(self, *, dataset: str, role: str) -> Observation:
        del role
        return self._app.reset(dataset=dataset, role=self._role)

    def act(self, locator: Locator, inputs: Mapping[str, str]) -> Observation:
        return self._app.act(locator, inputs)


class ExtraWrite:
    """After the action labelled ``label`` succeeds, ``write`` changes the raw target."""

    def __init__(
        self, app: Application, raw: object, label: str, write: Callable[[object], None]
    ) -> None:
        self._app = app
        self._raw = raw
        self._label = label
        self._write = write

    def profile(self) -> Profile:
        return self._app.profile()

    def reset(self, *, dataset: str, role: str) -> Observation:
        return self._app.reset(dataset=dataset, role=role)

    def act(self, locator: Locator, inputs: Mapping[str, str]) -> Observation:
        observation = self._app.act(locator, inputs)
        if locator.label == self._label:
            self._write(self._raw)
        return observation


class LostWrite:
    """The action labelled ``label`` answers normally, then its record change is lost."""

    def __init__(self, app: Application, raw: object, label: str) -> None:
        self._app = app
        self._raw = raw
        self._label = label

    def profile(self) -> Profile:
        return self._app.profile()

    def reset(self, *, dataset: str, role: str) -> Observation:
        return self._app.reset(dataset=dataset, role=role)

    def act(self, locator: Locator, inputs: Mapping[str, str]) -> Observation:
        if locator.label != self._label:
            return self._app.act(locator, inputs)
        saved = copy.deepcopy(vars(self._raw)["_state"])
        observation = self._app.act(locator, inputs)
        vars(self._raw)["_state"] = saved
        return observation
