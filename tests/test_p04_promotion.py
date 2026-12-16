"""Recorded #119 measurement on the two synthetic targets.

The protocol and harness were frozen in experiments/p04_promotion/freeze.json before
the first run. These tests re-run the measurement and compare it with the committed
evidence, so a later change cannot quietly alter a recorded outcome.
"""

import json
import unittest
from typing import override

from experiments.p04_promotion.run import EVIDENCE, measure_all


class MeasurementTests(unittest.TestCase):
    @classmethod
    @override
    def setUpClass(cls) -> None:
        cls.recorded = json.loads(EVIDENCE.read_text())
        cls.fresh = measure_all()

    def test_measurement_reproduces_the_committed_evidence(self) -> None:
        recorded = dict(self.recorded)
        checks = recorded.pop("checks")
        fresh = dict(self.fresh)
        self.assertEqual({k: v for k, v in checks.items() if k != "V10"}, fresh.pop("checks"))
        self.assertTrue(checks["V10"])
        self.assertEqual(recorded, json.loads(json.dumps(fresh)))

    def test_recorded_acceptance_outcomes(self) -> None:
        self.assertEqual(self.recorded["protocol"], "p04-promotion-1")
        self.assertEqual(set(self.recorded["checks"]), {f"V{i}" for i in range(1, 11)})
        self.assertTrue(all(self.recorded["checks"].values()))

    def test_frozen_gate_accepted_both_tamper_kinds_on_both_targets(self) -> None:
        for target in ("A", "B"):
            legacy = self.recorded["targets"][target]["legacy_gate"]
            self.assertEqual(set(legacy.values()), {"accepted"})

    def test_every_refusal_left_state_unchanged(self) -> None:
        for target in ("A", "B"):
            for group in self.recorded["targets"][target]["controls"].values():
                for outcome in group.values():
                    self.assertTrue(outcome.startswith("refused (unchanged): "), outcome)

    def test_promotions_kept_failure_assertions_and_demonstrated_role(self) -> None:
        roles = {"A": {"member", "curator"}, "B": {"skipper"}}
        for target, expected in roles.items():
            promotions = self.recorded["targets"][target]["promotions"]
            self.assertEqual({r for p in promotions.values() for r in p["roles"]}, expected)
            for promotion in promotions.values():
                self.assertTrue(promotion["kept"])
                self.assertEqual(promotion["revision"], [1, 2])
                self.assertEqual(promotion["verdicts"], ["verified", "verified"])
                self.assertTrue(promotion["failure_kept"].startswith("automation:"))

    def test_no_local_paths_or_hidden_fields_in_evidence(self) -> None:
        text = EVIDENCE.read_text()
        for token in ("/" + "Users/", "/home/", "internal-", "_priority", "_insurance"):
            self.assertNotIn(token, text)


if __name__ == "__main__":
    unittest.main()
