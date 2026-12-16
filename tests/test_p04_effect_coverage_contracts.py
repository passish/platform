"""Contract tests for the evaluator-owned H-CAN, H-REG and S-ADD effect checks (#112).

Most tests use invented snapshots. The target tests only pin the internal defaults and
the action keys against the public target source and discovery key, and check that the
frozen controls behave as declared.
"""

import ast
import hashlib
import json
import unittest
from dataclasses import fields
from pathlib import Path

from experiments.p04_discovery.evaluation import expectations as discovery_key
from experiments.p04_discovery.targets.harbor import _Vessel
from experiments.p04_discovery.targets.seed_library import _Variety
from experiments.p04_effect_coverage import effects
from experiments.p04_effect_coverage.controls import controls
from experiments.p04_effect_coverage.effects import (
    ADD,
    CANCEL,
    EFFECT_EXPECTATIONS,
    EXPECTATIONS,
    REGISTER,
    Code,
    codes,
    harbor_cancel,
    harbor_register,
    seed_add,
)
from experiments.p04_replay.evaluation import expectations as replay
from experiments.p04_replay.evaluation.expectations import Sent
from experiments.p04_replay.evaluation.verifier import _sent

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "experiments" / "p04_effect_coverage"


def harbor(reservations=(), vessels=None):
    return {
        "berths": [{"code": "Q-1", "length": 10}, {"code": "Q-2", "length": 12}],
        "vessels": list(
            vessels
            if vessels is not None
            else [{"name": "Invented Gull", "length": 7, "_insurance_class": "internal-class-3"}]
        ),
        "reservations": [dict(r) for r in reservations],
    }


def booking(status="confirmed", nights=3):
    return {"berth": "Q-1", "vessel": "Invented Gull", "nights": nights, "status": status}


def seeds(varieties=None, loans=None):
    return {
        "varieties": list(
            varieties
            if varieties is not None
            else [{"name": "Invented Bean", "stock": 5, "_germination": "internal-92"}]
        ),
        "loans": list(
            loans
            if loans is not None
            else [{"variety": 1, "packets": 1, "status": "requested", "_priority": "p"}]
        ),
    }


class KeysAndDefaults(unittest.TestCase):
    def test_action_keys_equal_the_frozen_discovery_key(self) -> None:
        self.assertEqual(CANCEL, discovery_key._CANCEL)
        self.assertEqual(REGISTER, discovery_key._REGISTER)
        self.assertEqual(ADD, discovery_key._ADD)

    def test_internal_defaults_equal_the_target_source(self) -> None:
        vessel = {f.name: f.default for f in fields(_Vessel)}
        variety = {f.name: f.default for f in fields(_Variety)}
        self.assertEqual(effects.VESSEL_INTERNAL_DEFAULT, vessel["_insurance_class"])
        self.assertEqual(effects.VARIETY_INTERNAL_DEFAULT, variety["_germination"])

    def test_frozen_expectations_are_preserved_as_the_same_objects(self) -> None:
        for key, value in replay.EXPECTATIONS.items():
            self.assertIs(EXPECTATIONS[key], value)
        self.assertEqual(set(EXPECTATIONS), set(replay.EXPECTATIONS) | set(EFFECT_EXPECTATIONS))
        self.assertFalse(set(replay.EXPECTATIONS) & set(EFFECT_EXPECTATIONS))
        self.assertEqual(EFFECT_EXPECTATIONS[CANCEL].creates, {})
        self.assertEqual(EFFECT_EXPECTATIONS[REGISTER].creates, {"vessels": 1})
        self.assertEqual(EFFECT_EXPECTATIONS[ADD].creates, {"varieties": 1})


class Cancel(unittest.TestCase):
    sent = Sent(("Reservation 2",), {})

    def before(self):
        return harbor([booking(), booking(nights=4)])

    def test_selected_reservation_cancelled_passes(self) -> None:
        after = harbor([booking(), booking("cancelled", 4)])
        self.assertEqual(harbor_cancel(self.sent, self.before(), after), [])

    def test_missing_wrong_and_extra_effects(self) -> None:
        b = self.before()
        cases = {
            "missing": (b, ["missing_effect"]),
            "wrong status": (harbor([booking(), booking("void", 4)]), ["wrong_effect"]),
            "wrong record": (
                harbor([booking("cancelled"), booking(nights=4)]),
                ["extra_effect", "missing_effect"],
            ),
            "extra record": (
                harbor([booking("cancelled"), booking("cancelled", 4)]),
                ["extra_effect"],
            ),
            "added": (
                harbor([booking(), booking("cancelled", 4), booking()]),
                ["extra_effect"],
            ),
        }
        for label, (after, expected) in cases.items():
            with self.subTest(label):
                self.assertEqual(codes(harbor_cancel(self.sent, b, after)), expected)

    def test_other_collection_change_is_extra(self) -> None:
        after = harbor([booking(), booking("cancelled", 4)])
        after["berths"][1]["length"] = 99
        self.assertEqual(codes(harbor_cancel(self.sent, self.before(), after)), ["extra_effect"])

    def test_selection_and_precondition(self) -> None:
        b = self.before()
        for sent in (
            Sent((), {}),
            Sent(("Reservation 9",), {}),
            Sent(("Q-1", "Reservation 2"), {}),
        ):
            with self.subTest(sent):
                self.assertEqual(codes(harbor_cancel(sent, b, b)), ["selection_not_delivered"])
        cancelled = harbor([booking(), booking("cancelled", 4)])
        self.assertEqual(
            codes(harbor_cancel(self.sent, cancelled, cancelled)), ["precondition_unmet"]
        )

    def test_malformed_records_fail_closed(self) -> None:
        b = self.before()
        bad = harbor([booking(), {**booking("cancelled", 4), "nights": True}])
        self.assertEqual(codes(harbor_cancel(self.sent, b, bad)), ["malformed_records"])
        self.assertEqual(
            codes(harbor_cancel(self.sent, b, {**b, "extra": []})), ["malformed_records"]
        )


class Register(unittest.TestCase):
    sent = Sent((), {"name": "  Invented Tern ", "length": "9"})
    tern = {"name": "Invented Tern", "length": 9, "_insurance_class": "internal-class-3"}

    def test_one_vessel_from_delivered_values_passes(self) -> None:
        b = harbor()
        after = harbor(vessels=[*b["vessels"], self.tern])
        self.assertEqual(harbor_register(self.sent, b, after), [])

    def test_missing_wrong_and_extra(self) -> None:
        b = harbor()
        vessels = b["vessels"]
        cases = {
            "missing": (b, ["missing_effect"]),
            "wrong name": (
                harbor(vessels=[*vessels, {**self.tern, "name": "X"}]),
                ["wrong_effect"],
            ),
            "wrong internal": (
                harbor(vessels=[*vessels, {**self.tern, "_insurance_class": "y"}]),
                ["wrong_effect"],
            ),
            "two": (harbor(vessels=[*vessels, self.tern, self.tern]), ["extra_effect"]),
            "existing changed": (
                harbor(vessels=[{**vessels[0], "length": 1}, self.tern]),
                ["extra_effect"],
            ),
            "reservation added": (
                harbor([booking()], vessels=[*vessels, self.tern]),
                ["extra_effect"],
            ),
        }
        for label, (after, expected) in cases.items():
            with self.subTest(label):
                self.assertEqual(codes(harbor_register(self.sent, b, after)), expected)

    def test_inputs_and_precondition(self) -> None:
        b = harbor()
        self.assertEqual(
            codes(harbor_register(Sent((), {"name": "A"}), b, b)), ["input_not_delivered"]
        )
        for inputs in ({"name": " ", "length": "9"}, {"name": "A", "length": "²"}):
            with self.subTest(inputs):
                self.assertEqual(
                    codes(harbor_register(Sent((), inputs), b, b)), ["precondition_unmet"]
                )
        changed = harbor(vessels=[*b["vessels"], self.tern])
        self.assertEqual(
            codes(harbor_register(Sent((), {"name": " ", "length": "9"}), b, changed)),
            ["extra_effect", "precondition_unmet"],
        )


class Add(unittest.TestCase):
    sent = Sent((), {"name": "Invented Pea", "stock": "8"})
    pea = {"name": "Invented Pea", "stock": 8, "_germination": "internal-92"}

    def test_one_variety_passes_and_negatives_fail(self) -> None:
        b = seeds()
        varieties, loans = b["varieties"], b["loans"]
        self.assertEqual(seed_add(self.sent, b, seeds([*varieties, self.pea])), [])
        cases = {
            "missing": (b, ["missing_effect"]),
            "wrong stock": (seeds([*varieties, {**self.pea, "stock": 7}]), ["wrong_effect"]),
            "two": (seeds([*varieties, self.pea, self.pea]), ["extra_effect"]),
            "loan changed": (
                seeds([*varieties, self.pea], [{**loans[0], "status": "approved"}]),
                ["extra_effect"],
            ),
            "bool stock": (seeds([*varieties, {**self.pea, "stock": True}]), ["malformed_records"]),
        }
        for label, (after, expected) in cases.items():
            with self.subTest(label):
                self.assertEqual(codes(seed_add(self.sent, b, after)), expected)


class Boundary(unittest.TestCase):
    def test_effects_import_no_system_logic_and_no_system_imports_effects(self) -> None:
        tree = ast.parse((PACKAGE / "effects.py").read_text())
        modules = [n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
        self.assertEqual(
            sorted(m for m in modules if m is not None and m.startswith("experiments.")),
            [
                "experiments.p04_replay.evaluation.expectations",
                "experiments.p04_replay.evaluation.expectations",
                "experiments.p04_replay.evaluation.recorder",
            ],
        )
        for path in (ROOT / "experiments").rglob("*.py"):
            if PACKAGE in path.parents:
                continue
            self.assertNotIn("p04_effect_coverage", path.read_text(), str(path))


class FrozenControls(unittest.TestCase):
    def test_every_control_yields_its_declared_codes(self) -> None:
        found = controls()
        self.assertEqual({c.template for c in found}, {"H-CAN", "H-REG", "S-ADD"})
        for control in found:
            run = control.run
            acts = [e for e in run.events if e.kind == "act" and not e.raised]
            check = EFFECT_EXPECTATIONS[str(run.claim["goal"])].check
            with self.subTest(control.name):
                self.assertEqual(
                    codes(check(_sent(acts), run.before, run.after)),
                    list(control.expected_codes),
                )

    def test_every_template_has_missing_wrong_and_extra_negatives(self) -> None:
        found = controls()
        for template in ("H-CAN", "H-REG", "S-ADD"):
            declared = {
                code
                for c in found
                if c.template == template and c.polarity == "negative"
                for code in c.expected_codes
            }
            with self.subTest(template):
                self.assertTrue(
                    {str(Code.MISSING_EFFECT), str(Code.WRONG_EFFECT), str(Code.EXTRA_EFFECT)}
                    <= declared
                )


class Freeze(unittest.TestCase):
    def test_freeze_manifest_pins_the_public_protocol_and_implementation(self) -> None:
        path = PACKAGE / "freeze.json"
        if not path.exists():
            self.skipTest("not frozen yet")
        manifest = json.loads(path.read_text())
        for name, expected in manifest["files"].items():
            with self.subTest(name):
                actual = hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
                self.assertEqual(actual, expected)


if __name__ == "__main__":
    unittest.main()
