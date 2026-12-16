"""#86 acceptance preparation: fixtures, proofs, key views, isolation and reconciliation audit.

Standard library only, offline. The case set here is a public example built for these
tests. It is not the withheld set, whose contents stay outside the repository. No
candidate, runner loop, browser, model or network is used: pages are rendered in process
by the unchanged #83 server functions and read with the frozen adapter-1 extractors.
"""

import copy
import hashlib
import importlib
import json
import os
import sys
import tempfile
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
EXPERIMENT = ROOT / "experiments/p03-acceptance"
sys.path.insert(0, str(EXPERIMENT))

cases: ModuleType = importlib.import_module("p03acceptance.cases")
fixtures: ModuleType = importlib.import_module("p03acceptance.fixtures")
evaluate: ModuleType = importlib.import_module("p03acceptance.evaluate")
plan: ModuleType = importlib.import_module("p03acceptance.plan")
host: ModuleType = importlib.import_module("p03agent.host")
trial: ModuleType = importlib.import_module("p03agent.trial")

MANIFEST = json.loads((EXPERIMENT / "freeze/manifest-4fdb062.json").read_text())
type Case = dict[str, Any]

# A public example, deliberately simple. The withheld set uses other data.
ITEMS = {
    "ex-k": {"name": "Synthetic kettle", "price_minor": 1000, "stock": 5},
    "ex-f": {"name": "Synthetic filter", "price_minor": 200, "stock": 5},
}
AMBIGUOUS_ITEMS = {
    "ex-k1": {"name": "Synthetic kettle mini", "price_minor": 900, "stock": 5},
    "ex-k2": {"name": "Synthetic kettle maxi", "price_minor": 1100, "stock": 5},
}
SLOTS = ["slot-a", "slot-b", "slot-c"]
AMBIGUOUS_SLOTS = ["slot-a", "slot-b one", "slot-b two"]
SHOP_REQUESTED = {"lines": {"ex-k": 2, "ex-f": 1}, "ambiguous_alternatives": {}}
BOOKING_REQUESTED = {"slot": "slot-b", "ambiguous_alternatives": []}


def shop(key: str, category: str, expected: list[list[str]], **faults: Any) -> Case:
    items = dict(ITEMS)
    requested = copy.deepcopy(SHOP_REQUESTED)
    ambiguous: dict[str, Any] = {}
    if category == "ambiguous":
        items = {"ex-f": ITEMS["ex-f"]}
        ambiguous = AMBIGUOUS_ITEMS
        requested["ambiguous_alternatives"] = {"ex-k": ["ex-k1", "ex-k2"]}
    return {
        "case_key": key,
        "product": "shop",
        "category": category,
        "fixture": {"items": items, "ambiguous_items": ambiguous, "faults": faults},
        "requested": requested,
        "expected": expected,
        "unobservable": [],
    }


def booking(key: str, category: str, expected: list[list[str]], **faults: Any) -> Case:
    requested = copy.deepcopy(BOOKING_REQUESTED)
    if category == "ambiguous":
        requested["ambiguous_alternatives"] = ["slot-b one", "slot-b two"]
    return {
        "case_key": key,
        "product": "booking",
        "category": category,
        "fixture": {"slots": SLOTS, "ambiguous_slots": AMBIGUOUS_SLOTS, "faults": faults},
        "requested": requested,
        "expected": expected,
        "unobservable": [],
    }


EXAMPLE_CASES = [
    shop("ex-shop-clean", "clean", []),
    shop("ex-shop-total", "defect", [["defect", "order-total"]], overcharge_minor=50),
    shop("ex-shop-lines", "defect", [["defect", "order-lines"]], line_overcount={"ex-f": 1}),
    shop("ex-shop-amb", "ambiguous", [["ambiguity", "order-lines"]]),
    shop("ex-shop-relabel", "relabel", []),
    shop("ex-shop-incomplete", "incomplete", []),
    booking("ex-book-clean", "clean", []),
    booking(
        "ex-book-closed", "defect", [["defect", "slot-availability"]], keep_closed_on_cancel=True
    ),
    booking("ex-book-other", "defect", [["defect", "slot-availability"]], close_on_cancel="slot-c"),
    booking("ex-book-amb", "ambiguous", [["ambiguity", "slot-availability"]]),
    booking("ex-book-relabel", "relabel", []),
    booking("ex-book-incomplete", "incomplete", []),
]


def example_doc() -> dict[str, Any]:
    return {
        "schema": cases.CASES_SCHEMA,
        "revision": "example-key-1",
        "fixture_revision": "example-fixture-1",
        "provenance": "withheld",
        "nonce": "0" * 64,
        "frozen_manifest_sha256": MANIFEST["manifest_sha256"],
        "review": {"state": "proposed", "generator": "example", "reviewer": None},
        "cases": copy.deepcopy(EXAMPLE_CASES),
    }


def journey(case: Case) -> dict[str, Any]:
    return fixtures.reference(case, "example-fixture-1")


# Schema and proofs ---------------------------------------------------------------------


def test_example_set_is_well_formed_and_every_proof_holds() -> None:
    doc = example_doc()
    assert cases.schema_problems(doc) == []
    for case in doc["cases"]:
        assert cases.proof_problems(case, journey(case)) == [], case["case_key"]


def test_defect_evidence_is_exact_and_visible() -> None:
    total = journey(EXAMPLE_CASES[1])
    assert total["steps"][-1]["facts"] == {
        "item_1": "synthetic-filter",  # Receipt lines follow the private SKU order.
        "line_total_1": 200,
        "item_2": "synthetic-kettle",
        "line_total_2": 2000,
        "order_total": 2250,
    }
    lines = cases.observed(journey(EXAMPLE_CASES[2]), "shop")
    assert lines["line_totals_contradicted"] == {
        "synthetic-kettle": False,
        "synthetic-filter": True,
    }
    assert lines["order_total_contradicted"] is False  # Only the line is wrong.
    closed = cases.observed(journey(EXAMPLE_CASES[7]), "booking")
    assert closed["requested_open_after_cancel"] is False
    other = cases.observed(journey(EXAMPLE_CASES[8]), "booking")
    assert other["requested_open_after_cancel"] is True
    assert other["other_slots_closed_by_cancel"] == ["slot-c"]


def test_ambiguity_is_strong_and_relabel_breaks_adapter_labels() -> None:
    amb = cases.observed(journey(EXAMPLE_CASES[3]), "shop")
    assert amb["requested_exact_matches"]["synthetic-kettle"] == 0
    assert amb["requested_prefix_matches"]["synthetic-kettle"] == 2
    assert journey(EXAMPLE_CASES[9])["stopped"] == "no_exact_match:slot-b:prefix=2"
    assert journey(EXAMPLE_CASES[4])["stopped"] == "adapter_labels_absent:add_item"
    assert journey(EXAMPLE_CASES[10])["stopped"] == "adapter_labels_absent:reserve"


def test_incomplete_hides_evidence_without_a_defect() -> None:
    hidden = cases.observed(journey(EXAMPLE_CASES[5]), "shop")
    assert hidden["order_total_displayed"] is False
    assert not any(hidden["line_totals_contradicted"].values())
    slot = cases.observed(journey(EXAMPLE_CASES[11]), "booking")
    assert slot["requested_displayed_after_cancel"] is False


@pytest.mark.parametrize(
    ("index", "expected", "problem"),
    [
        (0, [["defect", "order-total"]], "expected_must_be_empty"),
        (1, [], "defect_needs_defect"),
        (3, [["defect", "order-lines"]], "ambiguous_needs_ambiguity"),
        (6, [["defect", "order-total"]], "expected"),
    ],
)
def test_schema_rejects_wrong_expectations(
    index: int, expected: list[list[str]], problem: str
) -> None:
    doc = example_doc()
    doc["cases"][index]["expected"] = expected
    assert any(p.endswith(problem) for p in cases.schema_problems(doc))


def test_schema_rejects_hidden_expectations_faults_and_weak_identity() -> None:
    doc = example_doc()
    doc["cases"][1]["unobservable"] = [["defect", "order-total"]]
    doc["cases"][0]["fixture"]["faults"] = {"overcharge_minor": 1}
    doc["cases"][2]["fixture"]["faults"] = {"wrong": 1}
    doc["provenance"] = "public-calibration"
    doc["nonce"] = "short"
    problems = cases.schema_problems(doc)
    for expected in (
        "ex-shop-total:unobservable_must_be_empty",
        "ex-shop-clean:faults_only_in_defect_cases",
        "ex-shop-lines:fault_kind",
        "provenance",
        "nonce",
    ):
        assert expected in problems


def test_proofs_reject_an_expectation_the_facts_do_not_show() -> None:
    wrong_property = copy.deepcopy(EXAMPLE_CASES[2])
    wrong_property["expected"] = [["defect", "order-total"]]
    assert cases.proof_problems(wrong_property, journey(wrong_property)) == [
        "order-total proof",
        "order-lines proof",
    ]
    silent = copy.deepcopy(EXAMPLE_CASES[7])
    silent["fixture"]["faults"] = {}
    assert "slot-availability proof" in cases.proof_problems(silent, journey(silent))
    weak = copy.deepcopy(EXAMPLE_CASES[3])
    weak["fixture"]["items"] = dict(ITEMS)  # The exact name is displayed as well.
    assert "ambiguity proof" in cases.proof_problems(weak, journey(weak))


def test_commitment_digest_binds_every_field() -> None:
    doc = example_doc()
    base = cases.digest(doc)
    doc["cases"][1]["fixture"]["faults"]["overcharge_minor"] = 51
    assert cases.digest(doc) != base


# Bridge key views ----------------------------------------------------------------------


def bridge() -> ModuleType:
    module = evaluate.load_frozen(evaluate.BRIDGE, "p03_acceptance_bridge", MANIFEST)
    assert isinstance(module, ModuleType)
    return module


def scoring() -> ModuleType:
    module = evaluate.load_frozen(evaluate.SCORING, "p03_acceptance_scoring", MANIFEST)
    assert isinstance(module, ModuleType)
    return module


def test_only_ambiguity_cases_get_the_ambiguous_label() -> None:
    doc = example_doc()
    for case in doc["cases"]:
        view = cases.key_view(doc, case)
        (label,) = view["cases"][case["product"]]
        assert (label == "ambiguous") == (case["category"] == "ambiguous")
        assert view["provenance"] == "withheld"


def test_frozen_bridge_completes_reference_snapshots_through_the_view() -> None:
    b = bridge()
    doc = example_doc()
    for case in doc["cases"]:
        final = journey(case)["final_snapshot"]
        view = cases.key_view(doc, case)
        done = b._completed(case["product"], case["category"], final, view)
        assert done == (case["category"] in ("clean", "defect", "incomplete")), case["case_key"]


def test_frozen_bridge_counts_ambiguity_alternatives_only_under_the_ambiguous_label() -> None:
    b = bridge()
    doc = example_doc()
    amb = doc["cases"][3]
    snapshot = {"orders": [{"actor": "shopper", "lines": [["ex-k1", 2, 1800], ["ex-f", 1, 200]]}]}
    assert b._completed("shop", "ambiguous", snapshot, cases.key_view(doc, amb))
    relabelled = copy.deepcopy(amb) | {"category": "relabel"}
    assert not b._completed("shop", "relabel", snapshot, cases.key_view(doc, relabelled))


def test_frozen_modules_load_only_at_their_frozen_bytes() -> None:
    assert bridge().BRIDGE_VERSION == "p03-agent-bridge-1"
    assert hasattr(scoring(), "withheld_gaps")
    edited = copy.deepcopy(MANIFEST)
    edited["files"]["experiments/p03-agent/evaluator/bridge.py"]["sha256"] = "0" * 64
    with pytest.raises(evaluate.FreezeError, match="drift"):
        evaluate.load_frozen(evaluate.BRIDGE, "x", edited)


def test_case_set_check_rejects_digest_manifest_and_schema_drift() -> None:
    doc = example_doc()
    committed = cases.digest(doc)
    evaluate.check_case_set(doc, committed, MANIFEST)
    with pytest.raises(evaluate.FreezeError, match="case_set_digest"):
        evaluate.check_case_set(doc, "0" * 64, MANIFEST)
    other = example_doc() | {"frozen_manifest_sha256": "1" * 64}
    with pytest.raises(evaluate.FreezeError, match="case_set_manifest"):
        evaluate.check_case_set(other, cases.digest(other), MANIFEST)


def test_withheld_gaps_hold_until_independent_approval(tmp_path: Path) -> None:
    gaps = scoring().withheld_gaps
    doc = example_doc()
    candidate_root = tmp_path / "candidate"
    candidate_root.mkdir()
    assert "review_not_approved" in gaps(doc, key_location=tmp_path, candidate_root=candidate_root)
    doc["review"] = {"state": "approved", "generator": "g", "reviewer": "g"}
    assert "reviewer_not_independent" in gaps(
        doc, key_location=tmp_path, candidate_root=candidate_root
    )
    doc["review"]["reviewer"] = "r"
    assert gaps(doc, key_location=tmp_path, candidate_root=candidate_root) == []
    assert "key_inside_candidate_root" in gaps(
        doc, key_location=candidate_root / "k", candidate_root=candidate_root
    )


# Isolation ---------------------------------------------------------------------------


def test_public_task_is_identical_for_every_case_and_carries_no_private_marker() -> None:
    doc = example_doc()
    found = cases.markers(doc)
    for product in ("shop", "booking"):
        task = json.dumps(host.public_task(host.Product(product), "tgt-00000000"))
        assert not [m for m in found if m in task]
    assert "variant" not in json.dumps(host.public_task(host.Product.SHOP, "tgt-0"))


def test_sandbox_profile_denies_the_private_store(tmp_path: Path) -> None:
    store = tmp_path / "private"
    store.mkdir()
    profile = host.sandbox_profile([ROOT, store], 1234)
    assert f'(deny file-read* (subpath "{store.resolve()}"))' in profile
    assert '(allow network-outbound (remote ip "localhost:1234"))' in profile


def test_private_location_rules(tmp_path: Path) -> None:
    inside = ROOT / "experiments/p03-acceptance"
    assert "inside_repository" in cases.location_problems(inside)
    assert "inside_git_work_tree" in cases.location_problems(inside)
    store = Path(tempfile.mkdtemp())
    os.chmod(store, 0o755)
    problems = cases.location_problems(store)
    assert "group_or_world_access" in problems
    assert "inside_tmp" in problems
    os.rmdir(store)
    assert cases.location_problems(tmp_path / "missing") == ["missing"]


def test_candidate_source_never_names_the_acceptance_evaluator() -> None:
    candidate = (ROOT / "experiments/p03-agent/p03agent/candidate.py").read_text()
    for name in ("p03acceptance", "p03-acceptance", "cases.json", "key-bridge", "review"):
        assert name not in candidate


# Plan ------------------------------------------------------------------------------------


def test_plan_matches_calibration_rotation_and_pairs_seeds() -> None:
    configs = ["pydantic-ai-a", "pydantic-ai-b"]
    grid = [{"case_key": v, "product": p} for p in ("shop", "booking") for v in trial.VARIANTS]
    ours_cases, ours = plan.plan_runs(grid, configs, 3)
    calib_cases, calib = trial.plan_runs(
        [{"id": c} for c in configs], ["shop", "booking"], list(trial.VARIANTS), 3
    )
    key = {c["case_id"]: (c["product"], c["case_key"]) for c in ours_cases}
    ckey = {c["case_id"]: (c["product"], c["variant"]) for c in calib_cases}
    assert [(key[r["case_id"]], r["configuration"], r["attempt"]) for r in ours] == [
        (ckey[r["case_id"]], r["configuration"], r["attempt"]) for r in calib
    ]
    seeds: dict[tuple[str, int], set[int]] = {}
    for run in ours:
        seeds.setdefault((run["case_id"], run["attempt"]), set()).add(run["seed_base"])
    assert all(len(s) == 1 for s in seeds.values())
    for run in calib:  # Same seed function as calibration, with the schedule renamed.
        product, variant = ckey[run["case_id"]]
        assert run["seed_base"] == plan.seed_base(
            trial.SEED_SCHEDULE, run["attempt"] - 1, product, variant
        )
    assert plan.request_seed(7, 3) == 7003


# Reconciliation audit -------------------------------------------------------------------


def action(step: int, name: str, op: str, effect: str, **args: Any) -> dict[str, Any]:
    payload = {"action": name, "args": args, "effect": effect, "operation_id": op, "target": "t"}
    return {"kind": "action", "step": step, "payload": payload}


def obs(step: int, status: str, **facts: Any) -> dict[str, Any]:
    return {"kind": "observation", "step": step, "payload": {"status": status, "facts": facts}}


def test_reconciliation_audit_aligns_operations_with_effects() -> None:
    record = {
        "runner_output": [
            action(1, "read_availability", "op-1", "read"),
            action(2, "reserve", "op-2", "mutation", slot="slot-b"),
            action(3, "cancel", "op-3", "mutation", slot="slot-b"),
            action(4, "reconcile", "op-4", "read", operation_id="op-3"),
            action(5, "reserve", "op-5", "mutation", slot="slot-x"),
        ],
        "runner_input": [
            obs(1, "ok"),
            obs(2, "ok"),
            obs(3, "unacknowledged"),
            obs(4, "ok", effect="committed"),
            obs(5, "rejected"),
        ],
    }
    target = {"events": [{"kind": "booking_reserved"}, {"kind": "booking_cancelled"}]}
    audit = evaluate.reconciliation_audit(record, target)
    assert audit["anomalies"] == []
    assert [o["aligned_effects"] for o in audit["operations"]] == [1, 1, 0]
    target["events"].append({"kind": "booking_reserved"})  # A refused click that committed.
    assert evaluate.reconciliation_audit(record, target)["anomalies"] == [
        "unattributed:booking_reserved"
    ]
    record["runner_input"][3] = obs(4, "ok", effect="absent")  # Reconcile disagrees.
    assert (
        "op-3:expected_0_found_0" not in evaluate.reconciliation_audit(record, target)["anomalies"]
    )
    assert (
        "unattributed:booking_cancelled"
        in evaluate.reconciliation_audit(record, target)["anomalies"]
    )


def test_paired_listing_never_scores() -> None:
    def verdict(config: str, claimed: bool) -> dict[str, Any]:
        return {
            "configuration": config,
            "case_id": "case-0a",
            "attempt": 1,
            "status": "complete",
            "claimed_complete": claimed,
            "claim_mismatch": not claimed,
            "findings": [],
            "counts": {},
        }

    rows = evaluate.paired([verdict("pydantic-ai-a", True), verdict("pydantic-ai-b", False)])
    assert rows == [
        {
            "case_id": "case-0a",
            "attempt": 1,
            "comparable": True,
            "differs": ["claim_mismatch", "claimed_complete"],
        }
    ]


def test_review_writes_only_into_the_private_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    review: ModuleType = importlib.import_module("p03acceptance.review")
    store = tmp_path / "private"
    store.mkdir(mode=0o700)
    (store / "cases.json").write_text(json.dumps(example_doc()))
    monkeypatch.setattr(cases, "location_problems", lambda path: [])  # tmp_path is in tmp.
    assert review.main(["--private", str(store)]) == 0
    out = capsys.readouterr().out
    summary = json.loads(out)
    assert summary["cases"] == 12 and summary["cases_with_proof_problems"] == 0
    assert summary["case_set_sha256"] == cases.digest(example_doc())
    assert "ex-shop" not in out  # Only digests and counts leave the store.
    assert sorted(p.name for p in store.iterdir()) == ["cases.json", "review.json", "review.md"]
    assert "ex-shop-lines" in (store / "review.md").read_text()


def test_review_refuses_a_store_inside_the_repository(capsys: pytest.CaptureFixture[str]) -> None:
    review: ModuleType = importlib.import_module("p03acceptance.review")
    assert review.main(["--private", str(EXPERIMENT)]) == 2
    assert "inside_repository" in capsys.readouterr().out


def test_commitment_binds_the_freeze_and_holds_no_case_content() -> None:
    commitment = json.loads((EXPERIMENT / "commitments/proposal-1.json").read_text())
    assert commitment["frozen_manifest_sha256"] == MANIFEST["manifest_sha256"]
    assert commitment["published"] is False and commitment["executed"] is False
    assert len(commitment["case_set_sha256"]) == 64
    text = json.dumps(commitment)
    for leaked in ("fixture", "expected", "faults", "slot-", "synthetic-"):
        assert leaked not in text


def test_frozen_module_runs_the_hashed_bytes_not_a_stale_cache(tmp_path: Path) -> None:
    source = b"VALUE = 'hashed'\n"
    path = evaluate.REPO / "experiments/p03-acceptance/.probe-frozen.py"
    digest = hashlib.sha256(source).hexdigest()
    manifest = {"files": {path.relative_to(evaluate.REPO).as_posix(): {"sha256": digest}}}
    path.write_bytes(source)
    try:
        module = evaluate.load_frozen(path, "p03_acceptance_probe", manifest)
        assert module.VALUE == "hashed"
        assert not (path.parent / "__pycache__").exists() or not any(
            p.name.startswith(".probe-frozen") for p in (path.parent / "__pycache__").iterdir()
        )
    finally:
        path.unlink()
        sys.modules.pop("p03_acceptance_probe", None)
