"""Replay target adapter: returns recorded synthetic observations by step. No side effects."""

from collections.abc import Mapping

from .domain import Observation, Proposal


class ReplayTarget:
    def __init__(self, observations: Mapping[int, Observation]) -> None:
        self._observations = dict(observations)
        self._used: set[int] = set()

    def execute(self, step: int, proposal: Proposal, operation_id: str) -> Observation | None:
        observation = self._observations.get(step)
        if observation is not None:
            self._used.add(step)
        return observation

    def unused(self) -> int:
        return len(self._observations) - len(self._used)
