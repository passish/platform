"""Deterministic in-process workflow engine for the BC12 runtime port (#45).

It runs the same ``attempt_workflow`` code as the Dapr adapter, replaying recorded
activity results from a journal instead of executing them again, as a durable engine
does after a restart. The journal outlives engine and worker objects, so tests can
discard a worker mid-attempt and resume with a new one. Like upstream, a terminal
instance ID may be started again (``reuse_terminal_ids``); the delivery port must
prevent that. Fault hooks lose a start acknowledgement, crash a worker after the
activity's effect or before completion, make the engine unavailable or terminate an
instance. Nothing here is durable across processes: it is a test and development
engine, not a production fallback.
"""

from collections.abc import Callable
from dataclasses import dataclass, field

from passish_api.adapters.dapr_workflow import ACTIVITY_NAME, attempt_workflow
from passish_api.application.mission_contract import Json
from passish_api.application.runtime import (
    TERMINAL,
    EngineState,
    EngineStatus,
    EngineUnavailable,
    Submission,
)


class WorkerCrash(Exception):
    """Injected process death: nothing after the crash point is recorded."""


class NonDeterministic(Exception):
    """Replayed workflow code asked for a different step than its history."""


@dataclass
class Instance:
    attempt: Json
    status: EngineStatus = EngineStatus.PENDING
    history: list[Json] = field(default_factory=list)
    output: Json | None = None
    stops: int = 0


@dataclass
class Journal:
    """Engine history shared by engine and worker objects; survives their restart."""

    instances: dict[str, Instance] = field(default_factory=dict)
    starts: dict[str, int] = field(default_factory=dict)
    activity_runs: dict[str, int] = field(default_factory=dict)


class InProcessEngine:
    def __init__(
        self,
        journal: Journal,
        name: str = "in-process",
        reuse_terminal_ids: bool = True,
        lose_start_ack: Callable[[str], bool] | None = None,
    ) -> None:
        self.journal = journal
        self._name = name
        self.reuse_terminal_ids = reuse_terminal_ids
        self.lose_start_ack = lose_start_ack
        self.available = True

    @property
    def name(self) -> str:
        return self._name

    @property
    def submission(self) -> Submission:
        """Runs ``attempt_workflow``; the composition supplies ``AttemptExecutor.execute``."""

        return Submission.GUARDED

    def _check(self) -> None:
        if not self.available:
            raise EngineUnavailable("engine unavailable")

    def start(self, instance_id: str, attempt: Json) -> None:
        self._check()
        current = self.journal.instances.get(instance_id)
        if current is not None and (current.status not in TERMINAL or not self.reuse_terminal_ids):
            raise EngineUnavailable("instance exists")
        self.journal.instances[instance_id] = Instance(attempt)
        self.journal.starts[instance_id] = self.journal.starts.get(instance_id, 0) + 1
        if self.lose_start_ack is not None and self.lose_start_ack(instance_id):
            raise EngineUnavailable("acknowledgement lost")

    def state(self, instance_id: str) -> EngineState | None:
        self._check()
        current = self.journal.instances.get(instance_id)
        return None if current is None else EngineState(current.status, current.output)

    def request_stop(self, instance_id: str) -> None:
        self._check()
        self.journal.instances[instance_id].stops += 1

    def terminate(self, instance_id: str) -> None:
        """Engine termination, as an operator could issue; not a cancellation."""

        self.journal.instances[instance_id].status = EngineStatus.TERMINATED


class _Context:
    def call_activity(self, activity: str, *, input: Json) -> Json:
        return activity, input


class InProcessWorker:
    """Executes pending instances in ID order by replaying ``attempt_workflow``."""

    def __init__(
        self,
        journal: Journal,
        activity: Callable[[Json], Json],
        crash: Callable[[str, str], bool] | None = None,
    ) -> None:
        self.journal = journal
        self.activity = activity
        self.crash = crash or (lambda _point, _instance: False)

    def run(self) -> int:
        """Advance every unfinished instance; return how many completed."""

        completed = 0
        for instance_id in sorted(self.journal.instances):
            current = self.journal.instances[instance_id]
            if current.status in (EngineStatus.PENDING, EngineStatus.RUNNING):
                self._replay(instance_id, current)
                completed += current.status is EngineStatus.COMPLETED
        return completed

    def _replay(self, instance_id: str, current: Instance) -> None:
        current.status = EngineStatus.RUNNING
        workflow = attempt_workflow(_Context(), current.attempt)
        step = next(workflow)
        position = 0
        while True:
            assert isinstance(step, tuple)
            name, payload = step
            if name != ACTIVITY_NAME:
                raise NonDeterministic(name)
            if position < len(current.history):
                result = current.history[position]  # Replay: never execute again.
            else:
                runs = self.journal.activity_runs
                runs[instance_id] = runs.get(instance_id, 0) + 1
                result = self.activity(payload)
                if self.crash("after_activity", instance_id):
                    raise WorkerCrash(instance_id)
                current.history.append(result)
            position += 1
            try:
                step = workflow.send(result)
            except StopIteration as done:
                if self.crash("before_completion", instance_id):
                    raise WorkerCrash(instance_id) from None
                current.output = done.value
                current.status = EngineStatus.COMPLETED
                return
