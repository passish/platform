"""#86 freeze manifest: integrity, binding of A/B and rebuild from the frozen commit.

Standard library only. No model, browser, network or fresh case is used.
"""

import copy
import importlib
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[1]
EXPERIMENT = ROOT / "experiments/p03-acceptance"
sys.path.insert(0, str(EXPERIMENT))

freeze: ModuleType = importlib.import_module("p03acceptance.freeze")

COMMIT = "4fdb0628c8f420475177329a21b8c4f881494d96"
MANIFEST_PATH = EXPERIMENT / "freeze/manifest-4fdb062.json"
MANIFEST = json.loads(MANIFEST_PATH.read_text())


def commit_available() -> bool:
    done = subprocess.run(
        ["git", "cat-file", "-e", f"{COMMIT}^{{commit}}"], cwd=ROOT, capture_output=True
    )
    return done.returncode == 0


def test_manifest_digest_is_self_consistent() -> None:
    assert MANIFEST["commit"] == COMMIT
    assert freeze.manifest_problems(MANIFEST, tree=False) == []


def test_tampered_manifest_is_detected() -> None:
    edited = copy.deepcopy(MANIFEST)
    edited["candidate"]["surface"]["constants"]["MAX_OUTPUT_TOKENS"] = 800
    assert freeze.manifest_problems(edited, tree=False) == ["manifest_digest"]


def test_compared_configurations_match_85_evidence_and_differ_only_in_instructions() -> None:
    configs = MANIFEST["configurations"]
    assert MANIFEST["compared"] == ["pydantic-ai-a", "pydantic-ai-b"]
    for name in ("pydantic-ai-a", "pydantic-ai-b", "scripted", "direct-b"):
        assert configs[name]["sha256"] == freeze.EVIDENCE_CONFIG_SHA256[name]
    a, b = configs["pydantic-ai-a"], configs["pydantic-ai-b"]
    assert a["strategy"] == b["strategy"] == "pydantic-ai"
    assert a["model"] == b["model"]
    assert a["instructions_sha256"] != b["instructions_sha256"]
    assert a["instructions_sha256"].startswith("33dc9030")
    assert b["instructions_sha256"].startswith("3cd56f88")


def test_candidate_interface_constants_are_bound() -> None:
    surface = MANIFEST["candidate"]["surface"]
    assert surface["constants"]["MAX_OUTPUT_TOKENS"] == 400
    assert surface["constants"]["REQUEST_CAP_S"] == 60.0
    assert surface["constants"]["PROTOCOL"] == "p03-agent-candidate/1"
    assert set(surface["function_sha256"]) == set(freeze.CANDIDATE_FUNCTIONS)
    assert set(surface["text_sha256"]) == set(freeze.CANDIDATE_TEXTS)


def test_scoring_and_plan_are_fixed_without_thresholds() -> None:
    scoring, plan = MANIFEST["scoring"], MANIFEST["plan"]
    assert "No score threshold" in scoring["no_threshold"]
    assert scoring["key_view"]["provenance"] == "withheld"
    assert plan["bounds"]["max_actions"] == 30
    assert plan["bounds"]["max_elapsed_ms"] == 120_000
    assert plan["repeats"] == scoring["repeats"] == 3
    assert MANIFEST["model"]["weights_sha256"]["model-00001-of-00002.safetensors"].startswith(
        "a68b8755"
    )


def test_runner_tree_digest_matches_85_evidence() -> None:
    tree = MANIFEST["trees"]["experiments/p03-runner/python"]
    assert tree["source_digest"].startswith("800126e5")


@pytest.mark.skipif(not commit_available(), reason="frozen commit not in this clone")
def test_manifest_rebuilds_from_frozen_commit() -> None:
    assert freeze.build(COMMIT) == MANIFEST


@pytest.mark.skipif(not commit_available(), reason="frozen commit not in this clone")
def test_build_rejects_configuration_drift(monkeypatch: pytest.MonkeyPatch) -> None:
    drifted = dict(freeze.EVIDENCE_CONFIG_SHA256, **{"pydantic-ai-b": "0" * 64})
    monkeypatch.setattr(freeze, "EVIDENCE_CONFIG_SHA256", drifted)
    with pytest.raises(ValueError, match="pydantic-ai-b"):
        freeze.build(COMMIT)
