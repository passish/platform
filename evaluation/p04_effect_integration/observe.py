"""Evaluator-owned witness of what the target itself reported on every call (#136).

``Witness`` wraps the target port, inside the #119 ``Observer`` and the #111
``Recorder`` that ``Pipeline.execute`` adds. It keeps one ``Response`` per reset and
per action: the delivered locator and inputs, and the target-reported route, role,
release and visible alerts. The replayer receives the outer wrappers and cannot read
what the witness keeps. This module imports no learner, replayer, plan or target.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

from experiments.p04_discovery.port import (
    Application,
    Control,
    Locator,
    LocatorError,
    Observation,
    Profile,
)

__all__ = ["Response", "Stage", "Witness", "response"]


class Stage(StrEnum):
    RESET = "reset"
    ACT = "act"


@dataclass(frozen=True, slots=True)
class Response:
    """One port call and the target's visible answer. Empty fields when the call raised."""

    stage: Stage
    dataset: str
    requested_role: str
    locator: str
    inputs: tuple[tuple[str, str], ...]
    raised: str
    route: str
    role: str
    release: str
    alerts: tuple[str, ...]


def response(
    stage: Stage,
    dataset: str,
    requested_role: str,
    locator: str,
    inputs: Mapping[str, str],
    observation: Observation,
) -> Response:
    """Map one visible observation to a ``Response``, field by field."""
    return Response(
        stage=stage,
        dataset=dataset,
        requested_role=requested_role,
        locator=locator,
        inputs=tuple(sorted(inputs.items())),
        raised="",
        route=observation.route,
        role=observation.role,
        release=observation.release,
        alerts=tuple(e.label for e in observation.elements if e.control is Control.ALERT),
    )


class Witness:
    """An ``Application`` wrapper that keeps every target answer for the evaluator."""

    def __init__(self, app: Application) -> None:
        self._app = app
        self._dataset = ""
        self._role = ""
        self.responses: list[Response] = []

    def profile(self) -> Profile:
        return self._app.profile()

    def reset(self, *, dataset: str, role: str) -> Observation:
        observation = self._app.reset(dataset=dataset, role=role)
        self._dataset, self._role = dataset, role
        self.responses.append(response(Stage.RESET, dataset, role, "", {}, observation))
        return observation

    def act(self, locator: Locator, inputs: Mapping[str, str]) -> Observation:
        try:
            observation = self._app.act(locator, inputs)
        except LocatorError as error:
            self.responses.append(
                Response(
                    Stage.ACT,
                    self._dataset,
                    self._role,
                    str(locator),
                    tuple(sorted(inputs.items())),
                    str(error) or type(error).__name__,
                    "",
                    "",
                    "",
                    (),
                )
            )
            raise
        self.responses.append(
            response(Stage.ACT, self._dataset, self._role, str(locator), inputs, observation)
        )
        return observation

    def of(self, dataset: str) -> tuple[Response, ...]:
        """Every response for one dataset, in call order."""
        return tuple(r for r in self.responses if r.dataset == dataset)
