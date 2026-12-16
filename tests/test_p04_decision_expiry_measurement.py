"""Recorded #129 measurement on the two public synthetic targets.

The protocol, limits and harness were frozen in
experiments/p04_decision_expiry/freeze.json before the first run. These tests re-run
the measurement, compare it with the committed evidence and recount effects from the
recorded attempts.
"""

import hashlib
import json
import unittest
from typing import Any, override

from experiments.p04_decision_expiry.regressions import probe_all
from experiments.p04_decision_expiry.run import CHECKS, EVIDENCE, HERE, measure_all

REMEASUREMENT = HERE / "evidence" / "remeasurement-1.1.json"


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
        original = json.loads((HERE / "freeze.json").read_text())
        self.assertEqual(original["contract"], self.recorded["protocol"])
        changed = {n for n, d in original["files"].items() if manifest["files"][n] != d}
        self.assertEqual(changed, set(manifest["changed_since_p04-decision-expiry-1"]))
        self.assertTrue(all(self.recorded["frozen"].values()))

    def test_every_check_passed_on_both_targets(self) -> None:
        self.assertEqual(tuple(sorted(self.recorded["checks"])), CHECKS)
        self.assertTrue(all(self.recorded["checks"].values()))
        self.assertEqual(set(self.recorded["targets"]), {"A", "B"})
        for name, target in self.recorded["targets"].items():
            with self.subTest(target=name):
                self.assertTrue(all(target["checks"].values()))
                self.assertTrue(all(target["controls"].values()))

    def test_held_attempts_never_reach_the_target(self) -> None:
        for name, target in self.recorded["targets"].items():
            held = [a for a in target["attempts"] if a["decision"]["gate"] != "proceed"]
            self.assertEqual(len(held), 6, name)
            for attempt in held:
                with self.subTest(target=name, phase=attempt["phase"]):
                    self.assertIsNone(attempt["status"])
                    self.assertEqual(attempt["events"], 0)
                    self.assertEqual(attempt["writes"], 0)
                    self.assertTrue(attempt["records_unchanged"])

    def test_independent_work_continues_while_the_dependent_plan_is_paused(self) -> None:
        for name, target in self.recorded["targets"].items():
            attempts = {a["phase"]: a for a in target["attempts"]}
            paused, free = attempts["expired-paused"], attempts["independent"]
            with self.subTest(target=name):
                self.assertEqual(paused["tick"], free["tick"])
                self.assertEqual(paused["decision"]["gate"], "pause")
                self.assertEqual(free["decision"]["gate"], "proceed")
                self.assertEqual(free["status"], "passed")
                self.assertEqual(free["writes"], 1)
                self.assertFalse(free["records_unchanged"])

    def test_expiry_is_exclusive_and_revives_nothing(self) -> None:
        for name, target in self.recorded["targets"].items():
            correction = target["history"][1]
            attempts = {a["phase"]: a for a in target["attempts"]}
            with self.subTest(target=name):
                self.assertEqual(attempts["before-expiry"]["tick"], correction["expires"] - 1)
                self.assertEqual(attempts["before-expiry"]["status"], "passed")
                self.assertEqual(attempts["expired-paused"]["tick"], correction["expires"])
                self.assertEqual(attempts["expired-paused"]["pins"][0]["revision"], 2)
                self.assertIsNone(attempts["expired-paused"]["pins"][0]["rule"])
                expired = [e for e in target["log"] if e["action"] == "expired"]
                self.assertEqual([(e["tick"], e["claim_revision"]) for e in expired],
                                 [(correction["expires"], 2)])  # fmt: skip
                self.assertEqual(
                    [(q["trigger"], q["decision_revision"]) for q in target["queue"]],
                    [("decision", 1), ("lower-authority", 1), ("correction", 2),
                     ("expiry", 2), ("decision", 3)],
                )  # fmt: skip

    def test_measured_limits_match_the_protocol(self) -> None:
        protocol = json.loads((HERE / "protocol.json").read_text())["limits"]
        for name, target in self.recorded["targets"].items():
            limits = target["limits"]
            reapproval = target["history"][2]
            with self.subTest(target=name):
                self.assertEqual(limits["max_lifetime"], protocol["max_lifetime"])
                self.assertEqual(limits["max_backdate"], protocol["max_backdate"])
                self.assertTrue(limits["lifetime_plus_one_rejected"])
                self.assertTrue(limits["backdate_plus_one_rejected"])
                self.assertEqual(
                    reapproval["recorded"] - reapproval["effective"], protocol["max_backdate"]
                )
                self.assertEqual(
                    reapproval["expires"] - reapproval["effective"], protocol["max_lifetime"]
                )

    def test_remeasurement_1_1_reproduces_results_and_probes(self) -> None:
        record = json.loads(REMEASUREMENT.read_text())
        digest = hashlib.sha256(EVIDENCE.read_bytes()).hexdigest()
        self.assertTrue(record["remeasurement"]["identical"])
        self.assertEqual(record["remeasurement"]["results_sha256_revision_1_1"], digest)
        self.assertEqual(record["regressions"]["revision_1_1"], probe_all())
        self.assertTrue(record["regressions"]["revision_1_1_meets_expectation"])
        leaked = [
            r["probe"]
            for r in record["regressions"]["revision_1"]
            if r["lapsed"] and r["port_calls"]
        ]
        self.assertEqual(leaked, ["text-lapsed", "choice-lapsed"])


if __name__ == "__main__":
    unittest.main()
