"""Recorded measurement of p04-effect-integration-1 (#136).

The protocol, classifier, controls and contract tests were frozen in
evaluation/p04_effect_integration/freeze.json before this measurement was recorded.
"""

import hashlib
import json
import unittest
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1] / "evaluation" / "p04_effect_integration"


class RecordedMeasurement(unittest.TestCase):
    results = json.loads((PACKAGE / "evidence" / "results.json").read_text())

    def test_results_name_the_frozen_manifest(self) -> None:
        frozen = hashlib.sha256((PACKAGE / "freeze.json").read_bytes()).hexdigest()
        self.assertEqual(self.results["freeze_sha256"], frozen)
        self.assertEqual(self.results["contract"], "p04-effect-integration-1")

    def test_every_criterion_held(self) -> None:
        self.assertEqual(
            sorted(self.results["criteria"]),
            [
                "I1_learned_positives_confirmed",
                "I2_controls_classified_as_declared_and_never_ready",
                "I3_required_negatives_per_template",
                "I4_frozen_verdict_preserved",
                "I5_h_reg_registered_rule_separate_from_diagnostics",
                "I6_boundary",
                "I7_deterministic",
            ],
        )
        self.assertTrue(all(self.results["criteria"].values()))
        self.assertEqual(
            self.results["counts"],
            {
                "actual": 29,
                "derived": 35,
                "diagnostic": 3,
                "negative": 55,
                "positive": 6,
                "total": 64,
            },
        )

    def test_only_positives_are_promotion_ready(self) -> None:
        ready = sorted(r["name"] for r in self.results["controls"] if r["promotion_ready"])
        positives = sorted(
            r["name"] for r in self.results["controls"] if r["polarity"] == "positive"
        )
        self.assertEqual(ready, positives)


class RecordedMeasurement2(unittest.TestCase):
    """p04-effect-integration-2, frozen in freeze-2.json before it was recorded."""

    results = json.loads((PACKAGE / "evidence" / "results-2.json").read_text())

    def test_results_name_the_contract_2_manifest(self) -> None:
        frozen = hashlib.sha256((PACKAGE / "freeze-2.json").read_bytes()).hexdigest()
        self.assertEqual(self.results["freeze_sha256"], frozen)
        self.assertEqual(self.results["contract"], "p04-effect-integration-2")

    def test_every_criterion_held(self) -> None:
        self.assertEqual(len(self.results["criteria"]), 9)
        self.assertTrue(all(self.results["criteria"].values()))
        self.assertEqual(self.results["counts"]["contract_1"], 64)
        self.assertEqual(self.results["counts"]["contract_2"], 30)

    def test_no_integrity_control_confirms_and_only_positives_are_ready(self) -> None:
        controls = self.results["controls"]
        added = [r for r in controls if r["contract"] == 2]
        self.assertFalse([r["name"] for r in added if r["outcome"] == "effect_confirmed"])
        ready = sorted(r["name"] for r in controls if r["promotion_ready"])
        positives = sorted(r["name"] for r in controls if r["polarity"] == "positive")
        self.assertEqual(ready, positives)

    def test_contract_1_classifications_are_unchanged(self) -> None:
        original = json.loads((PACKAGE / "evidence" / "results.json").read_text())
        before = {r["name"]: r["outcome"] for r in original["controls"]}
        after = {r["name"]: r["outcome"] for r in self.results["controls"] if r["contract"] == 1}
        self.assertEqual(after, before)


if __name__ == "__main__":
    unittest.main()
