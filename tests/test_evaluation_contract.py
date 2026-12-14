"""Independent fixture accounting, not an agent performance measurement."""

import json
from pathlib import Path


def score(expected: set[str], observed: set[str]) -> dict[str, int]:
    return {
        "true_positive": len(expected & observed),
        "false_positive": len(observed - expected),
        "false_negative": len(expected - observed),
    }


def test_scorer_counts_missed_defects_and_false_findings():
    corpus = json.loads((Path(__file__).parents[1] / "evals/corpus.json").read_text())
    expected = {defect for case in corpus["cases"] for defect in case["known_defects"]}
    assert score(expected, {"incorrect-total", "imagined-defect"}) == {
        "true_positive": 1,
        "false_positive": 1,
        "false_negative": 1,
    }
    assert len(corpus["reference_applications"]) == 2
    assert any(not case["known_defects"] for case in corpus["cases"])


def test_empty_control_has_no_false_success_claim():
    assert score(set(), set()) == {
        "true_positive": 0,
        "false_positive": 0,
        "false_negative": 0,
    }
