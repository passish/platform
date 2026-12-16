"""Recorded #134 measurement on the two public synthetic targets.

The protocol, controls and harness were frozen in
experiments/p04_governed_replay/freeze.json before the first run. These tests re-run
the measurement, compare it with the committed evidence, recount effects from the
recorded attempts and keep the recorded G8 failure visible.
"""

import hashlib
import json
import unittest
from typing import Any, override

from experiments.p04_governed_replay.run import CHECKS, EVIDENCE, HERE, ROOT, measure_all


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

    def test_freeze_manifest_pins_the_measured_files(self) -> None:
        manifest = json.loads((HERE / "freeze.json").read_text())
        self.assertEqual(manifest["contract"], self.recorded["protocol"])
        for name, digest in manifest["files"].items():
            with self.subTest(name=name):
                self.assertEqual(hashlib.sha256((HERE / name).read_bytes()).hexdigest(), digest)
        for name, digest in manifest["frozen_dependencies"].items():
            with self.subTest(name=name):
                self.assertEqual(hashlib.sha256((ROOT / name).read_bytes()).hexdigest(), digest)
        self.assertTrue(all(self.recorded["frozen"].values()))

    def test_recorded_checks(self) -> None:
        """Every check passed on both targets except G8, which failed on both."""
        self.assertEqual(set(self.recorded["checks"]), set(CHECKS))
        failed = {name for name, passed in self.recorded["checks"].items() if not passed}
        self.assertEqual(failed, {"G8"})
        for name, target in self.recorded["targets"].items():
            with self.subTest(target=name):
                self.assertEqual({k for k, v in target["checks"].items() if not v}, {"G8"})
                self.assertTrue(all(target["controls"].values()))

    def test_g8_failure_is_the_as_of_probe_geometry(self) -> None:
        """The re-approval starts on revision 2's own effective tick, not inside it."""
        for name, target in self.recorded["targets"].items():
            second, third = target["history"][1], target["history"][2]
            with self.subTest(target=name):
                self.assertEqual(third["effective"], second["effective"])
                self.assertEqual(third["recorded"] - third["effective"], 8)
                self.assertEqual(third["expires"] - third["effective"], 64)
                self.assertNotEqual(third["rule"], second["rule"])
                feedback = [e for e in target["log"] if e["action"] == "feedback"]
                self.assertEqual(len(feedback), 1)  # the repeated late feedback wrote nothing

    def test_held_attempts_never_reach_the_target(self) -> None:
        for name, target in self.recorded["targets"].items():
            held = [a for a in target["attempts"] if a["clearance"]["gate"] != "proceed"]
            self.assertEqual(len(held), 11, name)
            for attempt in held:
                with self.subTest(target=name, phase=attempt["phase"]):
                    self.assertIsNone(attempt["status"])
                    self.assertEqual(attempt["calls"], 0)
                    self.assertEqual(attempt["resets"], 0)
                    self.assertEqual(attempt["events"], 0)
                    self.assertEqual(attempt["writes"], 0)
                    self.assertTrue(attempt["records_unchanged"])
            for attempt in target["attempts"]:
                self.assertTrue(attempt["mapped"] and attempt["view_consistent"])

    def test_unrelated_progress_at_every_pause(self) -> None:
        pairs = (
            ("ambiguous-paused", "independent-ambiguous"),
            ("dispute-paused", "independent-disputed"),
            ("expired-paused", "independent-expired"),
        )
        for name, target in self.recorded["targets"].items():
            attempts = {a["phase"]: a for a in target["attempts"]}
            for paused, free in pairs:
                with self.subTest(target=name, paused=paused):
                    self.assertEqual(attempts[paused]["tick"], attempts[free]["tick"])
                    self.assertEqual(attempts[paused]["clearance"]["gate"], "pause")
                    self.assertEqual(attempts[free]["status"], "passed")
                    self.assertEqual(attempts[free]["writes"], 1)

    def test_queue_and_log_order(self) -> None:
        for name, target in self.recorded["targets"].items():
            with self.subTest(target=name):
                self.assertEqual(
                    [(q["trigger"], q["decision_revision"]) for q in target["queue"]],
                    [
                        ("decision", 1),
                        ("dispute", 1),
                        ("lower-authority", 1),
                        ("correction", 2),
                        ("expiry", 2),
                        ("decision", 3),
                    ],
                )
                self.assertEqual(
                    [e["action"] for e in target["log"]],
                    [
                        "opened",
                        "revised",
                        "feedback",
                        "approved",
                        "disputed",
                        "confirmed",
                        "retained",
                        "corrected",
                        "expired",
                        "revised",
                        "approved",
                    ],
                )

    def test_review_and_promotion_holds(self) -> None:
        for name, target in self.recorded["targets"].items():
            dispute, expiry = target["promotion"]["dispute"], target["promotion"]["expiry"]
            with self.subTest(target=name):
                self.assertEqual(dispute["held"]["calls"], 0)
                self.assertTrue(dispute["refused"]["alone_would_promote"])
                self.assertEqual(dispute["refused"]["consumed"], [])
                self.assertTrue(dispute["promoted"])
                self.assertEqual(expiry["held"]["calls"], 0)
                self.assertEqual(expiry["refused"]["consumed"], [])
                self.assertEqual(expiry["after"]["consumed"], [])
                # the #120 mapping narrows expired to review in the integrated messages
                self.assertNotIn("expired", expiry["refused"]["review"])
                self.assertEqual(expiry["rebuilt"]["verdict"], "verified")

    def test_each_earlier_gate_alone_misses_a_hold(self) -> None:
        for name, target in self.recorded["targets"].items():
            with self.subTest(target=name):
                self.assertEqual(
                    target["gaps"],
                    {
                        "decision_expiry_alone_while_ambiguous": "proceed",
                        "clarification_alone_at_expiry": "proceed",
                    },
                )


if __name__ == "__main__":
    unittest.main()
