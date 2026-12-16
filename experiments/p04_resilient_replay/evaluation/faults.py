"""Interruption fault double for #121 negative controls (generic, evaluator-owned).

``Interrupting`` loses the connection on the first interaction with one control label.
With ``delivered=False`` the interaction never reaches the wrapped port. With
``delivered=True`` the wrapped port applies it and the response is lost. Either way the
caller sees the same ``ConnectionError``, so only the evaluator can tell them apart.
"""

from __future__ import annotations

from collections.abc import Mapping

from experiments.p04_discovery.port import Application, Locator, Observation, Profile

__all__ = ["Interrupting"]


class Interrupting:
    def __init__(self, app: Application, label: str, *, delivered: bool) -> None:
        self._app = app
        self._label = label
        self._delivered = delivered
        self.fired = False

    def profile(self) -> Profile:
        return self._app.profile()

    def reset(self, *, dataset: str, role: str) -> Observation:
        return self._app.reset(dataset=dataset, role=role)

    def act(self, locator: Locator, inputs: Mapping[str, str]) -> Observation:
        if self.fired or locator.label != self._label:
            return self._app.act(locator, inputs)
        self.fired = True
        if self._delivered:
            self._app.act(locator, inputs)
            raise ConnectionError("connection lost after the request was sent")
        raise ConnectionError("connection lost before the request was sent")
