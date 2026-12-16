"""Evaluator side of #92: verification, separation and curation of the comparison.

Synthetic run directories only, built in a temporary directory. The unchanged #85 bridge
and its key score both submissions; nothing here runs a browser or a model.
"""

import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
HYBRID = ROOT / "experiments/p03-hybrid"
sys.path.insert(0, str(Path(__file__).resolve().parent))


def _load(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


compare = _load("p03_hybrid_compare_under_test", HYBRID / "evaluator/compare.py")
frozen: ModuleType = _load("p03_hybrid_frozen_tests", ROOT / "tests/test_p03_hybrid.py")
KEY = json.loads(compare.load_bridge().KEY_PATH.read_text())
MARKER = "synthetic-marker-zz"


def canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def make_run_dir(tmp: Path, manifest: bool = True) -> Path:
    """Two runs of one synthetic shop case with a changed total: scripted and model."""
    (tmp / "host").mkdir()
    (tmp / "evaluator/records").mkdir(parents=True)
    catalog = frozen.CATALOG | {"item_3": MARKER, "price_3": 999}
    steps = frozen.shop_run(catalog=catalog, checkout=frozen.receipt(total=5050))
    case = {"case_id": "case-aaaaaaaaaaaa", "product": "shop", "variant": "defect"}
    runs = []
    for order, (config, report) in enumerate(
        [
            ("scripted", {"claimed_complete": True, "findings": []}),
            ("pydantic-ai-b", None),
        ]
    ):
        run_id = f"run-{order:016x}"
        target = {
            "run_id": run_id,
            "product": "shop",
            "revision": KEY["fixture_revision"],
            "final_snapshot": {
                "orders": [
                    {
                        "actor": "shopper",
                        "lines": [["kettle", 2, 4600], ["filter", 1, 350]],
                    }
                ]
            },
            "events": [{"kind": "order_placed"}],
        }
        record = frozen.record("shop", steps)
        record |= {
            "run_id": run_id,
            "case_id": case["case_id"],
            "product": "shop",
            "attempt": 1,
            "configuration": config,
            "target_seal_sha256": hashlib.sha256(canonical(target)).hexdigest(),
        }
        record["proposer"] = {"report": report, "stop_reason": "finished"}
        (tmp / "host" / f"{run_id}.host.json").write_text(json.dumps(record))
        (tmp / "evaluator/records" / f"{run_id}.target.json").write_text(json.dumps(target))
        runs.append({"run_id": run_id, "case_id": case["case_id"], "attempt": 1, "order": order})
    (tmp / "evaluator/plan.json").write_text(json.dumps({"cases": [case], "runs": runs}))
    if manifest:
        listed = {
            p.relative_to(tmp).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in tmp.rglob("*.json")
        }
        (tmp / "manifest.json").write_text(json.dumps(listed))
    return tmp


def test_detector_and_model_are_scored_as_separate_submissions(tmp_path: Path) -> None:
    result = compare.compare(make_run_dir(tmp_path), "synthetic", None)
    rows = {r["configuration"]: r for r in result["runs"]}
    model = rows["pydantic-ai-b"]["model"]
    assert model["report_missing"] is True and model["findings"] == []
    assert rows["scripted"]["model"]["submission"] == "scripted_reference"
    for row in rows.values():
        assert row["detector"]["reported"] == [
            {"kind": "defect", "property": "order-total", "evidence_step": 4}
        ]
        assert row["detector"]["findings"] == [["defect", "order-total"]]
        assert row["detector"]["status"] == "complete"
    assert result["original_scorer_reproduced"] is None
    assert result["provenance"].startswith("public calibration")
    summary = result["summary"]["pydantic-ai-b"]
    assert summary["model_or_reference"]["counts"]["report_missing"] == 1
    assert summary["detector"]["counts"]["report_missing"] == 0
    assert summary["paired"] == {"detector_matched_more": 1}


def test_output_keeps_no_page_values_or_local_paths(tmp_path: Path) -> None:
    text = json.dumps(compare.compare(make_run_dir(tmp_path), "synthetic", None))
    assert MARKER not in text
    assert str(tmp_path) not in text and str(Path.home()) not in text


def test_tampered_record_is_refused(tmp_path: Path) -> None:
    run_dir = make_run_dir(tmp_path)
    host = next((run_dir / "host").glob("*.json"))
    host.write_text(host.read_text().replace('"ok"', '"ok" ', 1))
    with pytest.raises(compare.Refused, match="manifest mismatch"):
        compare.compare(run_dir, "synthetic", None)


def test_unlisted_record_is_refused(tmp_path: Path) -> None:
    run_dir = make_run_dir(tmp_path)
    (run_dir / "host/run-ffffffffffffffff.host.json").write_text("{}")
    with pytest.raises(compare.Refused, match="unlisted"):
        compare.compare(run_dir, "synthetic", None)


def test_changed_detector_is_refused(tmp_path: Path) -> None:
    freeze = json.loads(compare.FREEZE_PATH.read_text())
    name = sorted(freeze["files"])[0]
    freeze["files"][name] = "0" * 64
    path = tmp_path / "freeze.json"
    path.write_text(json.dumps(freeze))
    with pytest.raises(compare.Refused, match="frozen file changed"):
        compare.verify_freeze(path)
    assert compare.verify_freeze()["combined_sha256"] == freeze["combined_sha256"]


def test_original_scorer_differences_are_reported_not_hidden(tmp_path: Path) -> None:
    run_dir = make_run_dir(tmp_path, manifest=False)
    first = compare.compare(run_dir, "synthetic", None)
    bridge = compare.load_bridge()
    rows: list[dict[str, Any]] = []
    for row in first["runs"]:
        original = {k: row["model"][k] for k in (*compare.COMPARED_FIELDS, "bridge_counts")}
        rows.append({"run_id": row["run_id"], **original})
    rows[0]["counts"] = rows[0]["counts"] | {"matched_defects": 7}
    evidence = {
        "bridge": {
            "bridge_sha256": compare.sha256_file(compare.BRIDGE_PATH),
            "key_sha256": bridge.sha256(KEY),
        },
        "runs": rows,
    }
    path = tmp_path / "original.json"
    path.write_text(json.dumps(evidence))
    result = compare.compare(run_dir, "synthetic", path)
    assert result["original_scorer_reproduced"] is False
    assert result["original_scorer_differences"] == [rows[0]["run_id"]]
    evidence["bridge"]["bridge_sha256"] = "0" * 64
    path.write_text(json.dumps(evidence))
    with pytest.raises(compare.Refused, match="bridge differs"):
        compare.compare(run_dir, "synthetic", path)


def test_committed_evidence_matches_its_inputs_and_keeps_counts_apart() -> None:
    for path in sorted((HYBRID / "evidence").glob("*.json")):
        evidence = json.loads(path.read_text())
        assert evidence["schema"] == compare.COMPARISON
        assert (
            evidence["freeze"]["combined_sha256"]
            == json.loads(compare.FREEZE_PATH.read_text())["combined_sha256"]
        )
        assert evidence["scorer"]["bridge_sha256"] == compare.sha256_file(compare.BRIDGE_PATH)
        assert str(Path.home()) not in path.read_text()
        for block in evidence["summary"].values():
            for side in ("model_or_reference", "detector"):
                counts = block[side]["counts"]
                for name in (
                    "false_findings",
                    "missed_defects",
                    "unresolved_ambiguities",
                    "report_missing",
                    "interventions",
                ):
                    assert name in counts
