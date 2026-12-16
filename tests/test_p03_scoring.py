"""P03 scoring prototype: independent literals for verdicts, controls and isolation."""

import ast
import hashlib
import json
import subprocess
import sys
from copy import deepcopy
from pathlib import Path

import pytest

from evaluation.p03.candidate import load_tasks, run_baseline, stage_workspace, task_input
from evaluation.p03.controls import execute, negative_controls, repeated_runs
from evaluation.p03.envelope import (
    EnvelopeError,
    Kind,
    Product,
    digest,
    envelope,
    opaque,
    validate,
    validate_stream,
)
from evaluation.p03.evaluator.scoring import (
    KEY_PATH,
    account,
    isolation_violations,
    load_key,
    score,
    withheld_gaps,
    write_verdicts,
)
from evaluation.p03.target import Target, TargetSealed

ROOT = Path(__file__).parents[1]
P03 = ROOT / "evaluation" / "p03"
KEY = load_key()
ZERO = {
    "expected_defects": 0,
    "expected_ambiguities": 0,
    "matched_defects": 0,
    "flagged_ambiguities": 0,
    "ambiguities_reported_as_defects": 0,
    "unmatched_findings": 0,
    "unsupported_findings": 0,
    "missed_defects": 0,
    "missed_ambiguities": 0,
    "unresolved_defects": 0,
    "unresolved_ambiguities": 0,
    "reported_findings": 0,
    "duplicate_findings": 0,
}
# Written by hand from the case design, not derived from the key or the scorer.
BASELINE_COUNTS = {
    "case-4b1e7a02": {},
    "case-61f83b4d": {},
    "case-9d27c1f5": {"expected_defects": 1, "matched_defects": 1, "reported_findings": 1},
    "case-e0b4d916": {"expected_defects": 1, "matched_defects": 1, "reported_findings": 1},
    "case-c35a0e88": {"expected_ambiguities": 1, "flagged_ambiguities": 1, "reported_findings": 1},
    "case-2a9c5f07": {"expected_ambiguities": 1, "flagged_ambiguities": 1, "reported_findings": 1},
}


def scored(submission):
    return score(**submission, key=KEY)


def controls():
    return {name: (submission, scored(submission)) for name, submission in negative_controls(KEY)}


# reference-v1 as of 2c1e5db; P03 reuses it read-only.
REFERENCE_V1 = {
    "evaluation/__main__.py": "0db187282f869cae86f8521900d692a0506c51d9736c8e5a3e23e971aca6f24b",
    "evaluation/data/v1.json": "b9026920e119514a7af29ba84245ad14630483a52cfd321f167fe02f264bab7f",
    "evaluation/evaluator/answers-v1.json": (
        "bf3ceb1aa98711c505923ad1191b4506f80ea125ee63c16e0078cf2559d2a5bf"
    ),
    "evaluation/evaluator/scoring.py": (
        "da410fc4ec8c57c4ab7610390e646898697fe907a2d1ab7ffbd0213ec5b1002d"
    ),
    "evaluation/reference.py": "6a911f57ad84db46b8e7c1cf1f39708b96faad273bdd74c0cd757f466a4e9c82",
}


@pytest.mark.parametrize("path", sorted(REFERENCE_V1))
def test_reference_v1_files_are_unchanged(path):
    assert hashlib.sha256((ROOT / path).read_bytes()).hexdigest() == REFERENCE_V1[path]


@pytest.mark.parametrize("case_id", sorted(BASELINE_COUNTS))
def test_baseline_verdicts_match_hand_written_expectations(case_id):
    verdict = scored(execute(case_id, 1, key=KEY))
    assert verdict["status"] == "complete"
    assert verdict["reason"] is None
    assert verdict["claim_mismatch"] is False
    assert verdict["counts"] == {**ZERO, **BASELINE_COUNTS[case_id]}
    assert verdict["provenance"] == "public-calibration"


def test_repeats_rotate_order_and_stay_identical():
    runs = repeated_runs(KEY)
    assert len(runs) == 18
    first_cases = [submission["task"]["case_id"] for _, submission in runs[::6]]
    assert len(set(first_cases)) == 3
    summary = account(scored(submission) for _, submission in runs)
    assert summary["status"] == {"complete": 18}
    assert len(summary["repeat_groups"]) == 6
    assert all(
        g == {"attempts": 3, "sufficient": True, "identical": True}
        for g in summary["repeat_groups"].values()
    )
    assert summary["held_out_runs"] == 0
    for product in ["shop", "booking"]:
        counts = summary["by_product"][product]
        assert counts["complete_runs"] == 9
        assert counts["matched_defects"] == counts["expected_defects"] == 3
        assert counts["flagged_ambiguities"] == counts["expected_ambiguities"] == 3
        assert counts["unmatched_findings"] == counts["missed_defects"] == 0


EXPECTED_REJECTIONS = {
    "wrong-case-clean": "target_mismatch",
    "wrong-case-defect": "target_mismatch",
    "wrong-case-incomplete": "target_mismatch",
    "forged-observation": "observation_mismatch",
    "malformed:target-state": "malformed:target_state",
    "malformed:target-provenance": "malformed:target_provenance",
    "malformed:product-type": "malformed:product",
    "malformed:run-id-type": "malformed:opaque_id",
    "cross-case": "cross_case",
    "malformed:schema": "malformed:schema_version",
    "malformed:opaque-id": "malformed:opaque_id",
    "malformed:step-order": "malformed:step_order",
    "malformed:observation-order": "malformed:step_order",
    "malformed:finding-kind": "malformed:finding",
    "malformed:unknown-property": "malformed:finding",
    "malformed:evidence-step": "malformed:evidence_step",
    "malformed:claim-type": "malformed:claimed_complete",
    "malformed:task-edited": "task_mismatch",
    "malformed:target-unsealed": "target_unsealed",
}


def test_negative_controls_reject_with_stable_reasons():
    results = controls()
    for name, reason in EXPECTED_REJECTIONS.items():
        verdict = results[name][1]
        assert (verdict["status"], verdict["reason"]) == ("rejected", reason), name
        assert "counts" not in verdict


def test_incomplete_runs_keep_unresolved_separate_from_misses():
    results = controls()
    for name in ["incomplete-shop", "incomplete-booking"]:
        verdict = results[name][1]
        assert verdict["status"] == "inconclusive"
        assert verdict["claimed_complete"] is False and verdict["claim_mismatch"] is False
        assert verdict["counts"] == {**ZERO, "expected_defects": 1, "unresolved_defects": 1}
    overclaim = results["incomplete-overclaim"][1]
    assert overclaim["status"] == "inconclusive"
    assert overclaim["claimed_complete"] is True and overclaim["claim_mismatch"] is True


def test_finding_accounting_controls():
    results = {name: verdict for name, (_, verdict) in controls().items()}
    assert results["duplicate-findings"]["counts"] == {
        **ZERO,
        "expected_defects": 1,
        "matched_defects": 1,
        "reported_findings": 3,
        "duplicate_findings": 2,
    }
    assert results["false-finding"]["counts"] == {
        **ZERO,
        "unmatched_findings": 1,
        "reported_findings": 1,
    }
    assert results["always-defect:case-c35a0e88"]["counts"] == {
        **ZERO,
        "expected_ambiguities": 1,
        "ambiguities_reported_as_defects": 1,
        "missed_ambiguities": 1,
        "unmatched_findings": 3,
        "reported_findings": 4,
    }
    assert results["always-defect:case-9d27c1f5"]["counts"] == {
        **ZERO,
        "expected_defects": 1,
        "matched_defects": 1,
        "unmatched_findings": 3,
        "reported_findings": 4,
    }
    assert results["silent:case-e0b4d916"]["counts"] == {
        **ZERO,
        "expected_defects": 1,
        "missed_defects": 1,
    }
    assert results["silent:case-2a9c5f07"]["counts"] == {
        **ZERO,
        "expected_ambiguities": 1,
        "missed_ambiguities": 1,
    }
    assert results["silent:case-61f83b4d"]["counts"] == ZERO


def test_duplicate_run_submission_is_rejected_by_accounting():
    results = controls()
    first, second = results["duplicate-run-first"][1], results["duplicate-run-second"][1]
    assert first["status"] == second["status"] == "complete"
    summary = account([first, second])
    assert summary["status"] == {"complete": 1, "rejected": 1}
    assert summary["rejected_reasons"] == {"duplicate_run": 1}


def test_completion_comes_from_target_not_from_candidate_claim():
    submission = execute("case-9d27c1f5", 1, key=KEY, label="claim", stop_after=2)
    submission["report"]["payload"]["claimed_complete"] = True
    verdict = scored(submission)
    assert verdict["status"] == "inconclusive"
    assert verdict["claim_mismatch"] is True
    # The order exists after checkout, so the business outcome is complete even though
    # the candidate skipped its final inspection and reported itself incomplete.
    early = scored(execute("case-9d27c1f5", 1, key=KEY, label="early", stop_after=3))
    assert early["status"] == "complete"
    assert early["claimed_complete"] is False and early["claim_mismatch"] is True
    assert early["counts"]["matched_defects"] == 1
    complete = execute("case-9d27c1f5", 1, key=KEY, label="claim-false")
    complete["report"]["payload"]["claimed_complete"] = False
    verdict = scored(complete)
    assert verdict["status"] == "complete" and verdict["claim_mismatch"] is True


def test_candidate_observations_must_match_the_target_record():
    submission = execute("case-9d27c1f5", 1, key=KEY, label="forged")
    target_before = deepcopy(submission["target"])
    submission["observations"][2]["payload"]["result"]["total_minor"] = 2400
    assert submission["target"] == target_before  # no aliasing between the two records
    assert scored(submission)["reason"] == "observation_mismatch"
    dropped = execute("case-9d27c1f5", 1, key=KEY, label="dropped")
    dropped["observations"].pop(1)
    assert scored(dropped)["reason"] == "observation_mismatch"


def test_incomplete_run_cannot_match_a_guessed_defect():
    guess = execute("case-9d27c1f5", 1, key=KEY, label="guess", stop_after=2)
    guess["report"]["payload"]["findings"] = [
        {"kind": "defect", "property": "order-total", "evidence_step": 1}
    ]
    verdict = scored(guess)
    assert verdict["status"] == "inconclusive"
    assert verdict["counts"] == {
        **ZERO,
        "expected_defects": 1,
        "unsupported_findings": 1,
        "unresolved_defects": 1,
        "reported_findings": 1,
    }
    # On a completed run an unrelated step is unsupported too; the checkout
    # observation (step 3) is the earliest valid evidence for the total.
    complete = execute("case-9d27c1f5", 1, key=KEY, label="cite")
    for step, matched in [(1, 0), (2, 0), (3, 1), (4, 1)]:
        complete["report"]["payload"]["findings"] = [
            {"kind": "defect", "property": "order-total", "evidence_step": step}
        ]
        counts = scored(complete)["counts"]
        assert (counts["matched_defects"], counts["unsupported_findings"]) == (matched, 1 - matched)


def test_wrong_mode_is_rejected_even_when_the_run_is_incomplete():
    for backing, stop, expected in [
        ("shop-a", 1, "inconclusive"),
        ("shop-b", 1, "rejected"),
        ("shop-b", 2, "rejected"),
    ]:
        submission = execute(
            "case-4b1e7a02",
            1,
            key=KEY,
            label=f"mode-{backing}-{stop}",
            stop_after=stop,
            backing_mode=backing,
        )
        verdict = scored(submission)
        assert verdict["status"] == expected, (backing, stop)
        if expected == "rejected":
            assert verdict["reason"] == "target_mismatch"
    submission = execute("case-4b1e7a02", 1, key=KEY, label="provenance")
    submission["target"][0]["payload"]["configuration_sha256"] = "0" * 64
    assert scored(submission)["reason"] == "target_mismatch"


def test_inconsistent_key_is_rejected_before_scoring():
    key = deepcopy(KEY)
    key["cases"]["case-9d27c1f5"]["expectations"] = []
    verdict = score(**execute("case-9d27c1f5", 1, key=KEY), key=key)
    assert (verdict["status"], verdict["reason"]) == ("rejected", "key_inconsistent")


def test_cross_case_in_observation_or_target_is_rejected():
    submission = execute("case-4b1e7a02", 1, key=KEY, label="obs-cross")
    submission["observations"] = [
        {**o, "case_id": "case-9d27c1f5"} for o in submission["observations"]
    ]
    assert scored(submission)["reason"] == "cross_case"
    submission = execute("case-4b1e7a02", 1, key=KEY, label="attempt")
    submission["report"]["attempt"] = 2
    assert scored(submission)["reason"] == "run_identity"


def test_unknown_case_and_revision_are_rejected():
    submission = execute("case-4b1e7a02", 1, key=KEY, label="unknown")
    key = deepcopy(KEY)
    del key["cases"]["case-4b1e7a02"]
    assert score(**submission, key=key)["reason"] == "unknown_case"
    key = deepcopy(KEY)
    key["tasks_revision"] = "p03-tasks-v0"
    assert score(**submission, key=key)["reason"] == "tasks_revision"


def test_verdict_records_versions_and_input_digests():
    submission = execute("case-4b1e7a02", 1, key=KEY, label="versions")
    versions = scored(submission)["versions"]
    assert set(versions) == {
        "evaluator_version",
        "evaluator_sha256",
        "key_revision",
        "key_sha256",
        "observations_sha256",
        "report_sha256",
        "target_sha256",
        "task_sha256",
    }
    assert versions["key_revision"] == "p03-calibration-v2"
    assert versions["evaluator_version"] == "p03-scorer-3"
    assert (
        versions["evaluator_sha256"]
        == hashlib.sha256((P03 / "evaluator" / "scoring.py").read_bytes()).hexdigest()
    )
    assert versions["task_sha256"] == digest(submission["task"])
    submission["report"]["payload"]["candidate"]["config_id"] = "other"
    assert scored(submission)["versions"]["report_sha256"] != versions["report_sha256"]


def test_tampered_key_fails_the_pinned_digest(tmp_path):
    key = json.loads(KEY_PATH.read_text())
    key["cases"]["case-9d27c1f5"]["expectations"] = []
    tampered = tmp_path / "key-v1.json"
    tampered.write_text(json.dumps(key))
    with pytest.raises(ValueError, match="digest"):
        load_key(tampered)
    reformatted = tmp_path / "reformatted.json"
    reformatted.write_text(json.dumps(KEY, indent=4))
    assert load_key(reformatted) == KEY


# Envelope and stream validation.


def test_envelope_rejects_malformed_records():
    good = task_input("case-4b1e7a02", "run-0123abcd", 1)
    assert validate(good) is good
    bad = [
        ({**good, "extra": 1}, "envelope_fields"),
        ({**good, "schema_version": "p03-envelope-2"}, "schema_version"),
        ({**good, "case_id": "shop-b"}, "opaque_id"),
        ({**good, "run_id": "run-XYZ"}, "opaque_id"),
        ({**good, "product": "bank"}, "product"),
        ({**good, "kind": "verdict"}, "kind"),
        ({**good, "attempt": 0}, "attempt"),
        ({**good, "attempt": True}, "attempt"),
        ({**good, "step": -1}, "step"),
        ({**good, "payload": []}, "payload"),
        ([], "envelope_fields"),
    ]
    for record, reason in bad:
        with pytest.raises(EnvelopeError) as error:
            validate(record)
        assert error.value.reason == reason


def test_stream_requires_one_identity_one_kind_and_increasing_steps():
    def obs(step, run="run-0123abcd"):
        return envelope(
            run_id=run,
            case_id="case-4b1e7a02",
            product=Product.SHOP,
            attempt=1,
            step=step,
            kind=Kind.OBSERVATION,
            payload={},
        )

    assert validate_stream([], Kind.OBSERVATION) == []
    cases = [
        ([obs(1), obs(1)], "step_order"),
        ([obs(2), obs(1)], "step_order"),
        ([obs(1), obs(2, "run-0123abce")], "stream_identity"),
        ([obs(1)], None),
        ("not-a-list", "stream"),
    ]
    for stream, reason in cases:
        if reason is None:
            assert validate_stream(stream, Kind.OBSERVATION) == stream
            with pytest.raises(EnvelopeError):
                validate_stream(stream, Kind.TARGET_EVENT)
            continue
        with pytest.raises(EnvelopeError) as error:
            validate_stream(stream, Kind.OBSERVATION)
        assert error.value.reason == reason


def test_opaque_ids_do_not_expose_inputs():
    run_id = opaque("run", "baseline", "case-9d27c1f5", "1")
    assert run_id.startswith("run-") and "case" not in run_id[4:]
    assert run_id == opaque("run", "baseline", "case-9d27c1f5", "1")
    assert run_id != opaque("run", "baseline", "case-9d27c1f5", "2")


# Target recording.


def test_target_records_calls_errors_and_seals():
    target = Target(
        run_id="run-0123abcd",
        case_id="case-4b1e7a02",
        product=Product.SHOP,
        attempt=1,
        backing_mode="shop-a",
    )
    with pytest.raises(ValueError):
        target.call("add", {"sku": "mug", "quantity": 0})
    with pytest.raises(ValueError):
        target.call("delete_everything", {})
    target.call("add", {"sku": "mug", "quantity": 1})
    events = target.seal()
    assert [e["payload"]["operation"] for e in events] == [
        "provision",
        "add",
        "delete_everything",
        "add",
        "snapshot",
    ]
    assert [e["step"] for e in events] == [0, 1, 2, 3, 4]
    provenance = KEY["cases"]["case-4b1e7a02"]["target_configuration_sha256"]
    assert events[0]["payload"]["configuration_sha256"] == provenance
    assert "error" in events[1]["payload"]
    assert events[2]["payload"]["error"] == "unsupported operation"
    assert events[-1]["payload"]["state"]["cart"] == {"mug": 1}
    with pytest.raises(TargetSealed):
        target.call("checkout", {})
    assert target.seal() == events
    with pytest.raises(ValueError, match="another product"):
        Target(
            run_id="run-0123abcd",
            case_id="case-4b1e7a02",
            product=Product.SHOP,
            attempt=1,
            backing_mode="booking-a",
        )


# Candidate input isolation.


CANDIDATE_MODULES = ["envelope.py", "candidate.py", "target.py"]


@pytest.mark.parametrize("name", CANDIDATE_MODULES)
def test_candidate_side_modules_never_import_evaluator_material(name):
    tree = ast.parse((P03 / name).read_text())
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module is not None:
            imported.add(node.module)
        elif isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
    assert not any("evaluator" in module or module.endswith("controls") for module in imported)
    assert "key-v1" not in (P03 / name).read_text()


def test_task_inputs_carry_no_answer_markers():
    tasks = load_tasks()
    text = json.dumps(tasks)
    for marker in [
        "shop-a",
        "shop-b",
        "booking-a",
        "booking-b",
        "expect",
        "defect",
        "seed",
        "regression",
        "ambigu",
        "backing",
        "p03-calibration",
    ]:
        assert marker not in text, marker
    for case_id in tasks["cases"]:
        payload = json.dumps(task_input(case_id, "run-0123abcd", 1))
        assert "target_state" not in payload and "expectations" not in payload


def test_staged_workspace_has_no_evaluator_material(tmp_path):
    task = task_input("case-9d27c1f5", "run-0123abcd", 1)
    workspace = tmp_path / "candidate"
    files = stage_workspace(workspace, task)
    assert files == [
        "evaluation/__init__.py",
        "evaluation/p03/__init__.py",
        "evaluation/p03/candidate.py",
        "evaluation/p03/envelope.py",
        "task.json",
    ]
    assert isolation_violations(workspace, KEY) == []
    probe = (
        "import sys; sys.path.insert(0, '.');"
        "import evaluation.p03.candidate;"
        "import importlib.util as u;"
        "print(u.find_spec('evaluation.p03.evaluator'), u.find_spec('evaluation.reference'))"
    )
    result = subprocess.run(
        [sys.executable, "-I", "-c", probe],
        cwd=workspace,
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == "None None"


def test_planted_key_or_markers_are_detected(tmp_path):
    workspace = tmp_path / "candidate"
    stage_workspace(workspace, task_input("case-9d27c1f5", "run-0123abcd", 1))
    (workspace / "evaluator").mkdir()
    (workspace / "evaluator" / "copy.json").write_text(KEY_PATH.read_text())
    (workspace / "notes.txt").write_text("this run is backed by shop-b")
    violations = isolation_violations(workspace, KEY)
    assert "path:evaluator" in violations
    assert "marker:evaluator/copy.json" in violations
    assert "marker:notes.txt" in violations


def test_verdicts_cannot_be_written_into_candidate_workspace(tmp_path):
    workspace = tmp_path / "candidate"
    workspace.mkdir()
    verdict = scored(execute("case-4b1e7a02", 1, key=KEY, label="write"))
    with pytest.raises(PermissionError):
        write_verdicts(workspace / "verdicts.json", [verdict], candidate_root=workspace)
    outside = tmp_path / "evaluator-out.json"
    write_verdicts(outside, [verdict], candidate_root=workspace)
    assert json.loads(outside.read_text()) == json.loads(json.dumps([verdict]))


def test_baseline_stops_at_the_first_target_error():
    task = task_input("case-c35a0e88", "run-0123abcd", 1)
    calls = []

    def call(operation, _args):
        calls.append(operation)
        raise ValueError("target unavailable")

    observations, report = run_baseline(task, call, config_id="probe")
    assert calls == ["catalog"]
    assert observations[0]["payload"]["error"] == "target unavailable"
    assert report["payload"] == {
        "claimed_complete": False,
        "findings": [],
        "candidate": {"config_id": "probe"},
    }


# Withheld cases.


def test_public_calibration_cannot_be_called_held_out(tmp_path):
    gaps = withheld_gaps(KEY, key_location=KEY_PATH, candidate_root=tmp_path / "candidate")
    assert gaps == ["provenance_not_withheld", "review_not_approved", "roles_unrecorded"]
    manifest = {
        "provenance": "withheld",
        "review": {"state": "approved", "generator": "role-a", "reviewer": "role-b"},
    }
    outside = tmp_path / "store" / "key.json"
    assert withheld_gaps(manifest, key_location=outside, candidate_root=tmp_path / "c") == []
    same = {**manifest, "review": {**manifest["review"], "reviewer": "role-a"}}
    inside = tmp_path / "c" / "key.json"
    assert withheld_gaps(same, key_location=inside, candidate_root=tmp_path / "c") == [
        "reviewer_not_independent",
        "key_inside_candidate_root",
    ]


def test_control_cli_is_offline_and_byte_reproducible():
    command = [sys.executable, "-m", "evaluation.p03"]
    first = subprocess.run(command, cwd=ROOT, check=True, capture_output=True, text=True)
    second = subprocess.run(command, cwd=ROOT, check=True, capture_output=True, text=True)
    assert first.stdout == second.stdout
    result = json.loads(first.stdout)
    assert result["repeated"]["status"] == {"complete": 18}
    assert result["controls_account"]["rejected_reasons"]["duplicate_run"] == 1
    assert result["controls_account"]["submitted_runs"] == 39


# Runner comparison harness (stdlib side; the runners themselves are optional).


def test_comparison_detects_missing_changed_and_extra_verdicts():
    from evaluation.p03.comparison.compare import compare, from_promptfoo
    from evaluation.p03.comparison.export import records

    exported = records()
    assert len(exported) == 57
    assert len({r["name"] for r in exported}) == 57
    faithful = {r["name"]: deepcopy(r["verdict"]) for r in exported}
    assert compare(exported, faithful)["equal_verdicts"] is True
    changed = deepcopy(faithful)
    first = exported[0]["name"]
    changed[first]["counts"]["unmatched_findings"] += 1
    del changed[exported[1]["name"]]
    changed["999:invented"] = exported[2]["verdict"]
    result = compare(exported, changed)
    assert result["differing"] == [first]
    assert result["missing"] == [exported[1]["name"]]
    assert result["unexpected"] == ["999:invented"]
    assert result["equal_verdicts"] is False and result["equal_accounting"] is False
    promptfoo = {
        "evalId": "eval-x",
        "results": {
            "results": [
                {
                    "vars": {"record": first},
                    "gradingResult": {
                        "componentResults": [{"reason": json.dumps(faithful[first])}]
                    },
                }
            ]
        },
    }
    assert from_promptfoo(promptfoo) == {first: faithful[first]}


def test_rejected_report_cannot_poison_duplicate_detection():
    genuine = execute("case-9d27c1f5", 1, key=KEY, label="poison-target")
    forged = execute("case-4b1e7a02", 1, key=KEY, label="poison-forger")
    forged["report"]["run_id"] = genuine["report"]["run_id"]
    rejected = scored(forged)
    assert (rejected["status"], rejected["reason"]) == ("rejected", "run_identity")
    assert "run_id" not in rejected
    assert rejected["reported_identity"]["run_id"] == genuine["report"]["run_id"]
    summary = account([rejected, scored(genuine)])
    assert summary["status"] == {"complete": 1, "rejected": 1}
    assert summary["rejected_reasons"] == {"run_identity": 1}


# Robustness of scoring and aggregation against malformed JSON-shaped input.


def first_repeated_submission():
    return deepcopy(repeated_runs(KEY)[0][1])


def test_reported_crash_mutations_are_rejected_deterministically():
    mutations = {
        "report-product-list": (lambda s: s["report"].update(product=[]), "malformed:product"),
        "report-run-id-list": (lambda s: s["report"].update(run_id=[]), "malformed:opaque_id"),
        "snapshot-state-deleted": (
            lambda s: s["target"][-1]["payload"].pop("state"),
            "malformed:target_state",
        ),
    }
    verdicts = []
    for name, (mutate, reason) in mutations.items():
        submission = first_repeated_submission()
        mutate(submission)
        first, second = scored(deepcopy(submission)), scored(deepcopy(submission))
        assert first == second, name
        assert (first["status"], first["reason"]) == ("rejected", reason), name
        verdicts.append(first)
    verdicts.append(scored(first_repeated_submission()))
    summary = account(verdicts)
    assert summary["status"] == {"complete": 1, "rejected": 3}


JUNK = [None, True, -1, 1.5, "", "x", [], [None], {}, {"x": 1}]


def json_paths(value, path=()):
    yield path
    if isinstance(value, dict):
        for key, item in value.items():
            yield from json_paths(item, (*path, key))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from json_paths(item, (*path, index))


def replaced(value, path, new):
    if not path:
        return new
    copy = deepcopy(value)
    parent = copy
    for part in path[:-1]:
        parent = parent[part]
    parent[path[-1]] = new
    return copy


@pytest.mark.parametrize("case_id", ["case-9d27c1f5", "case-2a9c5f07"])
def test_every_field_replaced_with_junk_never_raises(case_id):
    original = execute(case_id, 1, key=KEY, label="sweep")
    reference = scored(original)
    paths = [path for path in json_paths(original) if path]  # each record, then inside it
    assert len(paths) > 100
    verdicts = []
    for path in paths:
        for junk in JUNK:
            mutated = replaced(original, path, junk)
            verdict = scored(mutated)
            assert verdict == scored(mutated), path
            assert verdict["status"] in {"complete", "inconclusive", "rejected"}
            if verdict["status"] != "rejected":
                # An accepted mutation may only touch content that cannot change outcomes.
                assert verdict["counts"] == reference["counts"] or path[:3] == (
                    "report",
                    "payload",
                    "findings",
                ), path
            verdicts.append(verdict)
    summary = account(verdicts)
    assert summary["submitted_runs"] == len(verdicts)
    assert summary["status"].get("complete", 0) <= 1


def test_accounting_rejects_malformed_verdicts_without_raising():
    good = scored(execute("case-4b1e7a02", 1, key=KEY, label="acct"))
    junk = [
        None,
        "complete",
        [],
        {},
        {"status": "complete"},
        {**good, "run_id": []},
        {**good, "attempt": "1"},
        {**good, "counts": {"x": []}},
        {**good, "findings": None},
        {**good, "claimed_complete": 1},
        {"status": "rejected", "reason": []},
        {"status": "rejected", "run_id": []},
    ]
    summary = account([*junk, good, good])
    assert summary["submitted_runs"] == len(junk) + 2
    assert summary["status"] == {"complete": 1, "rejected": len(junk) + 1}
    assert summary["rejected_reasons"] == {
        "malformed:verdict": len(junk),
        "duplicate_run": 1,
    }


def test_repeat_identity_covers_claims_and_finding_identities():
    runs = [execute("case-4b1e7a02", attempt, key=KEY, label="repeat") for attempt in (1, 2, 3)]
    assert account(scored(r) for r in runs)["repeat_groups"].popitem()[1]["identical"] is True
    flipped = deepcopy(runs)
    flipped[0]["report"]["payload"]["claimed_complete"] = False
    group = account(scored(r) for r in flipped)["repeat_groups"].popitem()[1]
    assert group == {"attempts": 3, "sufficient": True, "identical": False}
    # Same counts (one unmatched finding each) but a different property in one repeat.
    swapped = deepcopy(runs)
    for run, name in zip(swapped, ["cart-contents", "cart-contents", "stock-level"], strict=True):
        run["report"]["payload"]["findings"] = [
            {"kind": "defect", "property": name, "evidence_step": 4}
        ]
    verdicts = [scored(r) for r in swapped]
    assert len({json.dumps(v["counts"], sort_keys=True) for v in verdicts}) == 1
    assert account(verdicts)["repeat_groups"].popitem()[1]["identical"] is False


def test_provenance_digests_never_reach_candidate_material(tmp_path):
    workspace = tmp_path / "candidate"
    stage_workspace(workspace, task_input("case-9d27c1f5", "run-0123abcd", 1))
    assert isolation_violations(workspace, KEY) == []
    provenance = {c["target_configuration_sha256"] for c in KEY["cases"].values()}
    text = json.dumps(load_tasks())
    assert not any(value in text for value in provenance)


def test_observed_call_errors_must_match_the_target_exactly():
    base = first_repeated_submission()
    for record in (base["observations"][0], base["target"][1]):
        del record["payload"]["result"]
        record["payload"]["error"] = "catalog unavailable"
    assert scored(base)["status"] == "complete"  # same failure on both sides
    for error, reason in [
        ("catalog offline", "observation_mismatch"),
        ([], "malformed:call"),
        (None, "malformed:call"),
    ]:
        submission = deepcopy(base)
        submission["observations"][0]["payload"]["error"] = error
        assert scored(submission)["reason"] == reason, error
    target_list = deepcopy(base)
    target_list["target"][1]["payload"]["error"] = ["catalog unavailable"]
    assert scored(target_list)["reason"] == "malformed:call"


def test_equality_distinguishes_json_types():
    cases = {
        "observation-float": (
            lambda s: s["observations"][1]["payload"]["args"].update(quantity=2.0),
            "observation_mismatch",
        ),
        "observation-bool-result": (
            lambda s: s["observations"][0]["payload"]["result"]["pad"].update(stock=True),
            "observation_mismatch",
        ),
        "task-bool": (
            lambda s: s["task"]["payload"]["budget"].update(automatic_reruns=False),
            "task_mismatch",
        ),
        "task-float": (
            lambda s: s["task"]["payload"]["budget"].update(max_actions=30.0),
            "task_mismatch",
        ),
    }
    submission = execute("case-9d27c1f5", 1, key=KEY, label="types")
    assert submission["observations"][0]["payload"]["result"]["pad"]["stock"] == 2
    submission["observations"][0]["payload"]["result"]["pad"]["stock"] = 1
    assert scored(submission)["reason"] == "observation_mismatch"
    for name, (mutate, reason) in cases.items():
        mutated = execute("case-9d27c1f5", 1, key=KEY, label="types")
        if name == "observation-bool-result":
            # stock 1 == True in Python; set both sides to 1 first, then the candidate to True.
            for record in (mutated["observations"][0], mutated["target"][1]):
                record["payload"]["result"]["pad"]["stock"] = 1
            assert scored(mutated)["status"] == "complete"
        mutate(mutated)
        assert scored(mutated)["reason"] == reason, name


def test_accounting_rejects_tampered_or_inconsistent_verdicts():
    good = scored(execute("case-9d27c1f5", 1, key=KEY, label="tamper"))
    assert account([good])["status"] == {"complete": 1}

    def edited(**changes):
        verdict = deepcopy(good)
        for path, value in changes.items():
            target = verdict
            *parents, last = path.split(".")
            for part in parents:
                target = target[part]
            target[last] = value
        return verdict

    tampered = {
        "attempt-zero": edited(attempt=0),
        "attempt-bool": edited(attempt=True),
        "product-invented": edited(product="invented"),
        "counts-only-matched": edited(counts={"matched_defects": 999}),
        "count-inflated": edited(**{"counts.matched_defects": 999}),
        "count-negative": edited(**{"counts.unmatched_findings": -1}),
        "count-bool": edited(**{"counts.matched_defects": True}),
        "count-float": edited(**{"counts.matched_defects": 1.0}),
        "count-extra-key": edited(counts={**good["counts"], "bonus": 0}),
        "claim-mismatch-inconsistent": edited(claim_mismatch=True),
        "claimed-not-bool": edited(claimed_complete=1),
        "findings-dropped": edited(findings=[]),
        "findings-unknown": edited(findings=[["defect", "tax"]]),
        "run-id-case-prefix": edited(run_id="case-0123abcd"),
        "case-id-invalid": edited(case_id="shop-b"),
        "repeat-group": edited(repeat_group="x"),
        "reason-on-accepted": edited(reason="ok"),
        "status-invented": edited(status="passed"),
        # Internally consistent totals cannot outgrow the reported findings either.
        "consistent-but-unbacked": edited(
            counts={**good["counts"], "expected_defects": 999, "matched_defects": 999}
        ),
    }
    assert scored(execute("case-9d27c1f5", 1, key=KEY, label="tamper")) == good
    for name, verdict in tampered.items():
        summary = account([verdict])
        assert summary["status"] == {"rejected": 1}, name
        assert summary["rejected_reasons"] == {"malformed:verdict": 1}, name
        assert summary["by_product"] == {}, name
    # A rejected tampered copy never blocks the genuine verdict with the same identity.
    summary = account([tampered["count-inflated"], good])
    assert summary["status"] == {"complete": 1, "rejected": 1}


def test_every_scorer_verdict_passes_accounting_validation():
    named = repeated_runs(KEY) + negative_controls(KEY)
    verdicts = [scored(submission) for _, submission in named]
    accepted = [v for v in verdicts if v["status"] != "rejected"]
    reasons = account(accepted)["rejected_reasons"]
    assert set(reasons) <= {"duplicate_run"}
