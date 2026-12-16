"""Recorded #111 measurement on the two synthetic targets.

The protocol and harness were frozen in experiments/p04_replay/freeze.json before
the first run. These tests re-run the measurement and compare it with the committed
evidence, including the failed R1 sub-condition, so a later change cannot quietly
turn a recorded failure into a pass.
"""

import hashlib
import json
import unittest
from typing import override

from experiments.p04_replay.run import EVIDENCE, measure_all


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
        self.assertEqual({k: v for k, v in checks.items() if k != "R9"}, fresh.pop("checks"))
        self.assertTrue(checks["R9"])
        self.assertEqual(recorded, json.loads(json.dumps(fresh)))

    def test_recorded_acceptance_outcomes(self) -> None:
        checks = self.recorded["checks"]
        self.assertEqual({k for k, v in checks.items() if not v}, {"R1"})
        self.assertFalse(self.recorded["targets"]["A"]["checks"]["R1"])
        self.assertTrue(self.recorded["targets"]["B"]["checks"]["R1"])

    def test_r1_fails_only_on_a_coincident_sequence_label(self) -> None:
        baseline = [r for r in self.recorded["targets"]["A"]["runs"] if r["phase"] == "baseline"]
        self.assertEqual(len(baseline), 4)
        self.assertTrue(
            all(r["status"] == "passed" and r["verdict"] == "verified" for r in baseline)
        )
        approve = [r for r in baseline if r["procedure"] == "procedure:demonstration-1"]
        self.assertEqual({r["bindings"]["{row-1}"] for r in approve}, {"Loan 1"})
        request = [r for r in baseline if r["procedure"] == "procedure:demonstration-0"]
        self.assertNotIn("Amber Tomato", {r["bindings"]["{row-0}"] for r in request})

    def test_every_promotion_kept_its_failure_and_two_verified_runs(self) -> None:
        for target in ("A", "B"):
            for key, proposal in self.recorded["targets"][target]["proposals"].items():
                if key.endswith("@regression"):
                    self.assertIn("not an automation failure", proposal)
                    continue
                self.assertEqual(proposal["verdicts"], ["verified", "verified"])
                self.assertEqual(proposal["revision"], [1, 2])
                self.assertTrue(proposal["failure_kept"].startswith("automation:"))

    def test_remeasurement_on_the_fixed_gate_is_identical(self) -> None:
        package = EVIDENCE.parent.parent
        record = json.loads((EVIDENCE.parent / "remeasurement-1.1.json").read_text())
        manifest = hashlib.sha256((package / "freeze-1.1.json").read_bytes()).hexdigest()
        self.assertEqual(record["implementation_manifest"]["freeze-1.1.json"], manifest)
        self.assertEqual(record["protocol"], "p04-replay-1")
        self.assertTrue(record["identical_to_original_results"])
        self.assertEqual(record["results_sha256"], record["original_results_sha256"])
        self.assertEqual(record["checks"], self.recorded["checks"])
        self.assertFalse(record["checks"]["R1"])

    def test_no_local_paths_or_hidden_fields_in_evidence(self) -> None:
        text = EVIDENCE.read_text()
        for token in ("/" + "Users/", "/home/", "internal-", "_priority", "_insurance"):
            self.assertNotIn(token, text)


if __name__ == "__main__":
    unittest.main()
