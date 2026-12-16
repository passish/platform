"""Recorded #121 measurement on the two public synthetic targets.

The protocol, layer and harness were frozen in experiments/p04_resilient_replay/
freeze.json before the first run. These tests re-run the measurement and compare it
with the committed evidence, so a later change cannot quietly alter a recorded result.
"""

import json
import unittest
from typing import Any, override

from experiments.p04_resilient_replay.run import EVIDENCE, measure_all


class MeasurementTests(unittest.TestCase):
    recorded: dict[str, Any]
    fresh: dict[str, Any]

    @classmethod
    @override
    def setUpClass(cls) -> None:
        cls.recorded = json.loads(EVIDENCE.read_text())
        cls.fresh = measure_all()

    def test_measurement_reproduces_the_committed_evidence(self) -> None:
        recorded = dict(self.recorded)
        checks = recorded.pop("checks")
        fresh = dict(self.fresh)
        self.assertEqual({k: v for k, v in checks.items() if k != "RR9"}, fresh.pop("checks"))
        self.assertTrue(checks["RR9"])
        self.assertEqual(recorded, json.loads(json.dumps(fresh)))

    def test_recorded_outcomes(self) -> None:
        self.assertEqual(self.recorded["protocol"], "p04-resilient-replay-1")
        self.assertEqual(sorted(self.recorded["checks"]), [f"RR{n}" for n in range(1, 10)])
        self.assertTrue(all(self.recorded["checks"].values()))

    def test_interruptions_differ_only_in_what_the_evaluator_saw(self) -> None:
        for target in self.recorded["targets"].values():
            pair = {a["phase"]: a for a in target["attempts"] if a["phase"].startswith("interr")}
            before, after = pair["interrupt-before"], pair["interrupt-after"]
            for name in ("outcome", "status", "delivery", "cleanup", "actors"):
                self.assertEqual(before[name], after[name], name)
            self.assertFalse(before["evaluator"]["records_changed"])
            self.assertTrue(after["evaluator"]["records_changed"])
            self.assertEqual(after["evaluator"]["verdict"], "disputed")

    def test_masked_regressions_keep_the_original_failure_and_are_not_promoted(self) -> None:
        for target in self.recorded["targets"].values():
            masked = target["isolation"]["masked"]
            self.assertTrue(masked["diagnose"].startswith("no label change observed"))
            self.assertEqual((masked["finding"], masked["verdict"]), ("regression", "regression"))
            self.assertTrue(masked["failure_kept"])
            self.assertFalse(masked["candidate_in_main_ledger"])


if __name__ == "__main__":
    unittest.main()
