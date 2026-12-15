"""BC12 runtime contracts, engine mapping and the optional Dapr adapter without Dapr (#45)."""

import importlib.util
import subprocess
import sys
from datetime import UTC, datetime
from typing import Any

import pytest
from passish_api.adapters.dapr_workflow import (
    ACTIVITY_NAME,
    STOP_EVENT,
    WORKFLOW_NAME,
    DaprWorkflowEngine,
    attempt_workflow,
    engine_state,
    register,
    sdk,
)
from passish_api.adapters.inprocess_workflow import InProcessEngine, Journal
from passish_api.application.admission import DispatchRequest
from passish_api.application.mission_contract import ContractViolation, Json
from passish_api.application.runtime import (
    AttemptResult,
    EngineState,
    EngineStatus,
    EngineUnavailable,
    attempt_for,
    decode_attempt,
    decode_result,
    encode_attempt,
    encode_result,
    instance_id,
    outcome_of,
)
from passish_api.domain.assignment import Outcome

ORG, PRODUCT, OTHER = (
    "00000000-0000-4000-8000-000000000001",
    "00000000-0000-4000-8000-000000000002",
    "00000000-0000-4000-8000-000000000003",
)
MISSION, ASSIGNMENT = (
    "00000000-0000-4000-8000-000000000010",
    "00000000-0000-4000-8000-000000000020",
)
DEADLINE = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)


def request(generation: int = 1, organization: str = ORG) -> DispatchRequest:
    return DispatchRequest(
        organization,
        PRODUCT,
        MISSION,
        ASSIGNMENT,
        f"{MISSION}:1:order",
        generation,
        generation,
        "worker-1",
        DEADLINE,
    )


def test_instance_ids_are_deterministic_scoped_and_unique_per_generation():
    first = instance_id("dapr-workflow", request())
    assert first == instance_id("dapr-workflow", request())
    others = {
        instance_id("dapr-workflow", request(generation=2)),
        instance_id("in-process", request()),
        # Equal assignment IDs in another organization are another instance.
        instance_id("dapr-workflow", request(organization=OTHER)),
    }
    assert first not in others and len(others) == 3
    assert first.startswith("passish-") and len(first) == 48
    assert ASSIGNMENT not in first and ORG not in first


def test_attempt_document_round_trips_and_rejects_unknown_or_foreign_fields():
    attempt = attempt_for("dapr-workflow", request())
    encoded = encode_attempt(attempt)
    assert decode_attempt(encoded) == attempt
    assert encoded["instance_id"] == instance_id("dapr-workflow", request())
    for change, path in (
        ({"extra": 1}, "/extra"),
        ({"schema_version": 2}, "/schema_version"),
        ({"generation": 0}, "/generation"),
        ({"organization_id": ORG.replace("-", "")}, "/organization_id"),
        ({"operation_key": f"{OTHER}:1:order"}, "/operation_key"),
        ({"deadline": "2026-12-15T10:00:00"}, "/deadline"),
    ):
        with pytest.raises(ContractViolation) as error:
            decode_attempt({**encoded, **change})
        assert error.value.path == path
    missing = dict(encoded)
    del missing["worker_id"]
    with pytest.raises(ContractViolation):
        decode_attempt(missing)


def result(**change: Any) -> dict[str, Json]:
    attempt = attempt_for("in-process", request())
    base = AttemptResult(
        attempt.instance_id, attempt.operation_key, 1, Outcome.SUCCEEDED, "submitted"
    )
    return {**encode_result(base), **change}


def test_terminal_states_translate_conservatively():
    attempt = attempt_for("in-process", request())
    completed = EngineState(EngineStatus.COMPLETED, result())
    assert outcome_of(completed, attempt) == (Outcome.SUCCEEDED, "submitted")
    assert decode_result(result()).outcome is Outcome.SUCCEEDED
    for status in (EngineStatus.FAILED, EngineStatus.TERMINATED):
        assert outcome_of(EngineState(status, None), attempt)[0] is Outcome.EFFECT_UNKNOWN
    invalid = EngineState(EngineStatus.COMPLETED, {"outcome": "succeeded"})
    assert outcome_of(invalid, attempt) == (Outcome.EFFECT_UNKNOWN, "invalid_output")
    for change in ({"generation": 2}, {"instance_id": "passish-other"}):
        forged = EngineState(EngineStatus.COMPLETED, result(**change))
        assert outcome_of(forged, attempt) == (None, "identity_mismatch")


# -- the optional Dapr adapter, exercised with a fake client ----------------------------------


class Status:
    def __init__(self, name: str) -> None:
        self.name = name


class State:
    def __init__(self, status: str, output: str | None) -> None:
        self.runtime_status = Status(status)
        self.serialized_output = output


class Client:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.state: State | None = None
        self.error: Exception | None = None

    def _call(self, *call: Any) -> None:
        self.calls.append(call)
        if self.error is not None:
            raise self.error

    def schedule_new_workflow(self, workflow: str, *, input: Json, instance_id: str) -> str:
        self._call("schedule", workflow, input, instance_id)
        return instance_id

    def get_workflow_state(self, instance_id: str, *, fetch_payloads: bool) -> State | None:
        self._call("state", instance_id, fetch_payloads)
        return self.state

    def raise_workflow_event(self, instance_id: str, event_name: str, *, data: Json) -> None:
        self._call("event", instance_id, event_name, data)


def test_dapr_engine_maps_calls_statuses_and_errors():
    client = Client()
    engine = DaprWorkflowEngine(client)
    engine.start("passish-1", {"k": 1})
    engine.request_stop("passish-1")
    assert engine.state("passish-1") is None
    assert client.calls == [
        ("schedule", WORKFLOW_NAME, {"k": 1}, "passish-1"),
        ("event", "passish-1", STOP_EVENT, {}),
        ("state", "passish-1", True),
    ]
    client.state = State("COMPLETED", '{"outcome": "succeeded"}')
    assert engine.state("passish-1") == EngineState(
        EngineStatus.COMPLETED, {"outcome": "succeeded"}
    )
    assert engine_state("STALLED", None).status is EngineStatus.SUSPENDED
    assert engine_state("COMPLETED", "not json").output is None
    with pytest.raises(EngineUnavailable):
        engine_state("UNKNOWN", None)
    client.error = TimeoutError("deadline exceeded")
    for call in (
        lambda: engine.start("passish-1", {}),
        lambda: engine.state("passish-1"),
        lambda: engine.request_stop("passish-1"),
    ):
        with pytest.raises(EngineUnavailable):
            call()


class Recorder:
    def __init__(self) -> None:
        self.workflows: dict[str, Any] = {}
        self.activities: dict[str, Any] = {}

    def register_workflow(self, fn: Any, *, name: str) -> None:
        self.workflows[name] = fn

    def register_activity(self, fn: Any, *, name: str) -> None:
        self.activities[name] = fn

    def start(self) -> None: ...
    def shutdown(self) -> None: ...


class Context:
    def call_activity(self, activity: str, *, input: Json) -> Json:
        return ("task", activity, input)


def test_workflow_is_one_deterministic_activity_registered_under_stable_names():
    runtime = Recorder()
    register(runtime, lambda payload: {"ran": payload})
    assert runtime.workflows == {WORKFLOW_NAME: attempt_workflow}
    assert runtime.activities[ACTIVITY_NAME](object(), {"x": 1}) == {"ran": {"x": 1}}
    workflow = attempt_workflow(Context(), {"x": 1})
    assert next(workflow) == ("task", ACTIVITY_NAME, {"x": 1})
    with pytest.raises(StopIteration) as done:
        workflow.send({"outcome": "succeeded"})
    assert done.value.value == {"outcome": "succeeded"}


def test_default_build_does_not_install_or_import_the_dapr_sdk():
    assert importlib.util.find_spec("dapr") is None
    with pytest.raises(ImportError):
        sdk()
    probe = (
        "import sys, passish_api.main, passish_api.adapters.dapr_workflow, "
        "passish_api.adapters.inprocess_workflow, passish_api.application.runtime; "
        "assert not any(n == 'dapr' or n.startswith('dapr.') for n in sys.modules)"
    )
    subprocess.run([sys.executable, "-c", probe], check=True)


def test_in_process_engine_mimics_upstream_instance_id_reuse():
    engine = InProcessEngine(Journal())
    engine.start("passish-1", {})
    with pytest.raises(EngineUnavailable):
        engine.start("passish-1", {})  # Running: refused.
    engine.terminate("passish-1")
    engine.start("passish-1", {})  # Terminal: upstream runs the ID again.
    assert engine.journal.starts["passish-1"] == 2
    strict = InProcessEngine(Journal(), reuse_terminal_ids=False)
    strict.start("passish-2", {})
    strict.terminate("passish-2")
    with pytest.raises(EngineUnavailable):
        strict.start("passish-2", {})
