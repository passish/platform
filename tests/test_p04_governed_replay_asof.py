"""Target-free contract tests for the p04-governed-replay-1.1 as-of comparator (#134).

Observations here are hand-built; no target, session or ledger runs. The measured
evaluation is in tests/test_p04_governed_replay_asof_measurement.py.
"""

import unittest
from typing import Any

from experiments.p04_governed_replay.evaluate import (
    EXPECTATIONS,
    compare_history,
    compare_probes,
    compare_rules_only,
)
from experiments.p04_governed_replay.scenario import HARBOR, SEED

T1 = EXPECTATIONS["timelines"]["T1"]
T2 = EXPECTATIONS["timelines"]["T2"]
RULES = {
    "A": {"approve": "max 3", "correction": "max 2"},
    "B": {"approve": "min 2", "correction": "min 3"},
}


def literal(target: str, probes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Hand-write the observation an exactly correct ledger would give."""
    return [
        {
            "effective": p["effective"],
            "recorded": p["recorded"],
            "revision": p["revision"],
            "rule": None if p["rule"] is None else RULES[target][p["rule"]],
        }
        for p in probes
    ]


class ExpectationFileTests(unittest.TestCase):
    def test_named_probes_are_present_with_revision_identity(self) -> None:
        named = {(p["effective"], p["recorded"]): p["revision"] for p in T1["probes"]}
        self.assertEqual(named[(7, 16)], 1)
        self.assertEqual(named[(8, 15)], 2)
        self.assertEqual(named[(8, 16)], 3)

    def test_timelines_differ_where_feedback_differs(self) -> None:
        self.assertEqual(T1["ticks"]["late_feedback"], T1["ticks"]["agreeing"])
        self.assertEqual(T2["ticks"]["late_feedback"], T2["ticks"]["agreeing"] + 1)
        self.assertNotEqual(T1["history"][2], T2["history"][2])
        self.assertEqual((T1["feedback_entries"], T2["feedback_entries"]), (1, 2))

    def test_both_boundary_kinds_are_covered(self) -> None:
        for timeline in (T1, T2):
            tags = {t for p in timeline["probes"] for t in p["tags"]}
            self.assertLessEqual({"expiry", "recorded"}, tags)
            self.assertIn(None, [p["revision"] for p in timeline["probes"]])


class ComparatorTests(unittest.TestCase):
    def test_exact_observation_passes_on_both_cases(self) -> None:
        for case in (SEED, HARBOR):
            self.assertEqual(
                compare_probes(case, T1["probes"], literal(case.name, T1["probes"])), []
            )
            self.assertEqual(
                compare_probes(case, T2["probes"], literal(case.name, T2["probes"])), []
            )

    def test_wrong_revision_with_the_same_rule_is_caught(self) -> None:
        observed = literal("A", T1["probes"])
        for item in observed:
            if (item["effective"], item["recorded"]) == (8, 16):
                item["revision"] = 1  # revision 1 has the same rule as revision 3
        self.assertTrue(compare_probes(SEED, T1["probes"], observed))
        self.assertEqual(compare_rules_only(SEED, T1["probes"], observed), [])

    def test_off_by_one_coordinates_and_values_are_caught(self) -> None:
        observed = literal("B", T1["probes"])
        observed[0] = {**observed[0], "effective": observed[0]["effective"] - 1}
        self.assertTrue(compare_probes(HARBOR, T1["probes"], observed))
        moved = literal("B", T1["probes"])
        moved[2] = {**moved[2], "revision": 2, "rule": "min 3"}
        self.assertTrue(compare_probes(HARBOR, T1["probes"], moved))

    def test_cross_timeline_expectations_reject(self) -> None:
        self.assertTrue(compare_probes(SEED, T1["probes"], literal("A", T2["probes"])))

    def test_missing_probe_is_caught(self) -> None:
        self.assertTrue(compare_probes(SEED, T1["probes"], literal("A", T1["probes"])[:-1]))

    def test_history_fields_are_compared(self) -> None:
        observed = [
            {**h, "rule": None if h["rule"] is None else RULES["A"][h["rule"]]}
            for h in T1["history"]
        ]
        self.assertEqual(compare_history(SEED, T1["history"], observed), [])
        observed[2] = {**observed[2], "recorded": 17}
        self.assertTrue(compare_history(SEED, T1["history"], observed))


if __name__ == "__main__":
    unittest.main()
