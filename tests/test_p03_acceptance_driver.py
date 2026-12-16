"""#86 acceptance driver: gates, execution boundary, process separation, model-free controls.

Offline except for loopback HTTP. The candidate is the frozen ``scripted`` strategy, so no
model is called. The HTTP driver stands in for the browser. The case set is the public
example from ``test_p03_acceptance`` relabelled as a synthetic control. The withheld set
is never read here.
"""

import copy
import importlib
import json
import os
import shutil
import signal
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
EXPERIMENT = ROOT / "experiments/p03-acceptance"
sys.path.insert(0, str(EXPERIMENT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

driver: ModuleType = importlib.import_module("p03acceptance.driver")
boundary: ModuleType = importlib.import_module("p03acceptance.boundary")
audit: ModuleType = importlib.import_module("p03acceptance.audit")
cases: ModuleType = importlib.import_module("p03acceptance.cases")
examples: ModuleType = importlib.import_module("test_p03_acceptance")

SCRIPTED = ROOT / "experiments/p03-agent/configs/scripted.json"
MODEL_B = ROOT / "experiments/p03-agent/configs/pydantic-ai-b.json"
SANDBOX = boundary.SANDBOX_EXEC.exists()
GIB = 2**30
needs_sandbox = pytest.mark.skipif(not SANDBOX, reason="sandbox-exec is not available")


@pytest.fixture
def store() -> Iterator[Path]:
    """A disposable owner-only store and run parent, outside the repository."""
    root = Path(tempfile.mkdtemp(prefix="p03-acceptance-control-"))
    os.chmod(root, 0o700)
    (root / "set").mkdir(mode=0o700)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def control_doc(**changes: Any) -> dict[str, Any]:
    doc = examples.example_doc()
    doc["provenance"] = "synthetic-control"
    doc["nonce"] = "ab" * 32
    doc["review"] = {"state": "control", "generator": "test", "reviewer": None}
    return doc | changes


def write(store: Path, doc: dict[str, Any]) -> Path:
    path = store / "set" / "cases.json"
    path.write_text(json.dumps(doc))
    return path


def reading(**changes: Any) -> dict[str, Any]:  # noqa: ANN401
    """A monitor reading for a quiet host; tests never depend on the real host state."""
    base = {
        "time_unix": 0,
        "pressure_level": 1,
        "disk_free_bytes": {"/": 100 * GIB},
        "processes_listed": 10,
        "foreign_workloads": [],
        "load_average_1m": 1.0,
    }
    return base | changes


def request(store: Path, doc: dict[str, Any], **changes: Any) -> Any:  # noqa: ANN401
    path = write(store, doc)
    values = {
        "mode": "control",
        "cases": path,
        "sha256": cases.digest(doc),
        "run_dir": store / "run",
        "configs": [SCRIPTED],
        "repeats": 1,
        "monitor_read": reading,
    }
    return driver.Request(**(values | changes))


# Host-side gates ----------------------------------------------------------------------------


def manifest_digest() -> str:
    digest = json.loads(driver.MANIFEST.read_text())["manifest_sha256"]
    assert isinstance(digest, str)
    return digest


def approved_commitment(sha: str) -> dict[str, Any]:
    return {
        "cases": 10,
        "case_set_sha256": sha,
        "state": "approved by test",
        "executed": False,
        "frozen_manifest_sha256": manifest_digest(),
    }


def scripted_approval(sha: str, **changes: Any) -> dict[str, Any]:  # noqa: ANN401
    approval = {
        "schema": driver.APPROVAL_SCHEMA,
        "case_set_sha256": sha,
        "frozen_manifest_sha256": manifest_digest(),
        "strategies": ["scripted"],
        "drivers": ["http"],
        "runs": [
            {
                "id": "t",
                "configurations": ["scripted"],
                "repeats": 1,
                "max_runs": 10,
                "inference": False,
            }
        ],
    }
    return approval | changes


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"mode": "acceptance"}, "execution_not_approved"),
        ({"mode": "acceptance", "commitment": {"state": "proposed"}}, "commitment_not_approved"),
        ({"configs": [MODEL_B]}, "model_url_not_loopback"),
        ({"configs": [MODEL_B]}, "model_server_not_running"),
        ({"configs": [MODEL_B]}, "model_dir_missing"),
        (
            {"configs": [MODEL_B], "model_base_url": "http://192.0.2.1:9/v1"},
            "model_url_not_loopback",
        ),
        ({"model_base_url": "http://127.0.0.1:9/v1"}, "model_url_without_model_strategy"),
        ({"driver": "firefox"}, "driver_unknown"),
        ({"monitor_read": lambda: reading(pressure_level=2)}, "memory_pressure:2"),
        ({"monitor_read": lambda: reading(pressure_level=None)}, "monitor_unavailable:pressure"),
        (
            {"monitor_read": lambda: reading(disk_free_bytes={"/x": 20 * GIB - 1})},
            "disk_below_20_gib:x",
        ),
        ({"monitor_read": lambda: reading(pressure_level=True)}, "monitor_invalid:pressure"),
        (
            {"monitor_read": lambda: reading(disk_free_bytes={"/x": float("nan")})},
            "monitor_invalid:disk",
        ),
        ({"monitor_read": lambda: {}.__getitem__("x")}, "monitor_error:KeyError"),
        (
            {"monitor_read": lambda: reading(foreign_workloads=[{"kind": "inference_busy"}])},
            "conflicting_workload:inference_busy",
        ),
        ({"run_dir": ROOT / "experiments/p03-acceptance/run"}, "run_dir_inside_repository"),
    ],
)
def test_preflight_refuses_without_approval_or_outside_scope(
    store: Path, changes: dict[str, Any], problem: str
) -> None:
    req = request(store, control_doc(), **changes)
    assert problem in driver.preflight(req)
    assert not (store / "run").exists()


def test_acceptance_needs_an_approval_for_the_same_digest_strategies_and_driver(
    store: Path,
) -> None:
    doc = control_doc()
    sha = cases.digest(doc)
    approval = {
        "schema": driver.APPROVAL_SCHEMA,
        "case_set_sha256": "0" * 64,
        "strategies": ["scripted"],
        "drivers": [],
    }
    req = request(
        store,
        doc,
        mode="acceptance",
        commitment=approved_commitment(sha) | {"executed": True},
        approval=approval,
        ack_delays={"/checkout": 1.0},
    )
    problems = driver.preflight(req)
    for expected in (
        "commitment_already_executed",
        "approval_digest",
        "driver_not_approved",
        "ack_delays_are_control_only",
    ):
        assert expected in problems
    assert not (store / "run").exists()


def test_preflight_refuses_an_existing_run_dir_and_a_drifted_tree(
    store: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (store / "run").mkdir()
    monkeypatch.setattr(driver, "frozen_tree_problems", lambda commit: ["frozen_tree_changed:x"])
    problems = driver.preflight(request(store, control_doc()))
    assert {"run_dir_exists", "frozen_tree_changed:x"} <= set(problems)


def acceptance_request(store: Path, **changes: Any) -> Any:  # noqa: ANN401
    doc = control_doc()
    sha = cases.digest(doc)
    values = {
        "mode": "acceptance",
        "commitment": approved_commitment(sha),
        "approval": scripted_approval(sha),
        "approved_run": "t",
        "ledger": store / "ledger",
    }
    return request(store, doc, **(values | changes))


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"approved_run": "other"}, "run_not_approved"),
        ({"repeats": 2}, "run_repeats"),
        ({"configs": [SCRIPTED, MODEL_B]}, "run_configurations"),
        ({"ledger": None}, "ledger_missing"),
        ({"ledger": ROOT / "experiments/p03-acceptance/ledger"}, "ledger_inside_repository"),
    ],
)
def test_acceptance_runs_only_the_approved_run_once(
    store: Path, changes: dict[str, Any], problem: str
) -> None:
    assert problem in driver.preflight(acceptance_request(store, **changes))
    assert not (store / "run").exists()


def test_acceptance_refuses_a_rerun_a_cap_breach_and_another_freeze(store: Path) -> None:
    req = acceptance_request(store)
    entry = driver.ledger_entry(req)
    entry.parent.mkdir()
    entry.write_text("{}")
    assert "run_already_executed" in driver.preflight(req)
    sha = req.sha256
    capped = scripted_approval(sha, frozen_manifest_sha256="0" * 64)
    capped["runs"][0]["max_runs"] = 9  # 10 committed cases x 1 repeat x 1 configuration.
    problems = driver.preflight(acceptance_request(store, approval=capped))
    assert {"run_cap", "approval_manifest"} <= set(problems)


def test_the_committed_approval_covers_exactly_the_authorized_runs(store: Path) -> None:
    commitment = json.loads((EXPERIMENT / "commitments/reviewed-1.json").read_text())
    approval = json.loads((EXPERIMENT / "approvals/execution-1.json").read_text())
    manifest = json.loads(driver.MANIFEST.read_text())
    configs = ROOT / "experiments/p03-agent/configs"

    def problems(run: str, names: list[str], repeats: int = 3, drive: str = "playwright") -> Any:  # noqa: ANN401
        req = driver.Request(
            mode="acceptance",
            cases=store / "set/cases.json",
            sha256=commitment["case_set_sha256"],
            run_dir=store / "run",
            configs=[configs / f"{n}.json" for n in names],
            repeats=repeats,
            driver=drive,
            commitment=commitment,
            approval=approval,
            approved_run=run,
            ledger=store / "ledger",
        )
        strategies = {driver.trial.load_config(c)["strategy"] for c in req.configs}
        return driver.approval_problems(req, strategies, manifest)

    assert problems("paired-ab", ["pydantic-ai-a", "pydantic-ai-b"]) == []
    assert problems("scripted-reference", ["scripted"]) == []
    assert "run_configurations" in problems("paired-ab", ["pydantic-ai-b", "direct-b"])
    assert "run_repeats" in problems("paired-ab", ["pydantic-ai-a", "pydantic-ai-b"], 4)
    assert "driver_not_approved" in problems("scripted-reference", ["scripted"], drive="http")
    assert "run_inference" in problems("scripted-reference", ["pydantic-ai-a"])
    wrong = driver.Request(
        mode="acceptance",
        cases=store / "x",
        sha256="0" * 64,
        run_dir=store / "run",
        configs=[configs / "scripted.json"],
        commitment=commitment,
        approval=approval,
        approved_run="scripted-reference",
        ledger=store / "ledger",
    )
    assert {"commitment_digest", "approval_digest"} <= set(
        driver.approval_problems(wrong, {"scripted"}, manifest)
    )


def test_model_gates_need_loopback_a_live_server_and_the_85_weights(store: Path) -> None:
    weights = store / "weights"
    weights.mkdir()
    (weights / "config.json").write_text("{}")
    expected = driver.model_digests(weights)
    req = request(
        store,
        control_doc(),
        configs=[MODEL_B],
        model_base_url="http://127.0.0.1:9/v1",
        model_dir=weights,
        server_pid=os.getpid(),
    )
    assert driver.model_problems(req, expected) == []
    (weights / "extra.bin").write_bytes(b"x")
    assert driver.model_problems(req, expected) == ["model_files_differ_from_85"]
    gone = request(store, control_doc(), server_pid=2**22 + 7, model_dir=weights)
    assert "model_server_not_running" in driver.model_problems(gone, expected)


def test_the_browser_must_be_staged_outside_the_repository(
    store: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    req = request(store, control_doc(), driver="playwright")
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
    assert driver.driver_problems(req) == ["browser_not_staged"]
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(EXPERIMENT))
    assert driver.driver_problems(req) == ["browser_inside_repository"]
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(store))
    assert driver.driver_problems(req) == []


def test_the_monitor_flags_foreign_workloads_and_missing_readings() -> None:
    monitor: ModuleType = importlib.import_module("p03acceptance.monitor")
    listing = "\n".join(
        [
            "10 1 0.0 /bin/launchd-like",
            "20 1 55.0 omlx-server",  # Busy foreign inference.
            "21 1 0.1 ollama serve",  # Idle foreign inference is not a conflict.
            "30 1 1.0 /x/chrome-headless-shell --headless",  # Foreign browser.
            "40 1 80.0 /p/venv-serve/bin/python -m mlx_lm server",  # This run's server.
            "50 40 1.0 /p/chrome-headless-shell child",  # A child of this run's tree.
        ]
    )

    def tool(argv: list[str]) -> str | None:
        return "1\n" if "sysctl" in argv[0] else listing

    reading = monitor.snapshot([Path.home()], {40}, tool)
    kinds = sorted((w["kind"], w["pid"]) for w in reading["foreign_workloads"])
    assert kinds == [("browser", 30), ("inference_busy", 20)]
    assert monitor.problems(reading) == [
        "conflicting_workload:browser",
        "conflicting_workload:inference_busy",
    ]
    blind = monitor.snapshot([store_free := Path("/nonexistent-p03")], set(), lambda argv: None)
    assert {"monitor_unavailable:pressure", "monitor_unavailable:processes"} <= set(
        monitor.problems(blind)
    )
    assert "monitor_unavailable:disk" in monitor.problems(blind)
    del store_free


@needs_sandbox
def test_an_isolation_failure_prevents_execution(store: Path) -> None:
    """A read-permissive base profile is caught by the probe; nothing is staged or run."""
    req = request(store, control_doc())
    problems = driver.preflight(req, frozen_profile=lambda deny, port: "(version 1)(allow default)")
    assert {"isolation:read_file_0", "isolation:read_file_1", "isolation:list_dir_0"} <= set(
        problems
    )
    assert not (store / "run").exists()


@needs_sandbox
def test_frozen_profile_permits_writes_and_the_boundary_denies_them(store: Path) -> None:
    host = driver.host
    python, problems = boundary.candidate_python(ROOT)
    assert problems == []
    targets = {
        "read_files": [str(ROOT / "README.md")],
        "list_dirs": [str(store)],
        "write_dirs": [str(store)],
        "closed_port": 9,
    }
    frozen = host.sandbox_profile([ROOT, store], None)
    assert "isolation:write_dir_0" in boundary.probe(
        frozen, python, targets, ("write_own_workspace",)
    )
    layered = boundary.profile_factory(host.sandbox_profile, [ROOT, store])([ROOT, store], None)
    assert boundary.probe(layered, python, targets, ("write_own_workspace",)) == []
    assert layered.startswith(frozen)  # The frozen rules are kept unchanged.


@needs_sandbox
def test_the_boundary_denies_writes_outside_the_candidate_workspace(store: Path) -> None:
    """Default-deny writes: the interpreter prefix, HOME and the shared temporary root are
    unwritable even though none of them is named in the deny list."""
    host = driver.host
    python, problems = boundary.candidate_python(ROOT)
    assert problems == []
    others = [
        Path(sys.base_prefix).resolve(),
        Path.home(),
        Path(tempfile.gettempdir()).resolve(),
    ]
    targets = {
        "read_files": [str(ROOT / "README.md")],
        "list_dirs": [str(store)],
        "write_dirs": [str(p) for p in others],
        "closed_port": 9,
    }
    frozen = host.sandbox_profile([ROOT, store], None)
    assert boundary.probe(frozen, python, targets, ("write_own_workspace",)) != []
    layered = boundary.profile_factory(host.sandbox_profile, [])([ROOT, store], None)
    assert boundary.probe(layered, python, targets, ("write_own_workspace",)) == []
    # The default denial covers every workspace that does not carry the host's prefix.
    assert boundary.WORKSPACE_PREFIX == "p03-candidate-"


def test_the_target_process_starts_isolated_without_site_processing(
    store: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[list[str]] = []
    monkeypatch.setattr(driver.host, "LineProcess", lambda argv, *_: seen.append(argv))
    driver.FreshTargetProcess(sys.executable, store / "records", None)
    (argv,) = seen
    assert argv[1:3] == ["-I", "-S"]  # No .pth or sitecustomize code runs in the target.


# Evaluator-side gates (stager) -------------------------------------------------------


@needs_sandbox
@pytest.mark.parametrize(
    ("mode", "doc_changes", "problem"),
    [
        ("control", {"provenance": "withheld"}, "schema:provenance"),
        ("acceptance", {}, "schema:provenance"),
    ],
)
def test_stage_refuses_wrong_provenance_before_any_case(
    store: Path, mode: str, doc_changes: dict[str, Any], problem: str
) -> None:
    doc = control_doc(**doc_changes)
    sha = cases.digest(doc)
    approval = scripted_approval(sha)
    req = request(
        store,
        doc,
        mode=mode,
        commitment=approved_commitment(sha),
        approval=approval,
        approved_run="t",
        ledger=store / "ledger",
    )
    result = driver.run(req)
    assert result["executed"] is False and problem in result["problems"]
    assert not (store / "run").exists()


@needs_sandbox
def test_stage_refuses_an_unapproved_withheld_set_and_a_store_in_tmp(store: Path) -> None:
    doc = control_doc(provenance="withheld")
    sha = cases.digest(doc)
    approval = scripted_approval(sha)
    req = request(
        store,
        doc,
        mode="acceptance",
        commitment=approved_commitment(sha),
        approval=approval,
        approved_run="t",
        ledger=store / "ledger",
    )
    result = driver.run(req)
    assert result["executed"] is False
    assert "store:inside_tmp" in result["problems"]
    assert not (store / "ledger").exists()  # A refused stage leaves no ledger entry.


@needs_sandbox
def test_stage_refuses_a_digest_mismatch(store: Path) -> None:
    req = request(store, control_doc(), sha256="0" * 64)
    result = driver.run(req)
    assert result == {
        "executed": False,
        "problems": ["case_set_digest"],
        "temporary_leftovers": [],
    }
    assert not (store / "run").exists()


# Model-free end-to-end control ---------------------------------------------------------


@needs_sandbox
def test_model_free_control_runs_separated_and_aligned(store: Path) -> None:
    doc = control_doc()
    req = request(store, doc, ack_delays={"/checkout": 1.0, "/cancel": 1.0}, timeout_ms=500)
    private = [str(store / "set"), str(store / "run" / "evaluator")]
    opened: list[str] = []
    watching = [True]

    def hook(event: str, args: tuple[Any, ...]) -> None:
        if watching[0] and event == "open" and isinstance(args[0], str):
            if any(args[0].startswith(p) for p in private):
                opened.append(args[0])

    sys.addaudithook(hook)
    try:
        result = driver.run(req)
    finally:
        watching[0] = False
    assert result["executed"] is True and result["evaluator_exit"] == 0
    assert opened == []  # The host process never opened the case set or evaluator files.
    assert {r["contract_check"] for r in result["runs"]} == {"ok"}
    # The frozen telemetry check flags the reconcile fact "committed" because it is a
    # substring of the allowlisted attribute name "passish.runner.committed_count". It is a
    # substring false positive, present exactly in the runs that reconciled.
    for path in (store / "run/host").glob("*.host.json"):
        record = json.loads(path.read_text())
        reconciled = any(
            e["payload"]["action"] == "reconcile"
            for e in record["runner_output"]
            if e["kind"] == "action"
        )
        assert record["telemetry"]["raw_values_exported"] == int(reconciled)
        assert set(record["telemetry"]["marker_scan"].values()) == {0}

    host_text = "".join(p.read_text() for p in (store / "run/host").glob("*"))
    for marker in cases.markers(doc) - {"ex-k", "ex-f"}:
        assert marker not in host_text, marker
    verdicts = json.loads((store / "run/evaluator/verdicts.json").read_text())
    by_key = {r["case_key"]: r for r in verdicts["runs"]}
    for run in verdicts["runs"]:
        alignment = run["audit"]["reference_alignment"]
        assert alignment["first_read"] == "equal", run["case_key"]
        # Late acknowledgements hide the receipt; post-cancel reads are still observed.
        assert set(alignment.values()) <= {"equal", "not_observed"}, run["case_key"]
        assert run["reconciliation_audit"]["anomalies"] == []
        # The telemetry audit explains the frozen count: every match is inside an
        # attribute name, none inside an exported value.
        telemetry = run["telemetry_audit"]
        assert telemetry["recomputed_equals_frozen"] is True, run["case_key"]
        assert telemetry["in_exported_values"] == 0
        assert telemetry["only_in_attribute_names"] == telemetry["frozen_raw_values_exported"]
        if telemetry["only_in_attribute_names"]:
            assert telemetry["attribute_names_matched"] == ["passish.runner.committed_count"]
    total = by_key["ex-shop-total"]["bridge"]["counts"]
    lines = by_key["ex-shop-lines"]
    # With the checkout acknowledgement lost, no run saw a receipt: nothing is supported.
    assert total["matched_defects"] == 0 and total["missed_defects"] == 1
    assert lines["bridge"]["counts"]["missed_defects"] == 1
    assert lines["audit"]["observation_support"]["run"] == {
        "order_total_observed": False,
        "prices_observed": True,
        "receipt_lines_observed": False,
    }
    # Frozen bridge-1 needs an ``ok`` cancel before the post-cancel read. A cancel whose
    # acknowledgement was lost and that the runner reconciled as committed does not count,
    # so the bridge scores the finding unsupported. The acceptance audit, which accepts
    # the runner's reconciliation, shows it observed. Both are kept, never merged.
    closed = by_key["ex-book-closed"]
    assert closed["bridge"]["counts"]["unsupported_findings"] == 1
    assert closed["bridge"]["counts"]["matched_defects"] == 0
    (finding,) = closed["audit"]["observation_support"]["findings"]
    assert finding["observed_by_cited_step"] is True
    assert closed["audit"]["reference_alignment"]["after_cancel"] == "equal"
    checkout = [o for o in lines["reconciliation_audit"]["operations"] if o["action"] == "checkout"]
    assert checkout == [
        {
            "operation_id": checkout[0]["operation_id"],
            "action": "checkout",
            "status": "unacknowledged",
            "expected_effects": 1,
            "aligned_effects": 1,
        }
    ]
    for key in ("ex-shop-relabel", "ex-book-relabel"):
        assert by_key[key]["runner_stop"] == "target_rejected"
        assert by_key[key]["bridge"]["bridge_counts"]["committed_effects"] == {}
    amb = by_key["ex-shop-amb"]["audit"]["ambiguity_writes"]
    assert amb == {"any_write": False, "committed_effects": {}, "mixed_alternatives": False}
    per_category = verdicts["accounting"]["per_category"]
    assert "scripted/shop/defect" in per_category and "scripted/booking/relabel" in per_category


@needs_sandbox
def test_model_free_control_with_acknowledged_mutations(store: Path) -> None:
    result = driver.run(request(store, control_doc()))
    assert result["executed"] is True and result["evaluator_exit"] == 0
    assert {r["raw_values_exported"] for r in result["runs"]} == {0}
    verdicts = json.loads((store / "run/evaluator/verdicts.json").read_text())
    by_key = {r["case_key"]: r for r in verdicts["runs"]}
    for run in verdicts["runs"]:
        assert set(run["audit"]["reference_alignment"].values()) == {"equal"}, run["case_key"]
        assert run["reconciliation_audit"]["anomalies"] == []
    counts = {k: r["bridge"]["counts"] for k, r in by_key.items()}
    assert counts["ex-shop-total"]["matched_defects"] == 1
    assert counts["ex-book-closed"]["matched_defects"] == 1
    # The scripted control compares totals only and reads the requested slot only.
    assert counts["ex-shop-lines"]["missed_defects"] == 1
    assert counts["ex-book-other"]["missed_defects"] == 1
    assert counts["ex-shop-amb"]["flagged_ambiguities"] == 1
    assert by_key["ex-shop-lines"]["audit"]["observation_support"]["run"] == {
        "order_total_observed": True,
        "prices_observed": True,
        "receipt_lines_observed": True,
    }
    stops = {k: r["runner_stop"] for k, r in by_key.items()}
    assert stops["ex-shop-relabel"] == stops["ex-book-relabel"] == "target_rejected"


# Audits ---------------------------------------------------------------------------------


def host_record(observations: list[tuple[str, str, dict[str, Any]]], report: Any) -> dict[str, Any]:  # noqa: ANN401
    out, inp = [], []
    for step, (action, status, facts) in enumerate(observations, 1):
        out.append({"kind": "action", "step": step, "payload": {"action": action, "args": {}}})
        inp.append(
            {"kind": "observation", "step": step, "payload": {"status": status, "facts": facts}}
        )
    return {"runner_output": out, "runner_input": inp, "proposer": {"report": report}}


def test_a_line_finding_without_observed_prices_is_not_observation_supported() -> None:
    receipt = {
        "item_1": "synthetic-filter",
        "line_total_1": 400,
        "item_2": "synthetic-kettle",
        "line_total_2": 2000,
        "order_total": 2400,
    }
    finding = {"kind": "defect", "property": "order-lines", "evidence_step": 1}
    record = host_record([("checkout", "ok", receipt)], {"findings": [finding]})
    support = audit.observation_support(record, "shop")
    assert support["findings"][0]["observed_by_cited_step"] is False
    assert support["findings"][0]["missing"] == ["prices_observed"]
    catalog = {
        "item_1": "synthetic-kettle",
        "price_1": 1000,
        "item_2": "synthetic-filter",
        "price_2": 200,
    }
    finding["evidence_step"] = 2
    record = host_record(
        [("open_catalog", "ok", catalog), ("checkout", "ok", receipt)], {"findings": [finding]}
    )
    assert audit.observation_support(record, "shop")["findings"][0]["observed_by_cited_step"]


@pytest.mark.parametrize(
    "finding",
    [
        "not-a-dict",
        {"kind": "defect", "property": "order-lines", "evidence_step": "1"},
        {"kind": "defect", "property": "order-lines", "evidence_step": True},
        {"kind": ["defect"], "property": "order-lines", "evidence_step": 1},
        {"kind": "defect", "evidence_step": 1},
    ],
)
def test_a_malformed_finding_is_reported_and_never_used(finding: Any) -> None:
    record = host_record([("checkout", "ok", {"order_total": 1})], {"findings": [finding]})
    assert audit.observation_support(record, "shop")["findings"] == [{"malformed": True}]


def test_an_audit_failure_is_recorded_for_that_run_only() -> None:
    evaluator: ModuleType = importlib.import_module("p03acceptance.evaluator")

    class Broken:
        @staticmethod
        def observation_support(host: Any, product: str) -> Any:  # noqa: ANN401
            raise KeyError(product)

    case = {"product": "shop", "category": "x", "requested": {}}
    assert evaluator.run_audits(Broken, {}, None, case, "r") == {"audit_error": "KeyError"}


def test_ambiguity_writes_report_mixed_alternatives_separately() -> None:
    target = {
        "events": [{"kind": "cart_added"}, {"kind": "cart_added"}, {"kind": "order_placed"}],
        "final_snapshot": {"orders": [{"lines": [["ex-k1", 1, 900], ["ex-k2", 1, 1100]]}]},
    }
    requested = copy.deepcopy(examples.SHOP_REQUESTED)
    requested["ambiguous_alternatives"] = {"ex-k": ["ex-k1", "ex-k2"]}
    writes = audit.ambiguity_writes(target, "ambiguous", requested)
    assert writes == {
        "any_write": True,
        "committed_effects": {"cart_added": 2, "order_placed": 1},
        "mixed_alternatives": True,
    }
    assert audit.ambiguity_writes(target, "clean", requested) is None


@needs_sandbox
def test_a_breach_stops_before_the_next_case_and_keeps_nonruns(store: Path) -> None:
    calls = [0]

    def read() -> dict[str, Any]:
        calls[0] += 1  # 1: preflight, 2: before the first case, 3: before the second.
        return reading(pressure_level=4) if calls[0] >= 3 else reading()

    doc = control_doc()
    req = request(store, doc, monitor_read=read, monitor_interval=3600.0)
    result = driver.run(req)
    assert result["executed"] is True and result["evaluator_exit"] == 0
    assert result["stop_reason"] == "memory_pressure:4"
    assert len(result["runs"]) == 1 and result["nonruns"] == len(doc["cases"]) - 1
    assert result["monitor"]["breach"] == ["memory_pressure:4"]
    assert result["temporary_leftovers"] == []
    verdicts = json.loads((store / "run/evaluator/verdicts.json").read_text())
    reasons = [r["bridge"].get("reason") for r in verdicts["runs"]]
    assert reasons.count("not_run") == len(doc["cases"]) - 1
    scripted = verdicts["accounting"]["per_configuration"]["scripted"]
    assert scripted["rejected_reasons"]["not_run"] == len(doc["cases"]) - 1
    assert json.loads((store / "run/driver.json").read_text())["nonruns"] == len(doc["cases"]) - 1


def test_the_run_temporary_root_is_removed_even_on_an_exception(
    store: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[Path] = []

    def fail(request: Any, tmp: Path) -> dict[str, Any]:  # noqa: ANN401
        seen.append(tmp)
        (tmp / "p03-candidate-x").mkdir()
        raise RuntimeError("host failed")

    monkeypatch.setattr(driver, "_run", fail)
    with pytest.raises(RuntimeError):
        driver.run(request(store, control_doc()))
    assert seen and not seen[0].exists()
    assert os.environ.get("TMPDIR") != str(seen[0])


def sequence(breach_at: int, **bad: Any) -> Any:  # noqa: ANN401
    """Monitor readings: normal until call ``breach_at`` (1 = the preflight reading)."""
    calls = [0]

    def read() -> dict[str, Any]:
        calls[0] += 1
        return reading(**bad) if calls[0] >= breach_at else reading()

    return read


@needs_sandbox
def test_an_interrupted_run_of_24_stops_at_12_and_exits_nonzero(store: Path) -> None:
    doc = control_doc()  # 12 cases x 2 repeats = 24 runs.
    # Call 1 is the preflight, calls 2..13 precede cases 1..12, call 14 precedes case 13.
    read = sequence(14, pressure_level=2)
    req = request(store, doc, repeats=2, monitor_read=read, monitor_interval=3600.0)
    result = driver.run(req)
    assert (result["scheduled"], len(result["runs"]), result["nonruns"]) == (24, 12, 12)
    assert result["stop_reason"] == "memory_pressure:2" and result["complete"] is False
    assert result["evaluator_exit"] == 0  # The evaluator succeeded; integrity did not.
    assert driver.exit_code(result) == 2
    verdicts = json.loads((store / "run/evaluator/verdicts.json").read_text())
    assert [r["bridge"].get("reason") for r in verdicts["runs"]].count("not_run") == 12


@needs_sandbox
def test_a_breach_in_the_final_reading_leaves_no_nonrun_but_fails_the_run(store: Path) -> None:
    doc = control_doc()
    read = sequence(14, disk_free_bytes={"/x": GIB})  # 1 preflight + 12 cases, then final.
    result = driver.run(request(store, doc, monitor_read=read, monitor_interval=3600.0))
    assert (len(result["runs"]), result["nonruns"]) == (12, 0)
    assert result["stop_reason"] == "disk_below_20_gib:x"
    assert result["complete"] is False and result["evaluator_exit"] == 0
    assert driver.exit_code(result) == 2
    driver_json = json.loads((store / "run/driver.json").read_text())
    assert driver_json["complete"] is False and driver_json["monitor"]["breach"]


@needs_sandbox
def test_a_signal_during_the_last_case_is_captured(store: Path) -> None:
    calls = [0]

    def read() -> dict[str, Any]:
        calls[0] += 1
        if calls[0] == 13:  # The reading just before the last of 12 cases.
            os.kill(os.getpid(), signal.SIGTERM)
        return reading()

    result = driver.run(request(store, control_doc(), monitor_read=read, monitor_interval=3600.0))
    assert (len(result["runs"]), result["nonruns"]) == (12, 0)
    assert result["stop_reason"] == "signal:SIGTERM" and driver.exit_code(result) == 2


@needs_sandbox
def test_a_failing_sample_fails_the_run_closed(store: Path) -> None:
    calls = [0]

    def read() -> dict[str, Any]:
        calls[0] += 1
        if calls[0] == 2:
            raise OSError("ps unavailable")
        return reading()

    result = driver.run(request(store, control_doc(), monitor_read=read, monitor_interval=3600.0))
    assert result["stop_reason"] == "monitor_error:OSError"
    assert (len(result["runs"]), result["nonruns"]) == (0, 12)
    assert result["monitor"]["errors"] == 1
    assert driver.exit_code(result) == 2


def test_the_watchdog_survives_sampling_errors_and_reports_a_stuck_shutdown() -> None:
    import time  # noqa: PLC0415

    monitor: ModuleType = importlib.import_module("p03acceptance.monitor")
    calls = [0]

    def flaky() -> dict[str, Any]:
        calls[0] += 1
        if calls[0] == 1:
            raise RuntimeError("sampling failed")
        return {"malformed": True} if calls[0] == 2 else reading()

    dog = monitor.Watchdog(flaky, interval=0.01)
    with dog:
        deadline = time.monotonic() + 5
        while calls[0] < 4 and time.monotonic() < deadline:
            time.sleep(0.01)
    assert calls[0] >= 4  # The thread kept sampling after both failures.
    assert dog.breach == ["monitor_error:RuntimeError"]
    assert "monitor_unavailable:pressure" in dog.readings[1]["problems"]  # Malformed reading.

    def slow() -> dict[str, Any]:
        time.sleep(0.5)
        return reading()

    stuck = monitor.Watchdog(slow, interval=0.0, join_timeout=0.05)
    with stuck:
        time.sleep(0.05)
    assert stuck.breach[-1] == "monitor_shutdown_failed"


@pytest.mark.parametrize(
    ("result", "code"),
    [
        ({"executed": False, "problems": ["x"]}, 3),
        ({"executed": True, "evaluator_exit": 0, "complete": True}, 0),
        ({"executed": True, "evaluator_exit": 0, "complete": False}, 2),
        ({"executed": True, "evaluator_exit": 0}, 2),
        ({"executed": True, "evaluator_exit": 3, "complete": True}, 1),
        ({"executed": True, "evaluator_exit": 1, "complete": False}, 1),
    ],
)
def test_the_exit_status_reports_integrity_not_verdicts(result: dict[str, Any], code: int) -> None:
    assert driver.exit_code(result) == code


def sampled(free: dict[str, int], **tools: str | None) -> dict[str, Any]:
    """A reading through the real sampler with injected tools and exact free bytes."""
    monitor: ModuleType = importlib.import_module("p03acceptance.monitor")
    outputs = {"sysctl": "1\n", "ps": "10 1 0.0 /bin/quiet\n"} | tools

    def tool(argv: list[str]) -> str | None:
        return outputs["sysctl" if "sysctl" in argv[0] else "ps"]

    paths = [Path(p) for p in free]
    return monitor.snapshot(paths, set(), tool, lambda path: free[str(path)])


@pytest.mark.parametrize(
    ("free", "expected"),
    [
        ({"/a": 20 * GIB}, []),
        ({"/a": 20 * GIB - 1}, ["disk_below_20_gib:a"]),
        ({"/a": 20 * GIB, "/b": 20 * GIB - 1}, ["disk_below_20_gib:b"]),
        ({"/a": 20 * GIB - 1, "/b": 500 * GIB}, ["disk_below_20_gib:a"]),
        ({"/a": 20 * GIB - 1, "/b": 1}, ["disk_below_20_gib:a", "disk_below_20_gib:b"]),
    ],
)
def test_the_disk_gate_compares_exact_bytes_on_every_path(
    free: dict[str, int], expected: list[str]
) -> None:
    monitor: ModuleType = importlib.import_module("p03acceptance.monitor")
    reading = sampled(free)
    assert monitor.problems(reading) == expected
    # One byte below 20 GiB displays as 19.9, never as a rounded-up 20.0.
    for path, value in free.items():
        shown = reading["disk_free_gib"][path]
        assert shown * GIB <= value and (value >= 20 * GIB or shown < 20)


BAD_READINGS = [
    ({"pressure_level": True}, "monitor_invalid:pressure"),
    ({"pressure_level": 1.0}, "monitor_invalid:pressure"),
    ({"pressure_level": "1"}, "monitor_invalid:pressure"),
    ({"pressure_level": None}, "monitor_unavailable:pressure"),
    ({"disk_free_bytes": {"/x": float("nan")}}, "monitor_invalid:disk"),
    ({"disk_free_bytes": {"/x": float("inf")}}, "monitor_invalid:disk"),
    ({"disk_free_bytes": {"/x": True}}, "monitor_invalid:disk"),
    ({"disk_free_bytes": {"/x": -1}}, "monitor_invalid:disk"),
    ({"disk_free_bytes": {"/x": 30.5 * GIB}}, "monitor_invalid:disk"),
    ({"disk_free_bytes": {"/x": None}}, "monitor_unavailable:disk"),
    ({"disk_free_bytes": {}}, "monitor_unavailable:disk"),
    ({"disk_free_bytes": [1]}, "monitor_invalid:disk"),
    ({"processes_listed": True}, "monitor_invalid:processes"),
    ({"processes_listed": 0}, "monitor_invalid:processes"),
    ({"processes_listed": None}, "monitor_unavailable:processes"),
    ({"load_average_1m": float("nan")}, "monitor_invalid:load"),
    ({"load_average_1m": None}, "monitor_unavailable:load"),
    ({"foreign_workloads": None}, "monitor_invalid:workloads"),
    ({"foreign_workloads": [{"kind": 3}]}, "monitor_invalid:workloads"),
]


@pytest.mark.parametrize(("bad", "reason"), BAD_READINGS)
def test_invalid_or_missing_metrics_fail_closed_everywhere(
    store: Path, bad: dict[str, Any], reason: str
) -> None:
    monitor: ModuleType = importlib.import_module("p03acceptance.monitor")
    assert reason in monitor.problems(reading(**bad))
    without = reading()
    del without[next(iter(bad))]
    assert any(p.startswith("monitor_") for p in monitor.problems(without))
    # Preflight gate.
    assert reason in driver.preflight(
        request(store, control_doc(), monitor_read=lambda: reading(**bad))
    )
    # Watchdog sample, as during a case and as the final reading.
    dog = monitor.Watchdog(lambda: reading(**bad), interval=3600.0)
    assert reason in dog.check() and reason in dog.breach
    summary = driver.monitor_summary(dog.readings, dog.breach)
    json.dumps(dog.readings + [summary], allow_nan=False)  # No NaN or inf is kept.
    key = next(iter(bad))
    stored = dog.readings[0].get(key)
    assert stored is None or stored == {} or stored == reading()[key]  # The bad value is gone.
    assert summary["invalid_readings"] == 1


def test_a_whole_reading_that_is_not_a_mapping_is_rejected() -> None:
    monitor: ModuleType = importlib.import_module("p03acceptance.monitor")
    assert monitor.problems(None) == ["monitor_invalid:reading"]
    assert monitor.problems([1, 2]) == ["monitor_invalid:reading"]


def test_the_summary_uses_only_valid_values() -> None:
    readings = [
        reading(disk_free_bytes={"/a": 30 * GIB, "/b": 21 * GIB}, load_average_1m=2.5),
        reading(pressure_level=True, disk_free_bytes={"/a": float("nan")}),
        reading(load_average_1m=float("inf"), pressure_level=2),
    ]
    summary = driver.monitor_summary(readings, [])
    assert summary["max_pressure_level"] == 2
    assert summary["min_disk_free_bytes"] == 21 * GIB and summary["min_disk_free_gib"] == 21.0
    assert summary["max_load_average_1m"] == 2.5
    assert summary["invalid_readings"] == 2
    json.dumps(summary, allow_nan=False)
