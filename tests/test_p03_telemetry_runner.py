"""Offline conversion of #81 runner envelopes to the #84 telemetry layer.

The hand-built fixture keeps the historical p03.runner.v1 draft of shop-lost-ack-committed:
replay input (task at step 0, observations) followed by the runner output (action, decision,
outcome). Synthetic markers are added to free-form payload fields to show that none of them
is exported. The regression at the end converts every committed p03.runner.v2 valid case,
input plus the Python runner's actual output.
"""

import copy
import importlib
import importlib.util
import json
import sys
from collections import Counter
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

PATH = Path(__file__).resolve().parents[1] / "experiments/p03-observability/correlation.py"


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("p03_correlation_runner", PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


c = load()
M = c.MARKERS
RUN, CASE = "run-0001", "shop-lost-ack-committed"


def env(step: int, kind: str, payload: dict[str, Any], **header: Any) -> dict[str, Any]:
    base = {
        "schema_version": "p03.runner.v1",
        "run_id": RUN,
        "case_id": CASE,
        "product": "shop",
        "attempt": 1,
        "step": step,
        "kind": kind,
        "payload": payload,
    }
    return base | header


def observation(step: int, status: str, facts: dict[str, Any]) -> dict[str, Any]:
    return env(step, "observation", {"status": status, "elapsed_ms": 40, "facts": facts})


def action(step: int, name: str, effect: str | None, args: dict[str, Any]) -> dict[str, Any]:
    payload = {
        "action": name,
        "args": args,
        "effect": effect,
        "operation_id": f"op-1-{step:04d}",
        "target": "shop-a " + M["target_payload"],
    }
    return env(step, "action", payload)


def decision(step: int, remaining: int) -> dict[str, Any]:
    payload = {"actions_remaining": remaining, "reason": None, "verdict": "allowed"}
    return env(step, "decision", payload)


TASK = env(
    0,
    "task",
    {
        "goal": "purchase",
        "target": "shop-a " + M["tenant_payload"],
        "allowed_actions": ["open_catalog", "add_item", "checkout", "read_inventory"],
        "max_actions": 30,
        "max_elapsed_ms": 120000,
    },
)
INPUT = [
    TASK,
    observation(1, "ok", {"items": 3}),
    observation(2, "ok", {"cart_quantity": 2, "note": M["credential"]}),
    observation(3, "unacknowledged", {}),
    observation(4, "ok", {"effect": "committed", "receipt_total": 2400}),
    observation(5, "ok", {"stock": 1}),
]
ACTIONS = [
    ("open_catalog", "read", {}),
    ("add_item", "mutation", {"quantity": 2, "sku": "mug " + M["prompt"]}),
    ("checkout", "mutation", {}),
    ("reconcile", "read", {"operation_id": "op-1-0003"}),
    ("read_inventory", "read", {"sku": "mug"}),
]
OUTPUT = [
    record
    for step, (name, effect, args) in enumerate(ACTIONS, 1)
    for record in (action(step, name, effect, args), decision(step, 31 - step))
] + [
    env(
        6,
        "outcome",
        {
            "actions_used": 5,
            "committed_operations": ["op-1-0002", "op-1-0003"],
            "elapsed_ms": 280,
            "pending_operation": None,
            "reason": None,
            "status": "completed",
            "unused_observations": 0,
        },
    )
]
STREAM = INPUT + OUTPUT


def exported(spans: list[Any]) -> str:
    return json.dumps([[s.name, dict(s.attributes)] for s in spans], sort_keys=True)


def test_every_envelope_becomes_exactly_one_span_with_a_distinct_key() -> None:
    spans = c.convert_runner(STREAM, "scope-a")
    assert len(spans) == len(STREAM) == 17
    assert len({s.key for s in spans}) == 17
    per_step = Counter(s.key[2] for s in spans)
    assert per_step[0] == 1 and per_step[6] == 1
    assert all(per_step[step] == 3 for step in range(1, 6)), "action, decision, observation"
    kinds = {(s.key[2], s.attributes["passish.runner.kind"]) for s in spans if s.key[2] == 3}
    assert kinds == {(3, "observation"), (3, "action"), (3, "decision")}


def test_no_raw_identifier_or_payload_is_exported() -> None:
    spans = c.convert_runner(STREAM, "scope-a")
    text = exported(spans)
    assert not any(c.scan([text]).values())
    for raw in (RUN, CASE, "op-1-0", "shop-a", "mug", "receipt_total", "sku"):
        assert raw not in text
    assert all(key in c.SPAN_ALLOWLIST for s in spans for key in s.attributes)
    by_kind = {s.attributes["passish.runner.kind"]: s.attributes for s in spans}
    assert by_kind["task"]["passish.runner.dropped_fields"] == 1  # target
    assert by_kind["action"]["passish.runner.dropped_fields"] == 2  # args, target


def test_operations_map_to_opaque_scoped_ids_that_still_join() -> None:
    spans = c.convert_runner(STREAM, "scope-a")
    actions = [s.attributes for s in spans if s.attributes["passish.runner.kind"] == "action"]
    operations = [a["passish.operation_id"] for a in actions]
    assert len(set(operations)) == 5
    assert all(op.startswith("op_") for op in operations)
    assert operations[2] == c.opaque("op", "scope-a", RUN, "op-1-0003")
    outcome = next(s.attributes for s in spans if s.attributes["passish.runner.kind"] == "outcome")
    assert outcome["passish.runner.committed_count"] == 2
    assert outcome["passish.runner.stop"] == "completed"


def test_equal_runner_ids_in_different_scopes_never_merge() -> None:
    first = c.convert_runner(STREAM, "scope-a")
    second = c.convert_runner(STREAM, "scope-b")
    assert {s.key for s in first}.isdisjoint({s.key for s in second})
    assert len({s.key for s in first} | {s.key for s in second}) == 34


def test_unknown_proposed_action_exports_as_unlisted() -> None:
    stream = copy.deepcopy(STREAM)
    stream[6]["payload"]["action"] = "drop_tables " + M["prompt"]
    stream[6]["payload"]["effect"] = None
    spans = c.convert_runner(stream, "scope-a")
    assert spans[6].attributes["passish.runner.action"] == "unlisted"
    assert "passish.runner.effect" not in spans[6].attributes
    assert not any(c.scan([exported(spans)]).values())


def mutate(index: int, path: tuple[str, ...], value: Any) -> list[dict[str, Any]]:
    stream = copy.deepcopy(STREAM)
    target = stream[index]
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    return stream


@pytest.mark.parametrize(
    ("stream", "reason"),
    [
        (mutate(1, ("schema_version",), "p03.runner.v2"), "schema"),
        (mutate(1, ("run_id",), "Run-0001 " + M["credential"]), "identifier"),
        (mutate(1, ("case_id",), "x" * 65), "identifier"),
        (mutate(1, ("attempt",), 11), "range"),
        (mutate(1, ("attempt",), True), "range"),
        (mutate(1, ("step",), 1001), "range"),
        (mutate(1, ("step",), 0), "sequence"),
        (mutate(0, ("kind",), "observation"), "sequence"),
        (mutate(1, ("kind",), "thought"), "payload"),
        (mutate(1, ("attempt",), 2), "header"),
        (mutate(1, ("case_id",), "shop-complete"), "header"),
        (STREAM + [copy.deepcopy(STREAM[7])], "duplicate"),
        (mutate(1, ("payload", "status"), "ok " + M["tenant_payload"]), "payload"),
        (mutate(1, ("payload", "elapsed_ms"), 120_001), "payload"),
        (mutate(6, ("payload", "operation_id"), "op_" + M["credential"]), "identifier"),
        (mutate(1, ("payload",), "raw " + M["prompt"]), "payload"),
        (mutate(1, ("extra",), M["prompt"]), "envelope"),
    ],
)
def test_invalid_runner_input_fails_with_a_fixed_reason(stream, reason) -> None:
    with pytest.raises(c.ConversionError) as error:
        c.convert_runner(stream, "scope-a")
    assert error.value.reason == reason
    assert not any(c.scan([str(error.value), repr(error.value.args)]).values())


def test_scope_must_itself_be_a_runner_identifier() -> None:
    with pytest.raises(c.ConversionError):
        c.convert_runner(STREAM, "Scope/A")


def test_historical_v1_stream_keeps_its_schema_label() -> None:
    spans = c.convert_runner(STREAM, "scope-a")
    assert {s.attributes["passish.runner.schema"] for s in spans} == {"p03.runner.v1"}


def as_v2(stream: list[dict[str, Any]]) -> list[dict[str, Any]]:
    converted = copy.deepcopy(stream)
    for envelope in converted:
        envelope["schema_version"] = "p03.runner.v2"
    converted[-1]["payload"]["status"] = "proposer_finished"
    return converted


@pytest.mark.parametrize(
    ("stream", "reason", "index"),
    [
        (as_v2(STREAM)[:3] + STREAM[3:], "schema", 3),
        (STREAM[:-1] + as_v2(STREAM)[-1:], "schema", 16),
        (mutate(0, ("schema_version",), "p03.runner.v3"), "schema", 0),
        (mutate(16, ("payload", "status"), "proposer_finished"), "payload", 16),
        (
            as_v2(STREAM)[:-1] + [mutate(16, ("schema_version",), "p03.runner.v2")[16]],
            "payload",
            16,
        ),
    ],
    ids=["v2-then-v1", "v1-then-v2", "unknown", "v1-with-v2-stop", "v2-with-v1-stop"],
)
def test_mixed_schemas_and_vocabularies_are_rejected(stream, reason, index) -> None:
    with pytest.raises(c.ConversionError) as error:
        c.convert_runner(stream, "scope-a")
    assert (error.value.reason, error.value.index) == (reason, index)


RUNNER_DIR = Path(__file__).resolve().parents[1] / "experiments/p03-runner"
VALID_CASES = sorted((RUNNER_DIR / "cases/valid").glob("*.json"))


def runner_cli() -> ModuleType:
    sys.path.insert(0, str(RUNNER_DIR / "python"))
    return importlib.import_module("p03_runner.cli")


def strings(value: object) -> set[str]:
    """Every string key and value inside a payload."""
    if isinstance(value, str):
        return {value}
    if isinstance(value, dict):
        return {k for k in value} | {s for v in value.values() for s in strings(v)}
    if isinstance(value, list):
        return {s for item in value for s in strings(item)}
    return set()


# Values the telemetry layer exports on purpose: closed vocabularies and schema labels.
EXPORTED_VOCABULARY = {
    member.value
    for enum in (
        c.RunnerKind,
        c.RunnerGoal,
        c.RunnerStatus,
        c.RunnerEffect,
        c.RunnerVerdict,
        c.RunnerDenial,
        c.RunnerStop,
        c.RunnerAction,
        c.Product,
    )
    for member in enum
} | set(c.RUNNER_SCHEMAS)


def test_committed_v2_cases_convert_one_to_one_without_leakage() -> None:
    assert len(VALID_CASES) == 15
    cli = runner_cli()
    all_keys: set[object] = set()
    total = 0
    for path in VALID_CASES:
        data = path.read_bytes()
        code, output = cli.process(data)
        assert code == 0, path.stem
        stream = json.loads(data) + [json.loads(line) for line in output.splitlines()]
        spans = c.convert_runner(stream, path.stem)
        assert len(spans) == len(stream), path.stem
        keys = {s.key for s in spans}
        assert len(keys) == len(stream), path.stem
        all_keys |= keys
        total += len(stream)
        assert {s.attributes["passish.runner.schema"] for s in spans} == {"p03.runner.v2"}
        stops = [
            s.attributes["passish.runner.stop"]
            for s in spans
            if "passish.runner.stop" in s.attributes
        ]
        assert len(stops) == 1 and stops[0] != "completed"
        text = exported(spans)
        assert not any(c.scan([text]).values())
        raw = {stream[0]["run_id"], stream[0]["case_id"]}
        for envelope in stream:
            raw |= strings(envelope["payload"])
        for value in raw - EXPORTED_VOCABULARY:
            assert json.dumps(value) not in text, (path.stem, value)
        for fragment in ("run-0001", path.stem, "shop-a", "booking-a", "op-1-", "slot-09", "mug"):
            assert fragment not in text, (path.stem, fragment)
    # Equal runner IDs (every case uses run-0001) stay distinct across case scopes.
    assert len(all_keys) == total
