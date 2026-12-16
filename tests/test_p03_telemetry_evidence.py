"""Invariants of the committed #84 V005 evidence and its isolation from the default build."""

import json
import re
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
TRIAL = ROOT / "experiments/p03-observability"
EVIDENCE = sorted((TRIAL / "evidence").glob("r*.json"))
MARKER = re.compile(r"SYNTH-[A-Z]+-[0-9a-f]{8}")


def test_evidence_exists() -> None:
    assert EVIDENCE


@pytest.fixture(params=EVIDENCE, ids=lambda path: path.name)
def evidence(request) -> dict[str, Any]:
    text = request.param.read_text()
    assert not MARKER.search(text), "evidence must hold marker counts, never markers"
    return json.loads(text)


def test_export_stays_local_and_no_egress_was_attempted(evidence) -> None:
    assert evidence["egress_attempts"] == 0
    assert evidence["export"]["configured_exporters"] == ["in-memory"]
    assert evidence["environment"]["export_distributions_installed"] == []
    controls = evidence["environment_controls"]
    # The same variables silence a default provider and leak into a default resource.
    assert controls["default_provider_spans_exported"] == 0
    assert controls["default_resource_markers"]["operator_environment"] == 1


def test_allowlisted_cases_disclose_nothing_and_the_naive_control_does(evidence) -> None:
    cases = evidence["cases"]
    assert set(cases["allowlisted"]) == set(cases["naive"])
    assert len(cases["allowlisted"]) == 8
    for name, result in cases["allowlisted"].items():
        assert not any(result["markers"].values()), name
        assert result["separation"]["target_in_platform_trace"] == 0, name
    for name, result in cases["naive"].items():
        assert sum(result["markers"].values()) > 0, name
    assert evidence["default_exception_capture"]["credential"] > 0


def test_correlation_reports_gaps_without_inventing_steps(evidence) -> None:
    for mode in evidence["cases"].values():
        for name, result in mode.items():
            comparison = result["comparison"]
            assert comparison["invented_steps"] == comparison["uncorrelatable_spans"] == 0
            if name.startswith("lost_span/"):
                assert comparison["missing"] == ["a1:attempt", "a1:tool/submit"]
                assert comparison["attempts_reconstructed"] == 1
                assert result["separation"]["effects_without_platform_submit"] == 1
            else:
                assert comparison["matched_steps"] == comparison["expected_steps"], name
                assert comparison["missing"] == comparison["orphans"] == [], name


def test_metric_series_respect_the_closed_label_bound(evidence) -> None:
    cardinality = evidence["cardinality"]
    assert cardinality["allowlisted_series"] <= cardinality["allowlisted_bound"] == 40
    assert cardinality["naive_series"] > cardinality["allowlisted_bound"]


def test_default_build_does_not_import_the_trial_or_the_sdk() -> None:
    sources = [*ROOT.glob("apps/*/src/**/*.py"), *ROOT.glob("packages/*/src/**/*.py")]
    assert sources
    for path in sources:
        text = path.read_text()
        assert "opentelemetry" not in text and "p03-observability" not in text, path
    # fastapi and mcp already pull opentelemetry-api, a no-op without an SDK; the SDK and
    # every exporter stay out of the default lock.
    lock = (ROOT / "uv.lock").read_text()
    assert 'name = "opentelemetry-sdk"' not in lock
    assert 'name = "opentelemetry-exporter' not in lock
