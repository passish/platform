"""Offline checks of the local OpenTelemetry sink. Run inside the isolated environment:

cd experiments/p03-observability && uv run --frozen pytest
"""

import os
import socket
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from correlation import (  # noqa: E402
    MAX_METRIC_SERIES,
    Case,
    Product,
    compare,
    reference,
    scan,
    script,
)
from otel_sink import (  # noqa: E402
    Mode,
    Sink,
    default_exception_capture,
    environment_controls,
)
from run import EXPORT_ENV, no_egress  # noqa: E402


def run(mode: Mode, case: Case, product: Product = Product.SHOP) -> tuple[Sink, dict]:
    instructions = script(case, product)
    sink = Sink(mode)
    sink.apply(instructions)
    return sink, compare(reference(instructions), sink.observed()).as_dict()


@pytest.mark.parametrize("case", [Case.SUCCESS, Case.RETRY, Case.TIMEOUT])
def test_allowlisted_reconstructs_every_step_without_markers(case: Case) -> None:
    sink, result = run(Mode.ALLOWLISTED, case)
    assert result["matched_steps"] == result["expected_steps"]
    assert result["missing"] == result["orphans"] == result["outcome_mismatch"] == []
    assert result["attempts_reconstructed"] == result["attempts_expected"]
    assert not any(scan(sink.exported_text()).values())


def test_naive_control_exposes_markers_so_the_scan_can_fail() -> None:
    sink, _ = run(Mode.NAIVE, Case.TIMEOUT)
    found = scan(sink.exported_text())
    assert found["credential"] and found["prompt"] and found["tenant_payload"]


def test_lost_span_is_reported_as_a_gap_not_invented() -> None:
    sink, result = run(Mode.ALLOWLISTED, Case.LOST_SPAN)
    assert result["missing"] == ["a1:attempt", "a1:tool/submit"]
    assert result["orphans"] == ["a1:tool/browse", "a1:tool/infer"]
    assert result["invented_steps"] == 0
    assert (result["attempts_reconstructed"], result["attempts_expected"]) == (1, 2)
    # The target still recorded its own effect; nothing on the platform side acknowledges it.
    assert sink.target_join()["effects_without_platform_submit"] == 1


def test_retry_correlates_both_attempts_under_one_run() -> None:
    sink, _ = run(Mode.ALLOWLISTED, Case.RETRY)
    runs = {o.run_id for o in sink.observed()}
    attempts = {o.attempt for o in sink.observed()}
    assert len(runs) == 1 and attempts == {0, 1, 2}
    assert len({s.context.trace_id for s in sink.finished() if s.context}) == 1


def test_errors_keep_only_the_closed_error_type() -> None:
    sink, _ = run(Mode.ALLOWLISTED, Case.TIMEOUT)
    failed = [s for s in sink.finished() if s.status.status_code.name == "ERROR"]
    assert failed
    for span in failed:
        assert span.events == ()
        assert span.status.description is None
        assert (span.attributes or {})["passish.error_type"] == "timeout"


def test_default_exception_capture_discloses_the_message() -> None:
    assert scan([default_exception_capture("x SYNTH-CRED-41d7c2e9")])["credential"] == 2


def test_target_observations_stay_outside_the_platform_trace() -> None:
    sink, _ = run(Mode.ALLOWLISTED, Case.SUCCESS)
    join = sink.target_join()
    assert join["target_in_platform_trace"] == join["target_parented_by_platform"] == 0
    assert join["effects_joined_to_platform_submit"] == 1


def test_metric_series_stay_bounded_as_runs_grow() -> None:
    sinks = {mode: Sink(mode) for mode in Mode}
    for seq in range(60):
        for sink in sinks.values():
            sink.apply(script(Case.RETRY, list(Product)[seq % 2], seq))
            sink.reset()
    assert sinks[Mode.ALLOWLISTED].metric_series() <= MAX_METRIC_SERIES
    assert sinks[Mode.NAIVE].metric_series() > 60


def test_guard_refuses_and_counts_egress_and_the_sink_makes_none() -> None:
    with no_egress() as egress:
        with pytest.raises(OSError):
            socket.create_connection(("192.0.2.10", 4318), timeout=0.1)
        assert egress.attempts == 1
        run(Mode.ALLOWLISTED, Case.SUCCESS)
        controls = environment_controls()
    assert egress.attempts == 1
    assert controls["default_provider_spans_exported"] == 0
    assert "SYNTH-ENV-0b9d2270" in str(controls["default_resource_text"])
    assert all(key not in os.environ for key in EXPORT_ENV)


def test_current_code_reproduces_the_recorded_deterministic_results() -> None:
    """Provenance: later edits must not change what r20261216 recorded at 80ef02176f29."""
    import json

    from run import cases

    recorded = json.loads(
        (Path(__file__).resolve().parents[1] / "evidence/r20261216.json").read_text()
    )
    assert recorded["revision"] == "80ef02176f29"
    current = cases()
    for mode, per_case in recorded["cases"].items():
        for name, result in per_case.items():
            now = current[mode][name]  # type: ignore[index]
            for key in ("comparison", "separation", "markers", "rejected_attribute_keys"):
                assert now[key] == result[key], (mode, name, key)


def test_converted_runner_spans_export_one_to_one_without_payload() -> None:
    from correlation import convert_runner

    def env(step: int, kind: str, payload: dict) -> dict:
        return {
            "schema_version": "p03.runner.v1",
            "run_id": "run-0001",
            "case_id": "shop-lost-ack-committed",
            "product": "shop",
            "attempt": 1,
            "step": step,
            "kind": kind,
            "payload": payload,
        }

    stream = [
        env(
            0,
            "task",
            {
                "goal": "purchase",
                "target": "SYNTH-TENANT-5a0f8e17",
                "allowed_actions": ["checkout"],
                "max_actions": 30,
                "max_elapsed_ms": 120000,
            },
        ),
        env(
            1,
            "observation",
            {
                "status": "unacknowledged",
                "elapsed_ms": 120,
                "facts": {"note": "SYNTH-CRED-41d7c2e9"},
            },
        ),
        env(
            1,
            "action",
            {
                "action": "checkout",
                "args": {"x": "SYNTH-PROMPT-9be310aa"},
                "effect": "mutation",
                "operation_id": "op-1-0001",
                "target": "t",
            },
        ),
        env(1, "decision", {"actions_remaining": 30, "reason": None, "verdict": "allowed"}),
    ]
    sink = Sink(Mode.ALLOWLISTED)
    for span in convert_runner(stream, "scope-a"):
        sink.tracer.start_span(span.name, attributes=dict(span.attributes)).end()
    finished = sink.finished()
    assert len(finished) == 4
    keys = {
        (s.attributes["passish.runner.step"], s.attributes["passish.runner.kind"])
        for s in finished
        if s.attributes
    }
    assert keys == {(0, "task"), (1, "observation"), (1, "action"), (1, "decision")}
    assert not any(scan(sink.exported_text()).values())
    assert "run-0001" not in "".join(sink.exported_text())
