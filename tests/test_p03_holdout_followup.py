"""#102 hosted follow-up: offline harness checks with synthetic stubs only.

No model, browser, hosted provider, private record or withheld case: synthetic-control
cases over the stdlib HTTP driver on loopback, the frozen offline relay backends and a
test-only relay that returns HTTP 504 partway through. No approval is issued.
"""

import hashlib
import json
import random
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "experiments/p03-holdout"), str(ROOT / "tests")]

from test_p03_holdout import (  # noqa: E402
    CONTROL,
    HOSTED_CONFIG,
    Quiet,
    acceptance,
    arms,
    audit,
    cases,
    driver,
    examples,
    freeze,
    host,
    hosted,
    load,
    trial,
    write_json,
)

followup = load("p03holdout.followup")
shape = load("p03holdout.followup_shape")
plan = load("p03acceptance.plan")

HOLDOUT = ROOT / "experiments/p03-holdout"
HOSTED = {a.value for a in shape.HOSTED_ARMS}
STUB_RELAY = ROOT / "tests/p03_followup_relay_stub.py"


# --- Shape: exactly the original schedule's unrun hosted cells --------------------------


def synthetic_cases(n: int = 10) -> list[dict[str, Any]]:
    return [{"case_key": f"k{i}", "product": ("shop", "booking")[i % 2]} for i in range(n)]


def original_and_followup() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    planned, runs = plan.plan_runs(synthetic_cases(), [a.value for a in arms.ARMS], 3)
    product = {c["case_id"]: c["product"] for c in planned}
    rows = [r | {"product": product[r["case_id"]], "fixture_ref": "fx-1"} for r in runs]
    return rows, shape.restrict(rows)


def test_the_followup_keeps_exactly_the_hosted_attempts_2_and_3_of_the_original() -> None:
    original, kept = original_and_followup()
    assert len(original) == 120 and len(kept) == 40
    assert shape.schedule_problems(kept) == []
    assert {r["configuration"] for r in kept} == HOSTED
    assert {r["attempt"] for r in kept} == {2, 3}
    cells = {(r["case_id"], r["attempt"]) for r in kept}
    assert len(cells) == 20 and len({r["case_id"] for r in kept}) == 10
    by_id = {r["run_id"]: r for r in original}
    assert all(by_id[r["run_id"]] == r for r in kept)  # Order, attempt and seed unchanged.
    first = [r for r in original if r["attempt"] == 1 or r["configuration"] not in HOSTED]
    assert len(first) == 80 and not {r["run_id"] for r in first} & {r["run_id"] for r in kept}


def test_rotation_is_checked_from_the_host_schedule_alone() -> None:
    _, kept = original_and_followup()
    for i in range(len(kept)):
        moved = [dict(r) for r in kept]
        moved[i]["order"] = (moved[i]["order"] + 4) % 120  # Same arm slot, another case.
        assert "schedule_rotation" in shape.schedule_problems(moved)
    swapped = [dict(r) for r in kept]
    swapped[0]["configuration"], swapped[1]["configuration"] = (
        swapped[1]["configuration"],
        swapped[0]["configuration"],
    )
    assert "schedule_rotation" in shape.schedule_problems(swapped)
    shuffled = list(kept)
    random.Random(7).shuffle(shuffled)
    assert shape.schedule_problems(shuffled) == []  # Order is a field, not list position.


@pytest.mark.parametrize(
    ("change", "problems"),
    [
        (lambda s: s[:-1], {"schedule_runs", "schedule_pairs", "schedule_arms"}),
        (lambda s: [*s[:-1], dict(s[0], run_id="run-extra")],
         {"schedule_cells", "schedule_orders", "schedule_pairs"}),
        (lambda s: [*s[:-1], dict(s[-1], run_id=s[0]["run_id"])], {"schedule_run_ids"}),
        (lambda s: [dict(r, configuration="local-b-off") if i == 0 else r
                    for i, r in enumerate(s)], {"schedule_arms", "schedule_pairs"}),
        (lambda s: [dict(r, attempt=1) if i == 0 else r for i, r in enumerate(s)],
         {"schedule_attempts", "schedule_rotation"}),
        (lambda s: [dict(r, seed_base=r["seed_base"] + 1) if i == 0 else r
                    for i, r in enumerate(s)], {"schedule_seeds"}),
        (lambda s: [dict(r, case_id="case-other") if i == 0 else r for i, r in enumerate(s)],
         {"schedule_cases", "schedule_pairs"}),
    ],
)  # fmt: skip
def test_missing_duplicate_or_foreign_cells_are_refused(change: Any, problems: set[str]) -> None:  # noqa: ANN401
    _, kept = original_and_followup()
    assert problems <= set(shape.schedule_problems(change(kept)))


def test_the_holdout_schedule_is_not_a_followup_schedule() -> None:
    original, _ = original_and_followup()
    found = set(shape.schedule_problems(original))
    assert {"schedule_runs", "schedule_arms", "schedule_attempts"} <= found


# --- Readiness: rules 2 over 40 runs and 20 hosted pairs --------------------------------


def ready_parts() -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    _, kept = original_and_followup()
    key = {r["case_id"]: f"k-{r['case_id']}" for r in kept}
    planned = [
        {"run_id": r["run_id"], "case_key": key[r["case_id"]], "attempt": r["attempt"],
         "arm": r["configuration"]}
        for r in kept
    ]  # fmt: skip
    entries = [
        {"run_id": r["run_id"], "arm": r["arm"], "integrity": {"valid": True, "reasons": []}}
        for r in planned
    ]
    pairs = [
        {"case_key": k, "attempt": a, "provider": "hosted", "comparable": True}
        for k, a in sorted({(r["case_key"], r["attempt"]) for r in planned})
    ]
    return planned, entries, pairs


def test_readiness_holds_for_exactly_forty_valid_runs_and_twenty_comparable_pairs() -> None:
    planned, entries, pairs = ready_parts()
    found = shape.readiness(planned, entries, pairs)
    assert found["ready"] is True, found["reasons"]
    assert (found["valid_runs"], found["valid_pairs"]) == (40, 20)
    assert found["rules"] == audit.READINESS_RULES and found["shape"] == shape.READINESS_SHAPE


def test_readiness_fails_closed_on_missing_duplicate_or_invalid_cells() -> None:
    planned, entries, pairs = ready_parts()
    halted = [dict(e) for e in entries]
    halted[5] = {"run_id": halted[5]["run_id"], "arm": halted[5]["arm"]}  # Not run.
    invalid = [dict(e) for e in entries]
    invalid[0]["integrity"] = {"valid": False, "reasons": ["provider_failure:http_504"]}
    excluded = [dict(p) for p in pairs]
    excluded[0] |= {"comparable": False, "reason": "integrity:provider_failure:http_504"}
    local = [dict(r, arm="local-b-off") if i == 0 else r for i, r in enumerate(planned)]
    cases_ = {
        "plan_run_count": (planned[:-2], entries[:-2], pairs[:-1]),
        "duplicate_run_entry": (planned, [*entries, entries[0]], pairs),
        "run_entries_differ_from_plan": (planned, entries[:-1], pairs),
        "duplicate_pair": (planned, entries, [*pairs, pairs[0]]),
        "pairs_differ_from_plan": (planned, entries, pairs[:-1]),
        "not_run": (planned, halted, pairs),
        "integrity:provider_failure:http_504": (planned, invalid, pairs),
        "pair_excluded:integrity": (planned, entries, excluded),
        "plan_arms": (local, entries, pairs),
        "pair_provider": (planned, entries, [dict(p, provider="local") for p in pairs]),
        "no_pairs": (planned, entries, []),
    }
    for reason, (p, e, q) in cases_.items():
        found = shape.readiness(p, e, q)
        assert found["ready"] is False and reason in found["reasons"], (reason, found["reasons"])


# --- Offline end to end: staging, gates of the schedule, execution, evaluation ----------


def followup_doc() -> dict[str, Any]:
    """Ten synthetic-control cases, one per product and category, like the reviewed set."""
    doc = examples.example_doc()
    doc["provenance"] = "synthetic-control"
    seen: set[tuple[str, str]] = set()
    kept = []
    for case_ in doc["cases"]:
        key = (case_["product"], case_["category"])
        if key not in seen:
            seen.add(key)
            kept.append(case_)
    doc["cases"] = kept
    assert len(kept) == 10
    return doc


def staged(base: Path, **request: Any) -> tuple[Any, list[dict[str, Any]]]:  # noqa: ANN401
    store = base / "store"
    store.mkdir()
    doc = followup_doc()
    (store / "cases.json").write_text(json.dumps(doc))
    run_dir = base / "run"
    run_dir.mkdir()
    (base / "ledger").mkdir(mode=0o700)
    req = acceptance.Request(
        mode=followup.MODE, cases=(store / "cases.json").resolve(), sha256=cases.digest(doc),
        run_dir=run_dir, configs=[], driver="http", ledger=base / "ledger",
        approval={"schema": followup.APPROVAL_SCHEMA, "synthetic": True}, **request,
    )  # fmt: skip
    assert followup.stage(req, run_dir, kind="control") == []
    schedule, problems = followup.begin(req, run_dir)
    assert problems == []
    return req, schedule


def end_to_end(base: Path, backend: str = "stub") -> tuple[Path, dict[str, Any]]:
    req, schedule = staged(base, timeout_ms=300)
    options = driver.Options(backend=backend, config=HOSTED_CONFIG)
    summaries, stop = followup.execute(
        req, schedule, trial.load_config(HOSTED_CONFIG), host.python_executable(), [], False,
        options, Quiet(), acceptance.Stop(), "f" * 64,
    )  # fmt: skip
    result = followup.finish(req, schedule, summaries, stop, "f" * 64, kind="control")
    assert result["evaluator_exit"] == 0, result
    return req.run_dir, result


def verdicts_of(run_dir: Path) -> dict[str, Any]:
    return json.loads((run_dir / "evaluator/verdicts.json").read_text())


@pytest.fixture(scope="module")
def clean(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, dict[str, Any]]:
    return end_to_end(tmp_path_factory.mktemp("followup-clean"))


def test_staging_rebuilds_the_original_plan_and_keeps_forty_runs(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    req, schedule = staged(tmp_path / "a")
    evaluator_plan = json.loads((req.run_dir / "evaluator/plan.json").read_text())
    assert evaluator_plan["derived"] == {
        "label": shape.LABEL, "original_runs": 120, "kept_runs": 40,
    }  # fmt: skip
    assert {r["run_id"] for r in evaluator_plan["runs"]} == {r["run_id"] for r in schedule}
    assert len(list((req.run_dir / "evaluator/fixtures").glob("fx-*.json"))) == 10
    assert driver.ledger_entry(req).parent.name == "followup"
    _, other = staged(tmp_path / "b")
    assert not {r["run_id"] for r in schedule} & {r["run_id"] for r in other}  # New IDs.
    assert not {r["case_id"] for r in schedule} & {r["case_id"] for r in other}
    same = ("order", "attempt", "configuration", "product", "seed_base")
    assert [[r[k] for k in same] for r in schedule] == [[r[k] for k in same] for r in other]


def test_a_clean_offline_followup_is_complete_and_ready(clean: tuple[Path, Any]) -> None:
    run_dir, result = clean
    assert result["complete"] and acceptance.exit_code(result) == 0
    assert result["readiness"]["ready"] is True, result["readiness"]
    verdicts = verdicts_of(run_dir)
    assert verdicts["mode"] == "followup" and verdicts["followup"] == shape.LABEL
    assert len(verdicts["runs"]) == 40 and {r["arm"] for r in verdicts["runs"]} == HOSTED
    assert {r["attempt"] for r in verdicts["runs"]} == {2, 3}
    assert all(r["integrity"]["valid"] for r in verdicts["runs"])
    assert len(verdicts["pairs"]) == 20 and all(p["comparable"] for p in verdicts["pairs"])
    assert {p["provider"] for p in verdicts["pairs"]} == {"hosted"}
    totals = verdicts["comparative_totals"]
    assert totals["hosted"]["all"]["included"] == 20 and totals["local"]["all"]["included"] == 0


def test_every_journey_stays_within_ten_requests_and_the_total_cap(clean: tuple[Path, Any]) -> None:
    run_dir, result = clean
    lines = hosted.ledger_lines(run_dir / "relay")
    per: dict[str, int] = {}
    for line in lines:
        per[line["phase"]] = per.get(line["phase"], 0) + bool(line.get("attempted"))
    assert len(per) == 40 and max(per.values()) <= arms.REQUEST_CAP
    assert result["hosted_attempts"] == sum(per.values()) <= shape.HOSTED_CALL_CAP == 400
    assert all(
        line.get("served_model") == driver.HOSTED_MODEL for line in lines if line["attempted"]
    )


def test_a_mid_run_504_halts_every_later_hosted_run_without_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(hosted, "__file__", str(STUB_RELAY))  # The frozen client, stub relay.
    run_dir, result = end_to_end(tmp_path, backend="fail")
    lines = hosted.ledger_lines(run_dir / "relay")
    attempted = [x for x in lines if x["attempted"]]
    assert [x["outcome"] for x in attempted].count("http_504") == 1  # One, never retried.
    assert attempted[-1]["outcome"] == "http_504" and not attempted[-1].get("served_model")
    assert len(attempted) == 8 and sum(1 for x in lines if x.get("halt")) == 1
    nonruns = json.loads((run_dir / "host/nonruns.json").read_text())
    assert nonruns and {n["reason"] for n in nonruns} == {"provider_halted"}
    assert not result["complete"] and acceptance.exit_code(result) == 2
    readiness = result["readiness"]
    assert readiness["ready"] is False
    assert {"not_run", "integrity:provider_failure:http_504", "pair_excluded:not_run"} <= set(
        readiness["reasons"]
    )
    verdicts = verdicts_of(run_dir)
    failed = [r for r in verdicts["runs"] if "provider_failure:http_504"
              in (r.get("integrity") or {}).get("reasons", [])]  # fmt: skip
    assert len(failed) == 1
    ran = [r for r in verdicts["runs"] if "nonrun_reason" not in r]
    assert len(ran) + len(nonruns) == 40
    assert verdicts["comparative_totals"]["hosted"]["all"]["included"] < 20


def test_the_followup_call_cap_is_fixed_and_counts_attempts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(shape, "HOSTED_CALL_CAP", 5)
    run_dir, result = end_to_end(tmp_path)
    assert hosted.ledger_attempts(run_dir / "relay") <= 5
    nonruns = json.loads((run_dir / "host/nonruns.json").read_text())
    assert nonruns and {n["reason"] for n in nonruns} == {"hosted_call_cap"}
    assert result["readiness"]["ready"] is False


def test_a_local_arm_in_the_schedule_stops_before_any_run(tmp_path: Path) -> None:
    req, schedule = staged(tmp_path)
    schedule[0] = dict(schedule[0], configuration="local-b-off")
    summaries, stop = followup.execute(
        req, schedule, trial.load_config(HOSTED_CONFIG), host.python_executable(), [], False,
        driver.Options(backend="stub", config=HOSTED_CONFIG), Quiet(), acceptance.Stop(),
        "f" * 64,
    )  # fmt: skip
    assert stop == "local_arm_scheduled" and summaries == []
    assert hosted.ledger_attempts(req.run_dir / "relay") == 0


def test_a_wrong_schedule_never_consumes_the_approval(tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    (run_dir / "host").mkdir(parents=True)
    _, kept = original_and_followup()
    (run_dir / "host/schedule.json").write_text(json.dumps(kept[:-1]))
    req = acceptance.Request(
        mode=followup.MODE, cases=tmp_path / "cases.json", sha256="a" * 64, run_dir=run_dir,
        configs=[], ledger=tmp_path / "ledger", approval={"schema": "x"},
    )  # fmt: skip
    _, problems = followup.begin(req, run_dir)
    assert "schedule_runs" in problems and not driver.ledger_entry(req).exists()
    (run_dir / "host/schedule.json").write_text(json.dumps(kept))
    assert followup.begin(req, run_dir)[1] == []
    assert followup.begin(req, run_dir)[1] == ["approval_already_consumed"]


# --- Gates: dedicated approval, commitment, no local inference --------------------------


@pytest.fixture
def committed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Treat a synthetic approval as committed; no approval is issued or written to the repo."""
    monkeypatch.setattr(driver, "is_committed", lambda _path: True)
    monkeypatch.setattr(driver, "SANDBOX_EXEC", Path(sys.executable))


def approved(tmp_path: Path) -> tuple[Any, Any]:  # noqa: ANN401
    (tmp_path / "ledger").mkdir(mode=0o700, exist_ok=True)
    commitment = json.loads(followup.COMMITMENT.read_text())
    request = acceptance.Request(
        mode=followup.MODE, cases=tmp_path / "cases.json",
        sha256=commitment["case_set_sha256"], run_dir=tmp_path / "run", configs=[],
        driver="playwright", commitment=commitment, ledger=tmp_path / "ledger",
    )  # fmt: skip
    options = driver.Options(
        backend="codex", config=HOSTED_CONFIG, commitment_path=followup.COMMITMENT
    )
    approval = followup.binding(request, options) | {"issue": 102}
    options.approval_path = write_json(tmp_path / "approval-followup.json", approval)
    request.approval = json.loads(options.approval_path.read_text())
    return request, options


def test_a_bound_followup_request_passes_every_gate(tmp_path: Path, committed: None) -> None:
    request, options = approved(tmp_path)
    assert followup.followup_problems(request, options) == []
    binding = followup.binding(request, options)
    assert binding["limits"]["hosted_call_cap"] == 400
    assert binding["limits"]["request_cap_per_journey"] == 10
    assert binding["limits"]["budgets"] == {
        "max_actions": 30, "max_elapsed_ms": 120_000, "driver_timeout_ms": 5000,
    }  # fmt: skip
    assert binding["arms"] == ["hosted-b-enforce", "hosted-b-off"]
    assert binding["configuration"]["id"] == "codex-b"
    assert binding["schedule"]["runs"] == 40 and binding["schedule"]["pairs"] == 20
    assert binding["model"] == {"hosted": "gpt-5.6-luna"}


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("schema", "p03-holdout-execution-approval/2"),
        ("followup_sha256", "0" * 64),
        ("freeze_sha256", "0" * 64),
        ("case_set_sha256", "b" * 64),
        ("commitment_sha256", "0" * 64),
        ("prior_execution", {"label": "holdout-1"}),
        ("arms", sorted(a.value for a in arms.ARMS)),
        ("configuration", {"id": "pydantic-ai-b", "sha256": "0" * 64}),
        ("driver", "http"),
        ("model", {"hosted": "another-model"}),
        ("limits", {"hosted_call_cap": 600}),
        ("schedule", {"runs": 60}),
    ],
)
def test_the_approval_must_bind_the_followup(
    tmp_path: Path, committed: None, key: str, value: object
) -> None:
    request, options = approved(tmp_path)
    request.approval = request.approval | {key: value}
    write_json(options.approval_path, request.approval)
    assert f"approval_{key}" in followup.followup_problems(request, options)


def test_the_holdout_1_approval_cannot_open_the_followup(tmp_path: Path, committed: None) -> None:
    request, options = approved(tmp_path)
    options.approval_path = HOLDOUT / "approvals/holdout-1.json"
    request.approval = json.loads(options.approval_path.read_text())
    found = set(followup.followup_problems(request, options))
    assert {"approval_schema", "approval_followup_sha256", "approval_limits"} <= found


@pytest.mark.parametrize(
    ("request_changes", "option_changes", "problem"),
    [
        ({"configs": [CONTROL]}, {}, "local_configuration_not_allowed"),
        ({"model_base_url": "http://127.0.0.1:8080/v1"}, {}, "local_inference_not_allowed"),
        ({"server_pid": 1}, {}, "local_inference_not_allowed"),
        ({}, {"backend": "stub"}, "hosted_backend_not_allowed:stub"),
        ({}, {"backend": None}, "hosted_backend_not_allowed:None"),
        ({}, {"config": ROOT / "experiments/p03-agent/configs/direct-b.json"},
         "hosted_configuration_not_bound"),
        ({}, {"transport": {"/cart": 0.6}}, "transport_controls_are_control_only"),
        ({"mode": "holdout"}, {}, "mode"),
    ],
)  # fmt: skip
def test_the_gates_refuse_local_inference_other_providers_and_controls(
    tmp_path: Path,
    committed: None,
    request_changes: dict[str, Any],
    option_changes: dict[str, Any],
    problem: str,
) -> None:
    request, options = approved(tmp_path)
    for name, value in request_changes.items():
        setattr(request, name, value)
    for name, value in option_changes.items():
        setattr(options, name, value)
    assert problem in followup.followup_problems(request, options)


def test_the_commitment_must_be_the_committed_reviewed_set(tmp_path: Path, committed: None) -> None:
    request, options = approved(tmp_path)
    other = write_json(tmp_path / "commitment.json", request.commitment)
    options.commitment_path = other
    assert "commitment_not_bound" in followup.followup_problems(request, options)
    (tmp_path / "x").mkdir()
    request, options = approved(tmp_path / "x")
    request.sha256 = "b" * 64
    assert "commitment_digest" in followup.followup_problems(request, options)


def test_the_ledger_is_private_outside_the_repository_and_single_use(
    tmp_path: Path, committed: None
) -> None:
    request, options = approved(tmp_path)
    assert driver.consume(request, tmp_path / "run", []) == ""
    assert "approval_already_consumed" in followup.followup_problems(request, options)
    request.ledger = HOLDOUT / "ledger"
    assert "ledger_inside_repository" in followup.followup_problems(request, options)


def test_without_committed_files_nothing_is_admitted(tmp_path: Path) -> None:
    request, options = approved(tmp_path)  # Real ``is_committed``: the approval is in tmp.
    assert "approval_not_committed" in followup.followup_problems(request, options)


# --- Manifest and preserved freeze 5 ----------------------------------------------------


def test_the_followup_manifest_matches_the_tree_and_binds_freeze_5() -> None:
    assert followup.manifest_problems() == []
    committed_manifest = json.loads(followup.MANIFEST.read_text())
    assert committed_manifest == followup.build_manifest()
    assert committed_manifest["harness_freeze_sha256"] == freeze.combined()
    assert "experiments/p03-holdout/freeze-5.json" in committed_manifest["files"]
    assert set(followup.PRIOR) == set(committed_manifest["prior_measurements"])


def test_freeze_5_and_its_harness_are_unchanged() -> None:
    assert freeze.problems() == []
    assert freeze.LABEL == "p03-holdout-freeze-5"
    assert freeze.combined() == "56ff8cbe29935e568eb5a558ba6ba20fbb262906f65fbda07ee41175e44c7484"
    frozen = json.loads(freeze.FREEZE.read_text())["files"]
    assert not any("followup" in name for name in frozen)  # Additive: nothing new is bound.


def test_drift_in_a_bound_followup_file_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    real = followup.driver.sha256_bytes
    target = "experiments/p03-holdout/evidence/holdout-1.json"

    def drifted(data: bytes) -> str:
        if data == (ROOT / target).read_bytes():
            return hashlib.sha256(b"changed").hexdigest()
        return str(real(data))

    monkeypatch.setattr(followup.driver, "sha256_bytes", drifted)
    assert f"drift:{target}" in followup.manifest_problems()


def test_the_command_line_refuses_without_an_approval_and_creates_nothing(tmp_path: Path) -> None:
    cases_path = write_json(tmp_path / "cases.json", {})
    code = followup.main([
        "run", "--cases", str(cases_path), "--approval", str(tmp_path / "missing.json"),
        "--ledger", str(tmp_path / "ledger"), "--run-dir", str(tmp_path / "run"),
    ])  # fmt: skip
    assert code == 3
    assert not (tmp_path / "ledger").exists() and not (tmp_path / "run").exists()


# --- Follow-up-1 results and the descriptive combination (public, aggregate-only) -------

EVIDENCE = HOLDOUT / "evidence"
FOLLOWUP_APPROVAL_SHA256 = "fa8a80d7fa5d78dddcc73b3d480ce744e61123f070a4b0511394b07e2e5cb573"


def evidence(name: str) -> dict[str, Any]:
    return json.loads((EVIDENCE / f"{name}.json").read_text())


def test_the_committed_followup_approval_states_the_binding_and_is_pinned() -> None:
    path = HOLDOUT / "approvals/followup-1.json"
    assert hashlib.sha256(path.read_bytes()).hexdigest() == FOLLOWUP_APPROVAL_SHA256
    commitment = json.loads(followup.COMMITMENT.read_text())
    request = acceptance.Request(
        mode=followup.MODE, cases=Path("unused"), sha256=commitment["case_set_sha256"],
        run_dir=Path("unused"), configs=[], driver="playwright",
    )  # fmt: skip
    options = driver.Options(config=HOSTED_CONFIG, commitment_path=followup.COMMITMENT)
    assert json.loads(path.read_text()) == followup.binding(request, options)
    summary = evidence("followup-1")
    assert summary["approval"]["sha256"] == FOLLOWUP_APPROVAL_SHA256


def test_the_followup_summary_is_complete_ready_and_within_caps() -> None:
    summary = evidence("followup-1")
    execution, ready, calls = summary["execution"], summary["readiness"], summary["hosted_calls"]
    assert (execution["driver_exit"], execution["ran"], execution["nonruns"]) == (0, 40, 0)
    assert summary["integrity"] == {"rules": audit.INTEGRITY_RULES, "ran": 40, "valid": 40}
    assert ready["ready"] is True and (ready["valid_runs"], ready["valid_pairs"]) == (40, 20)
    assert calls["attempted"] == calls["successful"] == 146 and calls["halted"] is False
    assert calls["requests_per_journey"]["max"] <= 10 and calls["attempted"] <= 400
    assert calls["served_models"] == [driver.HOSTED_MODEL] and calls["cost"] == "unknown"
    assert summary["followup_manifest"]["combined_sha256"] == followup.manifest_sha256()
    assert set(summary["by_arm"]) == HOSTED


def test_the_descriptive_combination_has_matched_coverage_and_declared_exclusions() -> None:
    combined = evidence("descriptive-comparison-1")
    coverage = combined["coverage"]
    assert coverage["case_set_same_digest"] and coverage["followup_cases_equal_original"]
    for provider in ("local", "hosted"):
        found = coverage[provider]
        assert (found["runs"], found["pairs"]) == (60, 30)
        assert all(found[k] for k in ("every_case_and_attempt_once_per_arm",
                                      "pair_cells_equal_runs_cells", "all_pairs_comparable",
                                      "all_runs_integrity_valid"))  # fmt: skip
    assert coverage["excluded_original_hosted_rows"] == {
        "attempt_2_ran": 2,
        "nonruns": 38,
        "other": 0,
    }
    original, follow = evidence("holdout-1"), evidence("followup-1")
    hosted_total = combined["paired_totals"]["hosted"]
    assert (
        hosted_total["included"]
        == (
            original["paired_totals"]["hosted"]["included"]
            + follow["paired_totals_hosted"]["included"]
        )
        == 30
    )
    assert combined["paired_totals"]["local"] == original["paired_totals"]["local"]
    assert all(arm["runs"] == 30 for arm in combined["by_arm"].values())
    for name in ("holdout-1", "followup-1"):
        source = combined["sources"][name]
        assert (
            source["sha256"] == hashlib.sha256((EVIDENCE / f"{name}.json").read_bytes()).hexdigest()
        )


def test_repeatability_uses_the_frozen_repeat_fields_over_three_attempts() -> None:
    if str(ROOT) not in sys.path:
        sys.path.append(str(ROOT))  # scoring.py imports evaluation.p03.*
    scoring = load("evaluation.p03.evaluator.scoring")
    combined = evidence("descriptive-comparison-1")["repeatability"]
    assert combined["repeat_fields"] == list(scoring.REPEAT_FIELDS)
    assert combined["minimum_repeats"] == scoring.MIN_REPEATS
    for groups in combined["by_arm"].values():
        assert sum(g["groups"] for g in groups) == 10
        assert all(g["attempts"] == 3 and g["sufficient"] for g in groups)
    within = evidence("followup-1")["repeatability_within_followup"]["by_arm"]
    assert all(not g["sufficient"] for groups in within.values() for g in groups)


@pytest.mark.parametrize("name", ["followup-1", "descriptive-comparison-1"])
def test_public_results_hold_no_private_identifiers_or_paths(name: str) -> None:
    text = (EVIDENCE / f"{name}.json").read_text()
    assert str(Path.home()) not in text
    for marker in ("run-", "case-", "fx-", "case_key", "seed_base", "repeat_group", "tgt-"):
        assert marker not in text, marker
    assert "rank" not in json.loads(text)
