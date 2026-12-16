"""Recorded #132 measurement on the two public synthetic targets.

The measurement ran once after the freeze commit. These tests re-run the frozen
harness and require the same results as the committed evidence, so any drift in the
typed entry point or the composed frozen layers is visible. No private case, model or
network service is used.
"""

from __future__ import annotations

import json
import unittest
from typing import Any, ClassVar, override

from experiments.p04_refusals import run as harness


class RecordedMeasurement(unittest.TestCase):
    recorded: ClassVar[dict[str, Any]]
    fresh: ClassVar[dict[str, Any]]

    @classmethod
    @override
    def setUpClass(cls) -> None:
        cls.recorded = json.loads(harness.EVIDENCE.read_text())
        cls.fresh = harness.measure(harness.public_setups())

    def test_every_check_passed_when_recorded(self) -> None:
        self.assertEqual(sorted(self.recorded["checks"]), sorted(f"R{i}" for i in range(1, 11)))
        self.assertTrue(all(self.recorded["checks"].values()), self.recorded["checks"])
        self.assertEqual(self.recorded["protocol"], harness.protocol()["contract"])

    def test_rerun_equals_the_recorded_targets(self) -> None:
        self.assertEqual(self.fresh["targets"], self.recorded["targets"])
        for name, value in self.fresh["checks"].items():
            self.assertEqual(value, self.recorded["checks"][name], name)

    def test_both_targets_cover_the_nine_reasons(self) -> None:
        self.assertEqual(sorted(self.recorded["targets"]), ["A", "B"])
        for name, target in self.recorded["targets"].items():
            with self.subTest(target=name):
                self.assertEqual(len(target["nine"]), 9)
                self.assertTrue(all(target["nine"].values()))

    def test_refusals_changed_nothing_and_twins_promoted_once(self) -> None:
        for name, target in self.recorded["targets"].items():
            for control, observed in target["observed"].items():
                with self.subTest(target=name, control=control):
                    self.assertTrue(observed["unchanged"])
                    self.assertTrue(observed["logged"])
            for study, twin in target["twins"].items():
                with self.subTest(target=name, study=study):
                    self.assertEqual(twin["revision"], [1, 2])
                    self.assertTrue(twin["kept"])


if __name__ == "__main__":
    unittest.main()
