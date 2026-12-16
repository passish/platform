"""Pre-dispatch journal and the journaling port given to the #111 replayer (#121).

``Dispatcher`` implements the visible ``Application`` port around the caller's port.
Before every interaction it consults the hook, then appends an ``intent`` entry, and
only then calls the port. A returned observation or a locator error settles the
intent. Any other exception leaves it ``lost``: the replayer cannot know whether the
target applied it. The journal is append-only. This module has no target vocabulary.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from experiments.p04_discovery.port import Application, Locator, LocatorError, Observation, Profile
from experiments.p04_replay.plan import Plan
from experiments.p04_replay.replay import Request
from experiments.p04_resilient_replay.attempt import (
    AUTOMATION,
    Delivery,
    Dispatch,
    Intervention,
    Phase,
)
from experiments.p04_resilient_replay.hook import Hook, Pending, Verdict

__all__ = ["Dispatcher", "Journal", "Paused"]


class Paused(Exception):  # noqa: N818 - a control-flow signal, not an error
    """Raised by the dispatcher before a step the hook paused."""

    def __init__(self, step: int, actor: str, reason: str) -> None:
        super().__init__(f"paused before step {step} by {actor}: {reason}")
        self.step = step
        self.actor = actor
        self.reason = reason


@dataclass(slots=True)
class Journal:
    entries: list[Dispatch] = field(default_factory=list)

    def append(self, entry: Dispatch) -> None:
        self.entries.append(entry)

    def of(self, attempt: str) -> tuple[Dispatch, ...]:
        return tuple(e for e in self.entries if e.attempt == attempt)


def delivery(entries: tuple[Dispatch, ...]) -> Delivery:
    """Confirmed when every intent was settled by a response from the port."""
    intents = {e.sequence for e in entries if e.phase is Phase.INTENT}
    if not intents:
        return Delivery.NONE
    settled = {e.sequence for e in entries if e.phase in (Phase.RETURNED, Phase.REJECTED)}
    return Delivery.CONFIRMED if intents <= settled else Delivery.UNCONFIRMED


class Dispatcher:
    """Journaling ``Application`` for one attempt. Steps count acts since the last reset."""

    def __init__(
        self,
        app: Application,
        journal: Journal,
        attempt: str,
        plan: Plan,
        request: Request,
        hook: Hook | None,
    ) -> None:
        self._app = app
        self._journal = journal
        self._attempt = attempt
        self._plan = plan
        self._request = request
        self._hook = hook
        self._step = 0
        self._sequence = 0
        self.release = ""
        self.start: Observation | None = None
        self.observations: list[Observation] = []
        self.interventions: list[Intervention] = []

    def profile(self) -> Profile:
        return self._app.profile()

    def reset(self, *, dataset: str, role: str) -> Observation:
        observation = self._app.reset(dataset=dataset, role=role)
        self._step = 0
        self.release = observation.release
        self.start = observation
        self.observations = []
        return observation

    @property
    def step(self) -> int:
        return self._step

    def act(self, locator: Locator, inputs: Mapping[str, str]) -> Observation:
        step = self._step
        steps = self._plan.procedure.steps
        action = steps[step].action if step < len(steps) else ""
        sent = tuple(sorted(inputs.items()))
        actor = AUTOMATION
        if self._hook is not None:
            decision = self._hook.consult(
                Pending(
                    self._request.scope,
                    self._plan.procedure.key,
                    self._plan.digest,
                    step,
                    action,
                    str(locator),
                    sent,
                    self._request.role,
                    self._request.dataset,
                )
            )
            if decision.verdict is Verdict.PAUSE:
                raise Paused(step, decision.actor.strip(), decision.reason)
            actor = decision.actor.strip()
            intervention = decision.intervention(step)
            if intervention is not None:
                self.interventions.append(intervention)
        self._sequence += 1
        entry = Dispatch(
            self._attempt, self._sequence, Phase.INTENT, step, action, str(locator), sent, actor
        )
        self._journal.append(entry)
        try:
            observation = self._app.act(locator, inputs)
        except LocatorError as error:
            self._settle(entry, Phase.REJECTED, str(error))
            raise
        except BaseException as error:
            self._settle(entry, Phase.LOST, f"{type(error).__name__}: {error}")
            raise
        self._settle(entry, Phase.RETURNED, "")
        self.observations.append(observation)
        self._step += 1
        return observation

    def _settle(self, intent: Dispatch, phase: Phase, detail: str) -> None:
        self._journal.append(
            Dispatch(
                intent.attempt,
                intent.sequence,
                phase,
                intent.step,
                intent.action,
                intent.locator,
                intent.inputs,
                intent.actor,
                detail,
            )
        )
