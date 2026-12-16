"""Fault doubles for negative controls. They exist only to show that checks can fail.

``DoubleDelivery`` delivers one submission to the target twice from the same page, as
an at-least-once transport retry would. It is white-box: it restores the target's
private route between deliveries. The replayer sees only the second response.
"""

from __future__ import annotations

from collections.abc import Mapping

from experiments.p04_discovery.port import Application, Locator, Observation, Profile

__all__ = ["DoubleDelivery"]


class DoubleDelivery:
    def __init__(self, app: Application, label: str) -> None:
        self._app = app
        self._label = label

    def profile(self) -> Profile:
        return self._app.profile()

    def reset(self, *, dataset: str, role: str) -> Observation:
        return self._app.reset(dataset=dataset, role=role)

    def act(self, locator: Locator, inputs: Mapping[str, str]) -> Observation:
        if locator.label != self._label:
            return self._app.act(locator, inputs)
        state = vars(self._app)
        route = state["_route"]
        self._app.act(locator, inputs)
        state["_route"] = route
        return self._app.act(locator, inputs)
