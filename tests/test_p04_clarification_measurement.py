"""Recorded #120 measurement on the two synthetic targets.

The protocol and harness were frozen in experiments/p04_clarification/freeze.json
before the first run. These tests re-run the measurement, compare it with the
committed evidence and recount effects from the recorded attempts.
"""

import hashlib
import json
import unittest
from typing import Any, override

from experiments.p04_clarification.run import EVIDENCE, HERE, measure_all


def _attempts(target: dict[str, Any]) -> list[dict[str, Any]]:
    return [a for part in ("vague", "review", "conflict") for a in target[part]["attempts"]]


class MeasurementTests(unittest.TestCase):
    recorded: dict[str, Any]
    fresh: dict[str, Any]

    @classmethod
    @override
    def setUpClass(cls) -> None:
        cls.recorded = json.loads(EVIDENCE.read_text())
        cls.fresh = json.loads(json.dumps(measure_all()))

    def test_measurement_reproduces_the_committed_evidence(self) -> None:
        self.assertEqual(self.recorded, self.fresh)

    def test_freeze_manifests_pin_the_measured_files(self) -> None:
        """Revision 1.1 pins the current files and the unchanged revision 1 records."""
        manifest = json.loads((HERE / "freeze-1.1.json").read_text())
        for name, digest in (*manifest["files"].items(), *manifest["pins"].items()):
            with self.subTest(name=name):
                self.assertEqual(hashlib.sha256((HERE / name).read_bytes()).hexdigest(), digest)
        original = json.loads((HERE / "freeze.json").read_text())["files"]
        changed = {n for n, d in original.items() if manifest["files"][n] != d}
        self.assertEqual(changed, set(manifest["changed_since_p04-clarification-1"]))
        self.assertTrue(all(self.recorded["frozen"].values()))

    def test_every_criterion_passed_on_both_targets(self) -> None:
        self.assertEqual(set(self.recorded["checks"]), {f"C{i}" for i in range(1, 9)})
        self.assertTrue(all(self.recorded["checks"].values()))
        for name, target in self.recorded["targets"].items():
            with self.subTest(target=name):
                self.assertTrue(all(target["checks"].values()))
                self.assertTrue(all(target["vague"]["controls"].values()))

    def test_paused_and_refused_attempts_have_no_effect(self) -> None:
        for name, target in self.recorded["targets"].items():
            held = [a for a in _attempts(target) if a["decision"]["gate"] != "proceed"]
            self.assertEqual(len(held), 7, name)
            for attempt in held:
                with self.subTest(target=name, phase=attempt["phase"]):
                    self.assertIsNone(attempt["status"])
                    self.assertEqual((attempt["events"], attempt["writes"]), (0, 0))
                    self.assertTrue(attempt["records_unchanged"])

    def test_proceeding_attempts_write_once_and_pass(self) -> None:
        for name, target in self.recorded["targets"].items():
            moved = [a for a in _attempts(target) if a["decision"]["gate"] == "proceed"]
            self.assertEqual(len(moved), 7, name)
            for attempt in moved:
                with self.subTest(target=name, phase=attempt["phase"]):
                    self.assertEqual((attempt["status"], attempt["writes"]), ("passed", 1))

    def test_history_keeps_actor_tick_evidence_and_decision_revision(self) -> None:
        for name, target in self.recorded["targets"].items():
            queue = target["vague"]["queue"]
            self.assertEqual(
                [(q["trigger"], q["decision_revision"]) for q in queue],
                [("decision", 1), ("correction", 2), ("lower-authority", 2)],
                name,
            )
            self.assertTrue(all(q["actor"] and q["evidence"] and q["tick"] for q in queue))
            log = target["vague"]["log"]
            ticks = [entry["tick"] for entry in log]
            self.assertEqual(ticks, sorted(ticks), name)
            self.assertEqual(
                [entry["action"] for entry in log],
                ["opened", "approved", "corrected", "retained", "retained"],
                name,
            )


if __name__ == "__main__":
    unittest.main()
