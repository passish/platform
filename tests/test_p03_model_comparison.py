"""Offline #91 checks: memory parsing, the pre-load gate, stop rules, watchdog and matching.

No model, browser or system counter is used. Samples are constructed, the watchdog gets a
scripted sampler, and the matched comparison runs on the committed 9B evidence and
tampered copies of it.
"""

import copy
import hashlib
import importlib
import io
import json
import os
import signal
import struct
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any, override

import pytest

ROOT = Path(__file__).resolve().parents[1]
EXPERIMENT = ROOT / "experiments/p03-model-comparison"
sys.path.insert(0, str(EXPERIMENT))

memory: ModuleType = importlib.import_module("p03compare.memory")
stage0: ModuleType = importlib.import_module("p03compare.stage0")
session: ModuleType = importlib.import_module("p03compare.session")
compare: ModuleType = importlib.import_module("p03compare.compare")

THRESHOLDS = memory.load_thresholds(EXPERIMENT / "thresholds.json")
EVIDENCE_9B = json.loads(
    (ROOT / "experiments/p03-agent/evidence/paired-instructions-20261216.json").read_text()
)
PAGE = 16384
PAGES_PER_GIB = 2**30 // PAGE

VM_STAT = """Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                                     9751.
Pages active:                                 266710.
Pages inactive:                               264838.
Pages speculative:                              1499.
Pages throttled:                                   0.
Pages wired down:                             633237.
Pages purgeable:                                3221.
Pages occupied by compressor:                 347638.
"""


def sample(  # noqa: PLR0913 - one field per stop rule
    t: float = 0.0,
    level: int = 1,
    reclaimable_gib: float = 20.0,
    swap_mib: float = 1000.0,
    disk: float = 60.0,
    foreign: tuple[str, ...] = (),
) -> Any:
    return memory.Sample(
        t=t,
        pressure_level=level,
        page_size=PAGE,
        free=int(reclaimable_gib * PAGES_PER_GIB),
        inactive=0,
        speculative=0,
        purgeable=0,
        wired=0,
        compressor=0,
        swap_used_mib=swap_mib,
        disk_free_gib=disk,
        foreign_inference=foreign,
    )


# Parsing --------------------------------------------------------------------------------


def test_vm_stat_parsing_and_reclaimable() -> None:
    vm = memory.parse_vm_stat(VM_STAT)
    assert vm["page_size"] == PAGE and vm["wired"] == 633237 and vm["compressor"] == 347638
    s = memory.Sample(t=0, pressure_level=1, swap_used_mib=0, disk_free_gib=60, **vm)
    assert s.reclaimable_gib == pytest.approx((9751 + 264838 + 1499 + 3221) * PAGE / 2**30)
    with pytest.raises(ValueError, match="missing"):
        memory.parse_vm_stat(VM_STAT.replace("Pages wired down", "Pages wired"))
    with pytest.raises(ValueError, match="page size"):
        memory.parse_vm_stat("Pages free: 1.")


def test_swap_and_top_parsing() -> None:
    assert memory.parse_swap_used_mib("total = 7168.00M  used = 5712.12M  free = 1.0M") == 5712.12
    assert memory.parse_swap_used_mib("total = 8.00G  used = 2.50G  free = 5.5G") == 2560.0
    with pytest.raises(ValueError):
        memory.parse_swap_used_mib("unknown")
    top = "Processes: 600 total\nPID    MEM\n97261  6340M+\n99863  208K\n5  1G-\nx  9M\n7  ??\n"
    assert memory.parse_top(top) == {97261: 6340.0, 99863: 208 / 1024, 5: 1024.0}


def test_foreign_inference_excludes_own_small_and_unrelated() -> None:
    footprints = {1: 6000.0, 2: 6000.0, 3: 200.0, 4: 9000.0, 5: 2000.0}
    commands = {
        1: "python -m mlx_lm server --model x",
        2: "python -m mlx_lm server --model y",
        3: "omlx-server",
        4: "firefox",
        5: "ollama runner --model z",
    }
    found = memory.foreign_inference(footprints, commands, own={1}, threshold_mib=1024)
    assert found == ("2:6000MiB", "5:2000MiB")


def test_public_sample_carries_no_process_details() -> None:
    public = sample(foreign=("123:6000MiB",)).public()
    assert public["foreign_inference"] == 1
    assert "123" not in json.dumps(public)


# Pre-load gate ----------------------------------------------------------------------------


def test_thresholds_are_the_committed_pre_registered_values(tmp_path: Path) -> None:
    assert THRESHOLDS["preload"]["reclaimable_headroom_gib"] == 2.0
    assert THRESHOLDS["monitor"]["min_disk_free_gib"] >= 20.0
    other = tmp_path / "t.json"
    other.write_text(json.dumps(THRESHOLDS | {"schema": "other"}))
    with pytest.raises(ValueError, match="schema"):
        memory.load_thresholds(other)


@pytest.mark.parametrize(
    ("changes", "failure"),
    [
        ({}, None),
        ({"level": 2}, "pressure_level:2"),
        ({"reclaimable_gib": 17.0}, "reclaimable:"),
        ({"disk": 20.5}, "disk:"),
        ({"foreign": ("9:6000MiB",)}, "foreign_inference:1"),
    ],
)
def test_preload_gate(changes: dict[str, Any], failure: str | None) -> None:
    failures = memory.preload_gate(sample(**changes), 15.35, 17.76, THRESHOLDS)
    if failure is None:
        assert failures == []
    else:
        assert len(failures) == 1 and failures[0].startswith(failure)


def test_preload_gate_refuses_weights_near_working_set() -> None:
    failures = memory.preload_gate(sample(reclaimable_gib=30), 16.5, 17.76, THRESHOLDS)
    assert failures == ["working_set:16.50>15.98GiB"]


# Stop rules -----------------------------------------------------------------------------


def feed(samples: list[Any], baseline: Any = None) -> list[str | None]:
    monitor = memory.Monitor(baseline or sample(), THRESHOLDS)
    return [monitor.feed(s) for s in samples]


def test_monitor_quiet_host_never_stops() -> None:
    assert feed([sample(t=i * 2.0) for i in range(100)]) == [None] * 100


def test_monitor_critical_pressure_stops_at_once_and_stays_stopped() -> None:
    assert feed([sample(t=0), sample(t=2, level=4), sample(t=4)]) == [
        None,
        "pressure_critical",
        "pressure_critical",
    ]


def test_monitor_warn_must_be_sustained() -> None:
    brief = [sample(t=t, level=2) for t in (0, 10, 20)] + [sample(t=22), sample(t=40, level=2)]
    assert feed(brief) == [None] * 5
    sustained = [sample(t=t, level=2) for t in (0, 10, 20, 30)]
    assert feed(sustained)[-1] == "pressure_sustained"
    assert feed(sustained)[:3] == [None] * 3


def test_monitor_swap_growth_disk_and_overlap() -> None:
    assert feed([sample(swap_mib=1000 + 2047)]) == [None]
    assert feed([sample(swap_mib=1000 + 2048)]) == ["swap_growth"]
    assert feed([sample(disk=19.9)]) == ["disk_floor"]
    assert feed([sample(foreign=("9:6000MiB",))]) == ["overlapping_inference"]


def test_monitor_starvation_must_be_sustained() -> None:
    low = [sample(t=t, reclaimable_gib=0.25) for t in (0, 10, 20, 30)]
    assert feed(low) == [None, None, None, "starvation"]
    recovered = [*low[:3], sample(t=25), sample(t=40, reclaimable_gib=0.25)]
    assert feed(recovered) == [None] * 5


# Watchdog --------------------------------------------------------------------------------


def test_watchdog_terminates_registered_groups_on_stop() -> None:
    levels = iter([1, 1, 4])

    def sampler(own: set[int], threshold: float) -> Any:
        del threshold
        assert own == {child.pid}
        return sample(t=time.time(), level=next(levels, 4))

    thresholds = copy.deepcopy(THRESHOLDS)
    thresholds["monitor"]["interval_s"] = 0.05
    child = subprocess.Popen(  # noqa: S603
        [sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True
    )
    log = io.StringIO()
    dog = session.Watchdog(thresholds, log, sampler=lambda own, t: sample(t=time.time()))
    dog.sampler = sampler
    dog.register(child, own=True)
    dog.start()
    try:
        assert child.wait(timeout=10) != 0
    finally:
        dog.done.set()
        dog.join(timeout=5)
        if child.poll() is None:
            child.kill()
    summary = dog.summary()
    assert summary["stop_reason"] == "pressure_critical"
    assert summary["peak_pressure_level"] == 4
    assert all(json.loads(line)["stage"] == "gate" for line in log.getvalue().splitlines())


def test_watchdog_quiet_run_kills_nothing() -> None:
    thresholds = copy.deepcopy(THRESHOLDS)
    thresholds["monitor"]["interval_s"] = 0.02
    child = subprocess.Popen(  # noqa: S603
        [sys.executable, "-c", "import time; time.sleep(0.5)"], start_new_session=True
    )
    dog = session.Watchdog(thresholds, io.StringIO(), sampler=lambda own, t: sample(t=time.time()))
    dog.register(child, own=False)
    dog.start()
    assert child.wait(timeout=10) == 0
    dog.done.set()
    dog.join(timeout=5)
    assert dog.summary()["stop_reason"] is None and dog.samples > 0


# Serving and trial arguments --------------------------------------------------------------


def test_server_and_trial_arguments_match_the_9b_trial() -> None:
    argv = session.server_argv("/venv/bin/python", Path("/models/m"), 5000)
    assert argv[:2] == ["/usr/bin/sandbox-exec", "-p"]
    assert "(deny network*)" in argv[2] and "localhost:5000" in argv[2]
    assert argv[3:9] == ["/venv/bin/python", "-I", "-m", "mlx_lm", "server", "--model"]
    flags = argv[argv.index("--port") + 2 :]
    assert flags == [
        "--max-tokens",
        "512",
        "--chat-template-args",
        '{"enable_thinking":false}',
        "--prompt-cache-size",
        "1",
        "--allowed-origins",
        "http://127.0.0.1",
    ]
    assert argv[argv.index("--host") + 1] == "127.0.0.1"
    trial = EVIDENCE_9B["trial"]
    configs = [a for a in session.TRIAL_ARGS if a.startswith("configs/")]
    assert [Path(c).stem for c in configs] == [c["id"] for c in trial["configurations"]]
    assert session.TRIAL_ARGS[session.TRIAL_ARGS.index("--repeats") + 1] == str(trial["repeats"])
    assert trial["environment"]["driver"] == "playwright"
    assert trial["bounds"] == {"max_actions": 30, "max_elapsed_ms": 120000, "timeout_ms": 5000}


# Stage 0 metadata --------------------------------------------------------------------------


def write_safetensors(path: Path, tensors: dict[str, int]) -> None:
    header: dict[str, Any] = {"__metadata__": {"format": "mlx"}}
    offset = 0
    for name, size in tensors.items():
        header[name] = {"dtype": "U8", "shape": [size], "data_offsets": [offset, offset + size]}
        offset += size
    raw = json.dumps(header).encode()
    path.write_bytes(struct.pack("<Q", len(raw)) + raw + b"\0" * offset)


def test_stage0_reads_headers_and_metadata_without_writing(tmp_path: Path) -> None:
    write_safetensors(
        tmp_path / "model-1.safetensors",
        {"language_model.model.a": 3 * 2**20, "vision_tower.b": 2**20},
    )
    config = {
        "model_type": "qwen3_5_moe",
        "architectures": ["X"],
        "quantization": {
            "bits": 3,
            "group_size": 64,
            "mode": "affine",
            "layer.a": {"bits": 8, "group_size": 64},
            "layer.b": {"bits": 6, "group_size": 64},
            "layer.c": {"bits": 8, "group_size": 64},
        },
        "text_config": {
            "num_hidden_layers": 4,
            "num_experts": 256,
            "num_experts_per_tok": 8,
            "layer_types": ["linear_attention", "full_attention"],
        },
    }
    (tmp_path / "config.json").write_text(json.dumps(config))
    before = {p.name: p.stat().st_mtime_ns for p in tmp_path.iterdir()}
    described = stage0.describe(tmp_path, digests=True)
    assert {p.name: p.stat().st_mtime_ns for p in tmp_path.iterdir()} == before
    assert described["weights"]["vision_gib"] == pytest.approx(1 / 1024, abs=1e-3)
    assert described["weights"]["text_gib"] == pytest.approx(3 / 1024, abs=1e-3)
    assert described["quantization"]["per_layer_overrides"] == {"6bit": 1, "8bit": 2}
    assert described["architecture"]["mixture_of_experts"] is True
    assert described["license_or_card_present"] is False
    assert set(described["sha256"]) == {"config.json", "model-1.safetensors"}


# Matched comparison ----------------------------------------------------------------------


def test_identical_evidence_matches_all_runs_with_identical_cells() -> None:
    result = compare.compare(EVIDENCE_9B, copy.deepcopy(EVIDENCE_9B))
    assert result["incompatibilities"] == [] and result["source_differences"] == []
    assert result["matched_runs"] == 72
    for config, entry in result["per_configuration"].items():
        assert entry["identical_cells"] == 24, config
        assert entry["reference"] == entry["candidate"]


def test_cells_reproduce_the_9b_page_notation() -> None:
    cells = {
        (c["configuration"], c["product"], c["variant"], c["attempt"]): c["reference"]
        for c in compare.compare(EVIDENCE_9B, EVIDENCE_9B)["cells"]
    }
    assert cells["scripted", "shop", "defect", 1] == "C fin matched"
    assert cells["scripted", "booking", "ambiguous", 2] == "I fin flagged"
    assert cells["pydantic-ai-a", "booking", "ambiguous", 1] == "I rej unresolved"
    assert cells["pydantic-ai-b", "booking", "clean", 3] == "C fin"


def test_9b_measures_match_the_published_totals() -> None:
    per = compare.compare(EVIDENCE_9B, EVIDENCE_9B)["per_configuration"]
    a, b = per["pydantic-ai-a"]["reference"], per["pydantic-ai-b"]["reference"]
    assert (a["target_complete"], a["claim_mismatches"], a["reports_missing"]) == (21, 15, 15)
    assert (b["target_complete"], b["claim_mismatches"], b["reports_missing"]) == (21, 5, 5)
    assert a["runs_mutating_under_ambiguity"] == b["runs_mutating_under_ambiguity"] == 3
    assert a["counts"]["unmatched_findings"] == 2 and b["counts"]["unsupported_findings"] == 2
    assert per["scripted"]["reference"]["detection"]["visible_defects_matched"] == 6


@pytest.mark.parametrize(
    ("tamper", "problem"),
    [
        (lambda e: e["trial"]["configurations"][1].update(sha256="0" * 64), "configuration:"),
        (
            lambda e: e["trial"]["configurations"][2]["model"].update(temperature=0.2),
            "configuration:pydantic-ai-b",
        ),
        (lambda e: e["bridge"].update(key_sha256="0" * 64), "bridge:key_sha256"),
        (lambda e: e["trial"].update(repeats=2), "trial:repeats"),
        (lambda e: e["trial"]["bounds"].update(timeout_ms=1), "trial:bounds"),
        (lambda e: e["trial"]["environment"].update(sandbox=False), "environment:sandbox"),
        (lambda e: e["runs"].append(copy.deepcopy(e["runs"][0])), "runs:duplicate_keys"),
    ],
)
def test_incompatible_trials_are_refused(tamper: Any, problem: str) -> None:
    candidate = copy.deepcopy(EVIDENCE_9B)
    tamper(candidate)
    result = compare.compare(EVIDENCE_9B, candidate)
    assert result.get("refused") is True
    assert any(p.startswith(problem) for p in result["incompatibilities"])
    assert "per_configuration" not in result and "cells" not in result


def test_model_base_url_and_source_digests_are_not_refusals() -> None:
    candidate = copy.deepcopy(EVIDENCE_9B)
    for c in candidate["trial"]["configurations"]:
        if c.get("model"):
            c["model"]["base_url"] = "http://127.0.0.1:1/v1"
    candidate["trial"]["source"]["experiment_sha256"] = "0" * 64
    result = compare.compare(EVIDENCE_9B, candidate)
    assert result["incompatibilities"] == []
    assert result["source_differences"] == ["source:experiment_sha256"]


def test_missing_runs_are_listed_not_compared() -> None:
    candidate = copy.deepcopy(EVIDENCE_9B)
    dropped = candidate["runs"].pop(5)
    result = compare.compare(EVIDENCE_9B, candidate)
    assert result["matched_runs"] == 71
    assert result["unmatched"]["reference_only"] == [list(compare.key(dropped))]
    entry = result["per_configuration"][dropped["configuration"]]
    assert entry["reference"]["runs"] == entry["candidate"]["runs"] == 23


def test_changed_outcomes_are_counted_per_measure_not_combined() -> None:
    candidate = copy.deepcopy(EVIDENCE_9B)
    for run in candidate["runs"]:
        if run["configuration"] == "pydantic-ai-b" and run["variant"] == "defect":
            if run["product"] == "shop":
                run["counts"] = {**run["counts"], "matched_defects": 1, "missed_defects": 0}
    result = compare.compare(EVIDENCE_9B, candidate)
    b = result["per_configuration"]["pydantic-ai-b"]
    assert b["reference"]["detection"]["visible_defects_matched"] == 0
    assert b["candidate"]["detection"]["visible_defects_matched"] == 3
    assert b["identical_cells"] == 21
    assert "score" not in json.dumps(result)


def test_timeout_reclassification_keeps_the_recorded_stop(tmp_path: Path) -> None:
    runs = [r for r in EVIDENCE_9B["runs"] if r["proposer_stop"] == "invalid_output"][:2]
    for run, latency in zip(runs, (60_006, 59_999), strict=True):
        record = {"run_id": run["run_id"], "proposer": {"requests": [{"latency_ms": latency}]}}
        (tmp_path / f"{run['run_id']}.host.json").write_text(json.dumps(record))
    latencies = compare.max_latency(tmp_path)
    assert latencies == {runs[0]["run_id"]: 60_006, runs[1]["run_id"]: 59_999}
    evidence = compare.with_latency(EVIDENCE_9B, latencies)
    by_id = {r["run_id"]: r for r in evidence["runs"]}
    assert by_id[runs[0]["run_id"]]["proposer_stop_reclassified"] == "inference_timeout"
    assert by_id[runs[1]["run_id"]]["proposer_stop_reclassified"] == "invalid_output"
    assert by_id[runs[0]["run_id"]]["proposer_stop"] == "invalid_output"
    assert compare.with_latency(EVIDENCE_9B, None) is EVIDENCE_9B


def test_session_refuses_at_the_gate_without_starting_anything(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(memory, "sample", lambda own, t: sample(foreign=("9:6000MiB",)))

    def no_process(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("no process may start when the gate refuses")

    monkeypatch.setattr(session.subprocess, "Popen", no_process)
    code = session.main(
        [
            "--private",
            str(tmp_path),
            "--model-dir",
            str(tmp_path / "model"),
            "--serve-python",
            "python",
            "--agent-python",
            "python",
            "--browsers",
            str(tmp_path / "browsers"),
            "--thresholds",
            str(EXPERIMENT / "thresholds.json"),
            "--weights-gib",
            "15.35",
            "--working-set-gib",
            "17.76",
        ]
    )
    record = json.loads((tmp_path / "session/session.json").read_text())
    assert code == 2
    assert record["stages"] == [{"stage": "gate", "status": "refused"}]
    assert record["gate_failures"] == ["foreign_inference:1"]
    assert record["guard"]["samples"] == 0 and "server" not in record
    assert "9:6000MiB" not in json.dumps(record)


def test_committed_preflight_used_the_committed_thresholds_and_ran_nothing() -> None:
    evidence = json.loads((EXPERIMENT / "evidence/preflight-20261216.json").read_text())
    digest = hashlib.sha256((EXPERIMENT / "thresholds.json").read_bytes()).hexdigest()
    assert evidence["stage0"]["thresholds_sha256"] == digest
    assert evidence["model_runs"] == evidence["matched_pairs"] == 0
    for gate in evidence["gate_sessions"]:
        assert gate["thresholds_sha256"] == digest
        assert gate["stages"] == [{"stage": "gate", "status": "refused"}]
        b = gate["baseline"]
        recomputed = memory.preload_gate(
            sample(
                level=b["pressure_level"],
                reclaimable_gib=b["reclaimable_gib"],
                disk=b["disk_free_gib"],
                foreign=("x",) * b["foreign_inference"],
            ),
            evidence["stage0"]["model"]["weights"]["text_gib"],
            evidence["stage0"]["projection"]["recommended_working_set_gib"],
            THRESHOLDS,
        )
        assert [f.split(":")[0] for f in recomputed] == [
            f.split(":")[0] for f in gate["gate_failures"]
        ]


# Watchdog failure, race and teardown regressions ------------------------------------------

SLEEP = "import time; time.sleep(60)"
STRAGGLER = (
    "import subprocess, sys; subprocess.Popen([sys.executable, '-c', 'import time; "
    "time.sleep(60)']); sys.exit(0)"
)


def quiet(own: set[int], threshold: float) -> Any:
    del own, threshold
    return sample(t=time.time())


def fast(thresholds: dict[str, Any] = THRESHOLDS) -> dict[str, Any]:
    out = copy.deepcopy(thresholds)
    out["monitor"]["interval_s"] = 0.02
    out["settle_s"] = 0.0
    return out


def spawn(code: str = SLEEP) -> subprocess.Popen[bytes]:
    return subprocess.Popen([sys.executable, "-c", code], start_new_session=True)  # noqa: S603


def group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def wait_until(predicate: Callable[[], bool], timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


@pytest.mark.parametrize("failing", ["sampler", "log"])
def test_monitor_failure_after_baseline_is_a_recorded_stop(failing: str) -> None:
    calls = iter(range(1000))

    class FailingLog(io.StringIO):
        @override
        def write(self, text: str) -> int:
            if failing == "log" and next(calls) >= 1:
                raise OSError("disk full")
            return super().write(text)

    def sampler(own: set[int], threshold: float) -> Any:
        if failing == "sampler" and next(calls) >= 1:
            raise OSError("vm_stat unavailable")
        return quiet(own, threshold)

    dog = session.Watchdog(fast(), FailingLog(), sampler=sampler)
    child = spawn()
    dog.register(child, own=True)
    dog.set_stage("trial")
    dog.start()
    try:
        assert dog.wait(child, 10) != 0  # Terminated by the guard, then reaped.
    finally:
        dog.done.set()
        dog.join(timeout=5)
    summary = dog.summary()
    assert (summary["stop_reason"], summary["stop_stage"]) == ("monitor_failure", "trial")
    assert summary["monitor_failure"] == "OSError"
    assert dog.stopped.is_set() and not dog.is_alive() and dog.processes == {}


def test_stop_racing_registration_terminates_the_new_process() -> None:
    dog = session.Watchdog(fast(), io.StringIO(), sampler=quiet)
    dog.trip("pressure_critical")
    child = spawn()
    assert dog.register(child, own=False) is False
    assert dog.wait(child, 10) != 0
    assert not group_alive(child.pid) and dog.processes == {}


def test_a_stop_between_stages_prevents_the_next_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dog = session.Watchdog(fast(), io.StringIO(), sampler=quiet)
    env = {"PATH": "/usr/bin:/bin"}
    first = session.run_stage(
        dog, "preflight", [sys.executable, "-c", "pass"], env, tmp_path / "a", 10
    )
    assert first["status"] == "ok"
    dog.trip("swap_growth")  # Between stages: recorded against the finished stage.
    started: list[Any] = []
    monkeypatch.setattr(session.subprocess, "Popen", lambda *a, **k: started.append(a))
    second = session.run_stage(
        dog, "trial", [sys.executable, "-c", "pass"], env, tmp_path / "b", 10
    )
    assert second["status"] == "guard_stop:swap_growth" and started == []
    assert dog.stop_stage == "preflight"


def test_a_stop_during_a_stage_fails_it_even_when_it_exits_zero(tmp_path: Path) -> None:
    dog = session.Watchdog(fast(), io.StringIO(), sampler=quiet)
    trap = (
        "import signal, sys, time; "
        "signal.signal(signal.SIGTERM, lambda *a: sys.exit(0)); time.sleep(60)"
    )
    timer = threading.Timer(0.3, dog.trip, args=("pressure_sustained",))
    timer.start()
    result = session.run_stage(
        dog, "trial", [sys.executable, "-c", trap], {"PATH": "/usr/bin:/bin"}, tmp_path / "l", 10
    )
    timer.join()
    assert result["status"] == "guard_stop:pressure_sustained"
    assert dog.stop_stage == "trial" and dog.processes == {}


def test_exit_kills_stragglers_unregisters_and_sends_no_stale_signal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dog = session.Watchdog(fast(), io.StringIO(), sampler=quiet)
    leader = spawn(STRAGGLER)
    dog.register(leader, own=True)
    assert dog.wait(leader, 10) == 0
    assert wait_until(lambda: not group_alive(leader.pid))  # The straggler was killed.
    assert dog.processes == {} and dog.own == set()
    signals: list[tuple[int, int]] = []
    monkeypatch.setattr(session.os, "killpg", lambda pid, sig: signals.append((pid, sig)))
    dog.trip("pressure_critical")
    assert signals == []


def test_timeout_terminates_and_reaps_the_stage_group(tmp_path: Path) -> None:
    dog = session.Watchdog(fast(), io.StringIO(), sampler=quiet)
    code = STRAGGLER.replace("sys.exit(0)", "__import__('time').sleep(60)")
    result = session.run_stage(
        dog, "trial", [sys.executable, "-c", code], {"PATH": "/usr/bin:/bin"}, tmp_path / "l", 0.5
    )
    assert result["status"] == "timeout" and dog.processes == {}
    assert dog.reason is None


def test_terminate_escalates_to_kill_after_the_grace_period() -> None:
    dog = session.Watchdog(fast(), io.StringIO(), sampler=quiet)
    stubborn = spawn(
        "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"
    )
    dog.register(stubborn, own=False)
    time.sleep(0.3)  # Let it install the handler.
    assert dog.terminate(stubborn, 0.3) == -signal.SIGKILL
    assert not group_alive(stubborn.pid) and dog.processes == {}


def session_args(tmp_path: Path, thresholds: Path) -> list[str]:
    return [
        "--private", str(tmp_path / "private"), "--model-dir", str(tmp_path / "model"),
        "--serve-python", sys.executable, "--agent-python", sys.executable,
        "--browsers", str(tmp_path / "browsers"), "--thresholds", str(thresholds),
        "--weights-gib", "15.35", "--working-set-gib", "17.76",
    ]  # fmt: skip


def test_baseline_failure_records_a_stop_and_starts_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(own: set[int], threshold: float) -> Any:
        raise OSError("sysctl unavailable")

    monkeypatch.setattr(memory, "sample", broken)
    monkeypatch.setattr(session.subprocess, "Popen", lambda *a, **k: pytest.fail("started"))
    code = session.main(session_args(tmp_path, EXPERIMENT / "thresholds.json"))
    record = json.loads((tmp_path / "private/session/session.json").read_text())
    assert code == 5 and record["verdict"] == "stopped"
    assert record["stages"] == [{"stage": "gate", "status": "monitor_failure"}]
    assert record["guard"] == {"stop_reason": "monitor_failure", "monitor_failure": "OSError"}


@pytest.mark.parametrize("when", ["after_last_stage", "monitor_failure_during_load"])
def test_a_late_stop_or_monitor_failure_is_never_a_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, when: str
) -> None:
    thresholds = tmp_path / "thresholds.json"
    thresholds.write_text(json.dumps(fast()))
    calls = iter(range(1000))

    def sampler(own: set[int], threshold: float) -> Any:
        if when == "monitor_failure_during_load" and next(calls) >= 1:
            raise OSError("top failed")
        return quiet(own, threshold)

    monkeypatch.setattr(memory, "sample", sampler)
    monkeypatch.setattr(session, "server_argv", lambda *a: [sys.executable, "-c", SLEEP])

    def staged(args: Any, dog: Any, record: Any, server: Any, port: int, out: Path) -> int:
        del args, port, out
        if when == "after_last_stage":
            record["stages"].append({"stage": "summary", "status": "ok"})
            dog.trip("pressure_critical")  # After every stage reported ok.
            return 0
        assert dog.stopped.wait(10)
        assert dog.wait(server, 10) != 0  # The guard terminated the server.
        record["stages"].append({"stage": "load", "status": f"guard_stop:{dog.reason}"})
        return 3

    monkeypatch.setattr(session, "staged", staged)
    code = session.main(session_args(tmp_path, thresholds))
    record = json.loads((tmp_path / "private/session/session.json").read_text())
    assert code != 0 and record["verdict"] == "stopped"
    expected = "pressure_critical" if when == "after_last_stage" else "monitor_failure"
    assert record["guard"]["stop_reason"] == expected
    assert record["server"]["exit"] is not None
