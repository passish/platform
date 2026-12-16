"""Recorded measurement of p04-effect-coverage-1 (#112).

The protocol, checks, controls and contract tests were frozen in
experiments/p04_effect_coverage/freeze.json before this measurement was recorded.
"""

import hashlib
import json
import unittest
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1] / "experiments" / "p04_effect_coverage"


class RecordedMeasurement(unittest.TestCase):
    results = json.loads((PACKAGE / "evidence" / "results.json").read_text())

    def test_results_name_the_frozen_manifest(self) -> None:
        frozen = hashlib.sha256((PACKAGE / "freeze.json").read_bytes()).hexdigest()
        self.assertEqual(self.results["freeze_sha256"], frozen)
        self.assertEqual(self.results["contract"], "p04-effect-coverage-1")

    def test_every_criterion_held(self) -> None:
        self.assertEqual(
            sorted(self.results["criteria"]),
            [
                "E1_positives_accepted",
                "E2_negatives_rejected_with_declared_codes",
                "E3_baseline_gap_and_prior_expectations_preserved",
                "E4_attest_injection_path",
                "E5_boundary",
                "E6_deterministic",
            ],
        )
        self.assertTrue(all(self.results["criteria"].values()))
        self.assertEqual(
            self.results["counts"], {"actual": 11, "derived": 24, "negative": 29, "positive": 6}
        )


if __name__ == "__main__":
    unittest.main()
