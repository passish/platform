"""Recorded #127 measurement on the two public synthetic targets.

The protocol, harness, core and contract tests were frozen in
experiments/p04_operator_edit/freeze.json before the first run. These tests re-run the
measurement and compare it with the committed evidence.
"""

import json
import unittest
from typing import override

from experiments.p04_operator_edit.run import EVIDENCE, measure_all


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
        self.assertEqual({k: v for k, v in checks.items() if k != "V8"}, fresh.pop("checks"))
        self.assertTrue(checks["V8"])
        self.assertEqual(recorded, json.loads(json.dumps(fresh)))

    def test_recorded_acceptance_outcomes(self) -> None:
        self.assertEqual(self.recorded["protocol"], "p04-operator-edit-1")
        self.assertEqual(set(self.recorded["checks"]), {f"V{i}" for i in range(1, 9)})
        self.assertTrue(all(self.recorded["checks"].values()))

    def test_every_refusal_left_state_unchanged(self) -> None:
        for target in ("A", "B"):
            result = self.recorded["targets"][target]
            outcomes = list(result["refusals"].values())
            outcomes += list(result["integrated_path"]["refusals"].values())
            outcomes += list(result["edited_original_failure"]["refusals"].values())
            for case in result["interrupted"].values():
                outcomes += list(case["refusals"].values())
            for outcome in outcomes:
                self.assertTrue(outcome.startswith("refused (unchanged): "), outcome)

    def test_edit_records_hold_no_raw_values(self) -> None:
        for target in ("A", "B"):
            for binding in self.recorded["targets"][target]["edit_log"]:
                edit = binding["edit"]
                self.assertEqual(edit["kind"], "replace_input")
                self.assertEqual(len(edit["before"]), 64)
                self.assertNotEqual(edit["before"], edit["after"])
                self.assertFalse(any(k in edit for k in ("expected", "replacement", "value")))

    def test_no_local_paths_in_evidence(self) -> None:
        text = EVIDENCE.read_text()
        for token in ("/" + "Users/", "/home/", "internal-"):
            self.assertNotIn(token, text)


if __name__ == "__main__":
    unittest.main()
