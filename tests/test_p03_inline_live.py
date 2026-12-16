"""#94 live-trial plumbing without a model or browser, and the evaluator comparison.

The live runner is exercised with the standard-library HTTP driver and the scripted #85
candidate (no model, no Playwright, no sandbox because the default environment lives in
the repository the sandbox denies). The comparison is exercised against a synthetic
baseline built the same way, never against private trial records.
"""

import hashlib
import importlib
import importlib.util
import json
import shutil
import sys
from functools import cache
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
INLINE = ROOT / "experiments/p03-inline"
AGENT = ROOT / "experiments/p03-agent"
sys.path.insert(0, str(INLINE))

live: ModuleType = importlib.import_module("p03inline.live")
SCRIPTED = AGENT / "configs/scripted.json"


def load_compare() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "p03_inline_compare", INLINE / "evaluator/compare.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


compare = load_compare()


def trial(out: Path) -> int:
    return int(live.main(
        ["--out", str(out), "--driver", "http", "--config", str(SCRIPTED), "--repeats", "1",
         "--no-sandbox", "--label", "test"]
    ))  # fmt: skip


@cache
def runs(root: str) -> tuple[Path, Path]:
    base = Path(root)
    guarded, baseline = base / "guarded", base / "baseline"
    assert trial(guarded) == 0
    assert trial(baseline) == 0
    manifest = {
        p.relative_to(baseline).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(baseline.rglob("*.json"))
        if p.parent.name in {"host", "records"} or p.name == "plan.json"
    }
    (baseline / "manifest.json").write_text(json.dumps(manifest))
    return guarded, baseline


@pytest.fixture(scope="module")
def dirs(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    return runs(str(tmp_path_factory.mktemp("inline-live")))


def test_live_runner_records_guard_freeze_and_bridge_verdicts(dirs: tuple[Path, Path]) -> None:
    guarded, _ = dirs
    trial_record = json.loads((guarded / "trial.json").read_text())
    assert trial_record["planned_runs"] == 8 and len(trial_record["runs"]) == 8
    assert trial_record["evaluator_exit"] == 0 and trial_record["stopped"] is None
    assert trial_record["freeze_sha256"] == json.loads(live.FREEZE.read_text())["combined_sha256"]
    for path in (guarded / "host").glob("*.host.json"):
        host = json.loads(path.read_text())
        guard = host["guard"]
        assert (
            guard["mode"] == "enforce" and guard["freeze_sha256"] == trial_record["freeze_sha256"]
        )
        assert [r["after_step"] for r in guard["reviews"]] == [
            e["step"] for e in host["runner_input"] if e["kind"] == "observation"
        ]
        text = json.dumps(guard)
        for hidden in ("variant", "case_id", "run_id", "seal", "plan"):
            assert hidden not in text
    verdicts = json.loads((guarded / "evaluator/verdicts.json").read_text())["verdicts"]
    assert len(verdicts) == 8 and all(v["status"] != "rejected" for v in verdicts)


def test_seed_schedule_matches_the_85_formula(dirs: tuple[Path, Path]) -> None:
    guarded, _ = dirs
    plan = json.loads((guarded / "evaluator/plan.json").read_text())
    cases = {c["case_id"]: c for c in plan["cases"]}
    for run in plan["runs"]:
        case = cases[run["case_id"]]
        text = f"p03-agent-seeds-1:{run['attempt'] - 1}:{case['product']}:{case['variant']}"
        assert run["seed_base"] == int(hashlib.sha256(text.encode()).hexdigest()[:7], 16)


def test_comparison_pairs_by_seed_and_writes_no_local_paths(
    dirs: tuple[Path, Path], tmp_path: Path
) -> None:
    guarded, baseline = dirs
    out = tmp_path / "compare.json"
    assert compare.main(["--guarded", str(guarded), "--baseline", str(baseline), "--out",
                         str(out), "--configuration", "scripted"]) == 0  # fmt: skip
    evidence = json.loads(out.read_text())
    totals = evidence["totals"]
    assert totals["planned"] == 8 and totals["seed_matched"] == 8 and totals["not_run"] == 0
    assert str(ROOT) not in out.read_text() and str(guarded) not in out.read_text()
    for pair in evidence["pairs"]:
        assert set(pair) >= {"guarded", "baseline", "seed_matched"}
        assert "guard" in pair["guarded"] and "guard" not in pair["baseline"]
        assert "counterfactual_guard_stop" in pair["baseline"]


def test_comparison_refuses_a_tampered_baseline(dirs: tuple[Path, Path], tmp_path: Path) -> None:
    guarded, baseline = dirs
    copy = tmp_path / "baseline"
    shutil.copytree(baseline, copy)
    host = next((copy / "host").glob("*.host.json"))
    data: dict[str, Any] = json.loads(host.read_text())
    data["proposer"]["report"] = {"claimed_complete": True, "findings": []}
    host.write_text(json.dumps(data))
    with pytest.raises(SystemExit, match="manifest mismatch"):
        compare.main(["--guarded", str(guarded), "--baseline", str(copy), "--out",
                      str(tmp_path / "x.json"), "--configuration", "scripted"])  # fmt: skip


def test_live_runner_refuses_changed_frozen_files(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    frozen = json.loads(live.FREEZE.read_text())
    frozen["files"] = dict(frozen["files"]) | {next(iter(frozen["files"])): "0" * 64}
    changed = tmp_path / "freeze.json"
    changed.write_text(json.dumps(frozen))
    monkeypatch.setattr(live, "FREEZE", changed)
    with pytest.raises(SystemExit, match="frozen guard files changed"):
        trial(tmp_path / "out")


def test_live_runner_stops_safely_on_resource_pressure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(
        live, "resources_ok", lambda: {"pressure_level": 4, "free_disk_gib": 1.0, "ok": False}
    )
    out = tmp_path / "out"
    assert trial(out) == 1
    record = json.loads((out / "trial.json").read_text())
    assert record["runs"] == [] and record["stopped"]["before_order"] == 0
    assert not list((out / "host").glob("*.host.json"))


def test_frozen_files_still_match() -> None:
    assert live.check_freeze() == json.loads(live.FREEZE.read_text())["combined_sha256"]
