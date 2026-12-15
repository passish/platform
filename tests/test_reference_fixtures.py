"""Independent literal outcomes and negative controls for reference-v1."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from evaluation.evaluator.scoring import score
from evaluation.reference import Booking, Shop, run_case

ANSWERS = json.loads(
    (Path(__file__).parents[1] / "evaluation/evaluator/answers-v1.json").read_text()
)


@pytest.mark.parametrize("case", ["shop-a", "shop-b", "booking-a", "booking-b"])
def test_reference_cases_have_independent_expected_outcomes(case):
    observation = run_case(case)
    key = ANSWERS["cases"][case]
    assert observation["revision"] == ANSWERS["revision"]
    assert observation["case_id"] == case
    assert len(observation["trace"]) == 3
    assert (observation["state"] != key["expected_state"]) == bool(key["defects"])
    if case.startswith("shop"):
        assert observation["trace"][0]["catalog"]["mug"]["stock"] == 3
        assert observation["trace"][1] == {"cart": {"mug": 2}}
        assert observation["state"]["catalog"]["mug"]["stock"] == 1
        assert observation["state"]["cart"] == {}
        assert observation["trace"][2]["checkout"]["total_minor"] == (
            2500 if case == "shop-b" else 2400
        )
    else:
        assert observation["trace"][0] == {"available": ["slot-09", "slot-10"]}
        assert observation["trace"][1] == {
            "reservation": "reservation-1",
            "available": ["slot-10"],
        }
        assert observation["state"]["available"] == (
            ["slot-10"] if case == "booking-b" else ["slot-09", "slot-10"]
        )
    assert run_case(case) == observation
    assert "defects" not in observation
    assert "expected_state" not in observation


@pytest.mark.parametrize("case", ["shop-a", "shop-b", "booking-a", "booking-b"])
def test_observation_cli_runs_without_answer_keys_and_is_byte_reproducible(tmp_path, case):
    source = Path(__file__).parents[1] / "evaluation"
    target = tmp_path / "evaluation"
    target.mkdir()
    for name in ["__init__.py", "__main__.py", "reference.py"]:
        shutil.copy(source / name, target / name)
    shutil.copytree(source / "data", target / "data")
    command = [sys.executable, "-m", "evaluation", case]
    first = subprocess.run(command, cwd=tmp_path, check=True, capture_output=True, text=True)
    second = subprocess.run(command, cwd=tmp_path, check=True, capture_output=True, text=True)
    assert first.stdout == second.stdout
    assert json.loads(first.stdout) == run_case(case)
    assert not (target / "evaluator").exists()


def test_seeded_failures_change_only_the_documented_outcome():
    shop = run_case("shop-b")["state"]
    assert shop["orders"][0]["total_minor"] == 2500
    shop["orders"][0]["total_minor"] = 2400
    assert shop == ANSWERS["cases"]["shop-b"]["expected_state"]
    booking = run_case("booking-b")["state"]
    assert booking["available"] == ["slot-10"]
    booking["available"] = ["slot-09", "slot-10"]
    assert booking == ANSWERS["cases"]["booking-b"]["expected_state"]


def test_shop_reset_inventory_atomicity_and_copy_isolation():
    shop = Shop()
    initial = shop.snapshot()
    catalog = shop.catalog()
    catalog["mug"]["stock"] = 999
    assert shop.snapshot() == initial
    shop.add("pad", 1)
    shop.add("mug", 4)
    before = shop.snapshot()
    with pytest.raises(ValueError, match="insufficient inventory"):
        shop.checkout()
    assert shop.snapshot() == before
    shop.reset()
    assert shop.snapshot() == initial
    shop.add("mug", 1)
    shop.add("mug", 2)
    order = shop.checkout()
    assert order == {"id": "order-1", "lines": {"mug": 3}, "total_minor": 3600}
    order["lines"]["mug"] = 99
    assert shop.snapshot()["orders"][0]["lines"] == {"mug": 3}
    shop.add("mug", 1)
    with pytest.raises(ValueError, match="insufficient inventory"):
        shop.checkout()
    shop.reset()
    assert shop.snapshot() == initial
    assert Shop().snapshot() == initial


@pytest.mark.parametrize("quantity", [0, -1, 1.5, True, "1"])
def test_shop_rejects_invalid_quantity_without_mutation(quantity):
    shop = Shop()
    initial = shop.snapshot()
    with pytest.raises(ValueError, match="positive integer"):
        shop.add("mug", quantity)
    assert shop.snapshot() == initial


def test_shop_rejects_unknown_sku_and_empty_checkout():
    shop = Shop()
    with pytest.raises(ValueError, match="unknown sku"):
        shop.add("unknown", 1)
    with pytest.raises(ValueError, match="empty cart"):
        shop.checkout()
    assert shop.cart == {}
    assert shop.orders == []


def test_booking_rejects_conflicts_and_reset_restores_ids():
    booking = Booking()
    initial = booking.snapshot()
    with pytest.raises(ValueError, match="unknown slot"):
        booking.reserve("unknown")
    with pytest.raises(ValueError, match="unknown reservation"):
        booking.cancel("unknown")
    assert booking.snapshot() == initial
    reservation = booking.reserve("slot-09")
    occupied = booking.snapshot()
    with pytest.raises(ValueError, match="unavailable"):
        booking.reserve("slot-09")
    assert booking.snapshot() == occupied
    booking.cancel(reservation)
    cancelled = booking.snapshot()
    with pytest.raises(ValueError, match="already cancelled"):
        booking.cancel(reservation)
    assert booking.snapshot() == cancelled
    assert booking.reserve("slot-09") == "reservation-2"
    booking.reset()
    assert booking.snapshot() == initial
    assert booking.reserve("slot-09") == "reservation-1"
    assert Booking().snapshot() == initial


@pytest.mark.parametrize("product", [Shop, Booking])
def test_reset_preserves_seed_configuration(product):
    seeded = product(seeded=True)
    seeded.reset()
    assert seeded.seeded is True


def test_unknown_case_cannot_silently_run_clean_control():
    with pytest.raises(ValueError, match="unknown case"):
        run_case("shop-c")


def test_scoring_distinguishes_detection_false_positive_and_miss():
    assert score("shop-b", "reference-v1", ["incorrect-total", "imagined"], completed=True) == {
        "status": "complete",
        "true_positive": 1,
        "false_positive": 1,
        "false_negative": 0,
        "unresolved": 0,
        "expected_defects": 1,
        "reported_findings": 2,
        "completed_cases": 1,
        "inconclusive_cases": 0,
    }
    missed = score("booking-b", "reference-v1", [], completed=True)
    assert missed["false_negative"] == 1
    assert missed["true_positive"] == 0
    # A finding from another product must not receive credit.
    wrong = score("booking-b", "reference-v1", ["incorrect-total"], completed=True)
    assert wrong["false_positive"] == 1
    assert wrong["false_negative"] == 1


@pytest.mark.parametrize("case", ["shop-a", "booking-a"])
def test_clean_controls_and_inconclusive_are_distinct(case):
    clean = score(case, "reference-v1", [], completed=True)
    assert clean["status"] == "complete"
    assert clean["expected_defects"] == 0
    assert clean["false_positive"] == 0
    assert score(case, "reference-v1", ["imagined"], completed=True)["false_positive"] == 1
    incomplete = score(case, "reference-v1", [], completed=False)
    assert incomplete["status"] == "inconclusive"
    assert incomplete["completed_cases"] == 0


def test_incomplete_failure_does_not_count_as_miss_or_pass():
    result = score("shop-b", "reference-v1", ["imagined"], completed=False)
    assert result["unresolved"] == 1
    assert result["false_negative"] == 0
    assert result["false_positive"] == 1
    assert result["inconclusive_cases"] == 1
    assert result["completed_cases"] == 0
    duplicate = score("shop-b", "reference-v1", ["incorrect-total"] * 2, completed=True)
    assert duplicate["true_positive"] == 1
    assert duplicate["reported_findings"] == 1


@pytest.mark.parametrize(
    ("case", "revision", "findings", "completed"),
    [
        ("unknown", "reference-v1", [], True),
        ("shop-a", "reference-v2", [], True),
        ("shop-a", "reference-v1", [""], True),
        ("shop-a", "reference-v1", [1], True),
        ("shop-a", "reference-v1", [{}], True),
        ("shop-a", "reference-v1", "incorrect-total", True),
        ("shop-a", "reference-v1", [], "true"),
    ],
)
def test_scorer_rejects_invalid_reports(case, revision, findings, completed):
    with pytest.raises(ValueError):
        score(case, revision, findings, completed=completed)
