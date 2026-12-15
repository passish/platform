"""Optional official Dapr Workflow engine for the BC12 runtime port (ADR 0026, #45).

The Dapr Python SDK is not a dependency of the default build. It is imported lazily,
only when a Dapr engine or worker runtime is constructed, from an isolated environment
(see ``experiments/p02-dapr-adapter``). Default builds, ordinary tests and registration
never import it.

The workflow is deterministic: one activity, no retry policy, no clock, randomness or
I/O in workflow code. The engine replays it from history after a restart, and the
activity may run again after a worker crash; ``AttemptExecutor`` makes that safe by
looking up the stable operation key before submitting. Engine instance IDs come from
``application.runtime.instance_id`` and are never scheduled twice: upstream lets a
finished instance ID run again, so ``WorkflowDelivery`` checks state first. Engine
termination is never used for cancellation.
"""

import importlib
import json
from collections.abc import Callable, Generator
from types import ModuleType
from typing import Protocol

from passish_api.application.mission_contract import Json
from passish_api.application.runtime import (
    EngineState,
    EngineStatus,
    EngineUnavailable,
    Submission,
)

ENGINE_NAME = "dapr-workflow"
WORKFLOW_NAME = "passish_attempt_v1"
ACTIVITY_NAME = "passish_execute_v1"
STOP_EVENT = "passish_stop_v1"

# Upstream WorkflowStatus names. STALLED is not terminal: the instance waits, for
# example for a compatible worker version.
STATUSES = {
    "PENDING": EngineStatus.PENDING,
    "RUNNING": EngineStatus.RUNNING,
    "SUSPENDED": EngineStatus.SUSPENDED,
    "STALLED": EngineStatus.SUSPENDED,
    "COMPLETED": EngineStatus.COMPLETED,
    "FAILED": EngineStatus.FAILED,
    "TERMINATED": EngineStatus.TERMINATED,
}


class StatusView(Protocol):
    @property
    def name(self) -> str: ...


class StateView(Protocol):
    @property
    def runtime_status(self) -> StatusView: ...
    @property
    def serialized_output(self) -> str | None: ...


class WorkflowClient(Protocol):
    """The subset of the upstream ``DaprWorkflowClient`` the engine uses."""

    def schedule_new_workflow(self, workflow: str, *, input: Json, instance_id: str) -> str: ...
    def get_workflow_state(self, instance_id: str, *, fetch_payloads: bool) -> StateView | None: ...

    def raise_workflow_event(self, instance_id: str, event_name: str, *, data: Json) -> None: ...


class ActivityCaller(Protocol):
    def call_activity(self, activity: str, *, input: Json) -> Json: ...


class WorkerRuntime(Protocol):
    """The subset of the upstream ``WorkflowRuntime`` used to host the workflow."""

    def register_workflow(self, fn: Callable[..., object], *, name: str) -> None: ...
    def register_activity(self, fn: Callable[..., object], *, name: str) -> None: ...
    def start(self) -> None: ...
    def shutdown(self) -> None: ...


def sdk() -> ModuleType:
    """The upstream workflow extension; raises ImportError where it is not installed."""

    return importlib.import_module("dapr.ext.workflow")


def attempt_workflow(ctx: ActivityCaller, payload: Json) -> Generator[Json, Json, Json]:
    """Run the attempt activity once and return its report as the workflow output."""

    result = yield ctx.call_activity(ACTIVITY_NAME, input=payload)
    return result


def engine_state(status_name: str, serialized_output: str | None) -> EngineState:
    """Map an upstream status and output; an unrecognized status is an unknown answer."""

    status = STATUSES.get(status_name)
    if status is None:
        raise EngineUnavailable(f"unrecognized workflow status {status_name}")
    output: Json | None = None
    if serialized_output is not None and serialized_output != "":
        try:
            output = json.loads(serialized_output)
        except ValueError:
            output = None  # Reported as invalid output, hence an unknown effect.
    return EngineState(status, output)


class DaprWorkflowEngine:
    """``WorkflowEngine`` over a ``DaprWorkflowClient``.

    Every SDK error, including the client's own timeout (``DAPR_API_TIMEOUT_SECONDS``),
    becomes ``EngineUnavailable``: the relay then records an unknown outcome and checks
    the instance again before any new schedule.
    """

    name = ENGINE_NAME
    # ``register`` binds the only activity; the composition passes ``AttemptExecutor``.
    submission = Submission.GUARDED

    def __init__(self, client: WorkflowClient) -> None:
        self.client = client

    @classmethod
    def connect(cls, host: str, port: int) -> "DaprWorkflowEngine":
        return cls(sdk().DaprWorkflowClient(host=host, port=str(port)))

    def start(self, instance_id: str, attempt: Json) -> None:
        try:
            self.client.schedule_new_workflow(WORKFLOW_NAME, input=attempt, instance_id=instance_id)
        except Exception as error:  # noqa: BLE001 - outcome unknown.
            raise EngineUnavailable(type(error).__name__) from error

    def state(self, instance_id: str) -> EngineState | None:
        try:
            state = self.client.get_workflow_state(instance_id, fetch_payloads=True)
        except Exception as error:  # noqa: BLE001 - outcome unknown.
            raise EngineUnavailable(type(error).__name__) from error
        if state is None:
            return None
        return engine_state(state.runtime_status.name, state.serialized_output)

    def request_stop(self, instance_id: str) -> None:
        try:
            self.client.raise_workflow_event(instance_id, STOP_EVENT, data={})
        except Exception as error:  # noqa: BLE001 - retried by the relay.
            raise EngineUnavailable(type(error).__name__) from error


def register(runtime: WorkerRuntime, execute: Callable[[Json], Json]) -> None:
    """Register the workflow and its activity on an upstream ``WorkflowRuntime``."""

    def execute_activity(_ctx: object, payload: Json) -> Json:
        return execute(payload)

    runtime.register_workflow(attempt_workflow, name=WORKFLOW_NAME)
    runtime.register_activity(execute_activity, name=ACTIVITY_NAME)


def worker_runtime(host: str, port: int) -> WorkerRuntime:
    return sdk().WorkflowRuntime(host=host, port=str(port))
