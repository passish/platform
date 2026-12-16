"""Dry run of the #138 stage 2 harness on the generic #111 ``Shelf`` double.

The harness, scenario shape, protocol expectations and scorer run here exactly as they
will on the public targets, but on the generic contract double only. No public
synthetic target is constructed. Expected values come from ``protocol-1.1.json``, whose
checks and controls are those of the 1.0 ``protocol.json``.
"""

from __future__ import annotations

import ast
import json
import unittest
from dataclasses import replace
from functools import cache
from pathlib import Path
from typing import Any

from evaluation.p04_combined_path.run import journeys, measure, protocol, summary
from evaluation.p04_combined_path.scenario import Case, Journey
from evaluation.p04_combined_path.score import expected_controls, match, score
from experiments.p04_clarification.model import Rule
from experiments.p04_discovery.knowledge import Bound
from tests.test_p04_replay_contracts import CHECK, CHECKED, EXPECT, FILE, QTY, SAVE, SCOPE, Shelf

ROOT = Path(__file__).resolve().parents[1]


def _extra_item(raw: object) -> None:
    vars(raw)["_state"].items[0].count += 1


SHELF = Case(
    name="double",
    scope=SCOPE,
    factory=Shelf,
    demonstrations=(replace(FILE, statements=()), CHECK),
    statements=(FILE, CHECK),
    owner="owner-a",
    peer="owner-b",
    subject=QTY,
    slot="s2.qty",
    source="writer-notes",
    vague="Only a few at a time.",
    approve=Rule(Bound.MAX, 4),
    correction=Rule(Bound.MAX, 3),
    lifetime=6,
    release="shelf 2",
    journeys=(
        Journey(
            "file",
            SAVE,
            "Save",
            "Store",
            None,
            True,
            rejected=(("s2.qty", "0"),),
            extra=_extra_item,
        ),  # fmt: skip
        Journey("check", CHECKED, "Check", "Mark", None, False),
    ),
    swap={"writer": "checker", "checker": "writer"},
    expectations=EXPECT,
    base=1,
)


@cache
def dry_run() -> dict[str, Any]:
    cases = {SHELF.name: SHELF}
    passes = [measure(cases) for _ in range(int(protocol()["measurement"]["passes"]))]
    return score(passes, protocol(), journeys(cases))


class DryRunTests(unittest.TestCase):
    def test_every_check_but_the_manifest_passes_on_the_double(self) -> None:
        result = dry_run()
        target = result["targets"]["double"]
        failed = [
            (r["check"], r["control"], r["observed"]) for r in target["rows"] if not r["match"]
        ]
        self.assertEqual(failed, [])
        self.assertEqual((target["missing"], target["unexpected"], target["nonruns"]),
                         ([], [], []))  # fmt: skip
        checks = {k: v for k, v in result["checks"].items() if k != "K11"}
        self.assertTrue(all(checks.values()), checks)
        self.assertTrue(result["k11"]["passes_identical"])
        self.assertTrue(all(result["k11"]["manifests"].values()))
        self.assertTrue(all(target["nine"].values()), target["nine"])

    def test_rows_are_json_and_say_what_was_injected(self) -> None:
        target = dry_run()["targets"]["double"]
        json.dumps(target)
        for row in target["rows"]:
            self.assertIn(row["source"], protocol()["sources"])
            if row["source"] in ("actual",):
                self.assertEqual(row["injected"], "")

    def test_expectations_cover_every_offered_control(self) -> None:
        expected = expected_controls(protocol(), journeys({SHELF.name: SHELF})[SHELF.name])
        # extra writes are classified only on template journeys (protocol limit)
        self.assertNotIn("file-extra_write", expected)
        self.assertIn("file-rejected", expected)
        self.assertNotIn("check-rejected", expected)
        self.assertIn("file-lost_write", expected)
        self.assertEqual(len([k for k in expected if k.startswith("C")]), 24)


class MatcherTests(unittest.TestCase):
    def test_a_sealed_verified_fault_must_be_caught_by_the_evidence_guard(self) -> None:
        want = protocol()["controls"]["K8"]["{journey}-extra_write"]
        verified = {"sealed": "verified", "values": ["matched", "none", "observed",
                                                     "not_confirmed"]}  # fmt: skip
        base = {"result": "refused", "stage": "approval", "unchanged": True}
        self.assertTrue(match({**base, "guards": ["evidence"], "reason": "unclassified",
                               "faulty": verified}, want))  # fmt: skip
        self.assertFalse(match({**base, "guards": ["typed"], "reason": "evidence_outcomes_mixed",
                                "faulty": verified}, want))  # fmt: skip
        quiet = {**verified, "values": ["matched", "none", "none", "confirmed"]}
        self.assertFalse(match({**base, "guards": ["evidence"], "reason": "unclassified",
                                "faulty": quiet}, want))  # fmt: skip
        self.assertFalse(match({"result": "approved", "faulty": verified}, want))
        failed = {"sealed": "disputed", "values": []}
        self.assertTrue(match({**base, "guards": ["typed"], "reason": "evidence_outcomes_mixed",
                               "faulty": failed}, want))  # fmt: skip
        self.assertFalse(match({"nonrun": "x"}, want))

    def test_an_evaluator_error_refusal_earns_no_expected_refusal_credit(self) -> None:
        from tests.test_p04_combined_path_contracts import REVIEWER as CONTRACT_REVIEWER
        from tests.test_p04_combined_path_contracts import Bench, Raising

        seam = Raising()
        bench = Bench(seam=seam)
        admitted, runs = bench.reviewed()
        seam.raises = True
        observed = summary(bench.desk.approve(admitted.id, CONTRACT_REVIEWER, runs))
        self.assertEqual((observed["result"], observed["guards"]), ("refused", ["evidence"]))
        self.assertRegex(str(observed["nonrun"]), "^evaluator error: RuntimeError: ")
        refused = {"result": "refused", "stage": "approval", "guards": ["evidence"],
                   "reason": "unclassified"}  # fmt: skip
        self.assertTrue(match({k: v for k, v in observed.items() if k != "nonrun"}, refused))
        self.assertFalse(match(observed, refused))
        for check, controls in protocol()["controls"].items():
            for name, want in controls.items():
                with self.subTest(check=check, control=name):
                    self.assertFalse(match(observed, want))

    def test_a_rejected_input_may_be_refused_before_contact_only_with_no_port_call(self) -> None:
        want = protocol()["controls"]["K8"]["{journey}-rejected"]
        before = {"result": "refused", "stage": "dispatch", "guards": ["delegated"],
                  "reason": "unclassified"}  # fmt: skip
        self.assertTrue(match({**before, "calls": 0}, want))
        self.assertFalse(match({**before, "calls": 2}, want))
        self.assertFalse(match({**before, "guards": ["snapshot"], "calls": 0}, want))


class BoundaryTests(unittest.TestCase):
    def test_no_system_module_imports_the_harness_or_scenario(self) -> None:
        for path in (ROOT / "experiments").rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.ImportFrom) and node.module is not None:
                    self.assertFalse(node.module.startswith("evaluation.p04_combined_path"),
                                     str(path))  # fmt: skip


if __name__ == "__main__":
    unittest.main()
