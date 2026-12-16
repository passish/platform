"""Recorded #127 version 2 measurement on the two public synthetic targets.

The protocol, harness, core and both version 2 test files were frozen in
experiments/p04_operator_edit/freeze-2.json before the first run.
"""

import json
import unittest
from typing import override

from experiments.p04_operator_edit.planned_run import EVIDENCE, measure_all


class PlannedMeasurementTests(unittest.TestCase):
    @classmethod
    @override
    def setUpClass(cls) -> None:
        cls.recorded = json.loads(EVIDENCE.read_text())
        cls.fresh = measure_all()

    def test_measurement_reproduces_the_committed_evidence(self) -> None:
        recorded = dict(self.recorded)
        checks = recorded.pop("checks")
        fresh = dict(self.fresh)
        self.assertEqual({k: v for k, v in checks.items() if k != "E9"}, fresh.pop("checks"))
        self.assertTrue(checks["E9"])
        self.assertEqual(recorded, json.loads(json.dumps(fresh)))

    def test_recorded_acceptance_outcomes(self) -> None:
        self.assertEqual(self.recorded["protocol"], "p04-operator-edit-2")
        self.assertEqual(set(self.recorded["checks"]), {f"E{i}" for i in range(1, 10)})
        self.assertTrue(all(self.recorded["checks"].values()))

    def test_every_refusal_left_state_unchanged(self) -> None:
        for target in ("A", "B"):
            result = self.recorded["targets"][target]
            outcomes = [*result["refusals"].values(), *result["bind_refusals"].values()]
            outcomes += [*result["promotion"]["edited"].values()]
            outcomes += [*result["promotion"]["legacy"].values()]
            outcomes += [*result["interrupted_edit"]["refusals"].values()]
            for case in result["original_failures"].values():
                outcomes += list(case["refusals"].values())
            for outcome in outcomes:
                self.assertTrue(outcome.startswith("refused (unchanged): "), outcome)

    def test_no_local_paths_in_evidence(self) -> None:
        text = EVIDENCE.read_text()
        for token in ("/" + "Users/", "/home/", "internal-"):
            self.assertNotIn(token, text)


if __name__ == "__main__":
    unittest.main()
