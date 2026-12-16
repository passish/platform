"""Recorded p04-governed-replay-1.1 as-of evaluation on both public targets (#134).

The evaluator and hand-derived expectations were frozen in freeze-1.1.json before the
first run. The original p04-governed-replay-1 checks are reported separately and the
original G8 stays failed.
"""

import hashlib
import json
import unittest
from typing import Any, override

from experiments.p04_governed_replay.evaluate import (
    CHECKS,
    EVIDENCE,
    HERE,
    ORIGINAL,
    ROOT,
    measure_all,
)


class AsOfMeasurementTests(unittest.TestCase):
    recorded: dict[str, Any]
    fresh: dict[str, Any]

    @classmethod
    @override
    def setUpClass(cls) -> None:
        cls.recorded = json.loads(EVIDENCE.read_text())
        cls.fresh = json.loads(json.dumps(measure_all()))

    def test_evaluation_reproduces_the_committed_evidence(self) -> None:
        self.assertEqual(self.recorded, self.fresh)

    def test_freeze_pins_every_original_and_new_file(self) -> None:
        manifest = json.loads((HERE / "freeze-1.1.json").read_text())
        self.assertEqual(set(manifest["pins"]), set(manifest["original"]) | set(manifest["added"]))
        for name, digest in manifest["pins"].items():
            with self.subTest(name=name):
                self.assertEqual(hashlib.sha256((ROOT / name).read_bytes()).hexdigest(), digest)

    def test_all_follow_up_checks_pass_on_both_targets(self) -> None:
        self.assertEqual(tuple(sorted(self.recorded["checks"], key=lambda c: int(c[1:]))), CHECKS)
        self.assertTrue(all(self.recorded["checks"].values()))
        for name, target in self.recorded["targets"].items():
            with self.subTest(target=name):
                self.assertTrue(all(target["checks"].values()))
                self.assertTrue(all(target["controls"].values()))
                self.assertEqual(target["mismatches"], {"T1": [], "T2": []})

    def test_original_checks_are_separate_and_g8_stays_failed(self) -> None:
        original = json.loads(ORIGINAL.read_text())
        self.assertEqual(self.recorded["original"]["checks"], original["checks"])
        self.assertIs(self.recorded["original"]["checks"]["G8"], False)
        self.assertNotIn("G8", self.recorded["checks"])

    def test_named_probes_by_revision(self) -> None:
        for name, target in self.recorded["targets"].items():
            probes = {
                (p["effective"], p["recorded"]): p["revision"]
                for p in target["observed"]["T1"]["probes"]
            }
            with self.subTest(target=name):
                self.assertEqual((probes[(7, 16)], probes[(8, 15)], probes[(8, 16)]), (1, 2, 3))


if __name__ == "__main__":
    unittest.main()
