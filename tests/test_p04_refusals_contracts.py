"""Contract tests for typed repair refusals (#132).

They use the generic #111 contract double only, never the two public evaluation
targets, so the typed entry point, the protocol and its limits could be frozen before
any measurement on those targets. The double runs the same three studies the harness
runs later.
"""

from __future__ import annotations

import ast
import hashlib
import json
import unittest
from dataclasses import replace
from pathlib import Path
from typing import Any, ClassVar, cast, override

from experiments.p04_learning.claims import Scope
from experiments.p04_learning.procedures import Procedure, Step
from experiments.p04_refusals import regressions
from experiments.p04_refusals import run as harness
from experiments.p04_refusals.catalogue import Catalogue
from experiments.p04_refusals.compare import structure
from experiments.p04_refusals.entry import Admitted
from experiments.p04_refusals.mapping import (
    SCHEMA,
    submission_for,
    submission_from_document,
    submission_to_document,
)
from experiments.p04_refusals.model import (
    PREREG3,
    REASON_FOR,
    Difference,
    Dimension,
    Reason,
    Refusal,
    StepSpec,
    Submission,
    classify,
)
from experiments.p04_refusals.shape import run_shape
from experiments.p04_replay.replay import Run
from experiments.p04_replay.scenario import Target
from tests.test_p04_replay_contracts import CHECK, EXPECT, FILE, QTY, SCOPE, Shelf

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "experiments" / "p04_refusals"
CORE = ("model.py", "compare.py", "shape.py", "mapping.py", "catalogue.py", "entry.py")
VOCABULARY = ("seed", "harbor", "berth", "vessel", "packet", "variety", "loan", "shelf")

DOUBLE = harness.Setup(
    Target(
        name="D",
        scope=SCOPE,
        demonstrations=(FILE, CHECK),
        owner="owner",
        subject=QTY,
        approve="max 4",
        relabel_release="shelf 2",
        relabel=(("Save", "Store"),),
        regression_release="shelf 3",
        regression=(),
        correction="max 3",
    ),
    Shelf,
    EXPECT,
)


def _procedure(*steps: tuple[str, str, str]) -> Procedure:
    return Procedure(Scope("t", "p"), "procedure:k", 1, tuple(Step(*s) for s in steps))


ORIGINAL = _procedure(
    ("open", "row:a", "navigate|/a"),
    ("edit", "button:Open", "navigate|/a/form"),
    ("save", "button:Save", "create|/b"),
)


def _specs(procedure: Procedure, **changes: tuple[int, str, str]) -> tuple[StepSpec, ...]:
    steps = [StepSpec(s.action, s.locator, s.assertion) for s in procedure.steps]
    steps[2] = replace(steps[2], locator="button:Store")
    for _, (index, name, value) in changes.items():
        steps[index] = replace(steps[index], **{name: value})
    return tuple(steps)


def _reason(found: tuple[Difference, ...]) -> Reason:
    return classify(found) if found else Reason.UNCLASSIFIED


class MappingTableTests(unittest.TestCase):
    def test_every_dimension_maps_once_and_nine_reasons_are_reachable(self) -> None:
        self.assertEqual(set(REASON_FOR), set(Dimension))
        self.assertEqual(len(PREREG3), 9)
        self.assertLessEqual(PREREG3, set(REASON_FOR.values()))
        self.assertEqual(
            sorted(str(r) for r in PREREG3), sorted(harness.protocol()["reasons"]["prereg3"])
        )

    def test_classify_never_chooses_between_classes(self) -> None:
        one = Difference(Dimension.ASSERTION, "step 0", "a", "b")
        two = Difference(Dimension.LOCATOR_OUTSIDE_FAILURE, "step 1", "c", "d")
        shape = Difference(Dimension.SHAPE, "revision", "int", "bool")
        self.assertIs(classify((one,)), Reason.ASSERTION_CHANGED)
        self.assertIs(classify((one, one)), Reason.ASSERTION_CHANGED)
        self.assertIs(classify((one, two)), Reason.AMBIGUOUS)
        self.assertIs(classify((one, shape)), Reason.MALFORMED)
        self.assertIs(classify(()), Reason.UNCLASSIFIED)


class StructureTests(unittest.TestCase):
    def test_single_defects_are_attributed(self) -> None:
        cases = {
            "twin": ((), None),
            "assertion": (_specs(ORIGINAL, a=(0, "assertion", "x")), Reason.ASSERTION_CHANGED),
            "locator": (
                _specs(ORIGINAL, a=(1, "locator", "button:Go")),
                Reason.LOCATOR_CHANGED_OUTSIDE_FAILURE,
            ),
            "action": (_specs(ORIGINAL, a=(1, "action", "other")), Reason.UNCLASSIFIED),
        }  # fmt: skip
        for name, (steps, expected) in cases.items():
            with self.subTest(name):
                found = structure(ORIGINAL, "r", 2, "r", steps or _specs(ORIGINAL))
                if expected is None:
                    self.assertEqual(found, ())
                else:
                    self.assertIs(_reason(found), expected)

    def test_reorder_removal_insertion_and_role(self) -> None:
        twin = list(_specs(ORIGINAL))
        swapped = (twin[1], twin[0], twin[2])
        self.assertIs(_reason(structure(ORIGINAL, "r", 2, "r", swapped)), Reason.STEP_ORDER_CHANGED)
        failing_moved = (twin[2], twin[0], twin[1])
        self.assertIs(
            _reason(structure(ORIGINAL, "r", 2, "r", failing_moved)), Reason.STEP_ORDER_CHANGED
        )
        removed = (twin[1], twin[2])
        self.assertIs(_reason(structure(ORIGINAL, "r", 2, "r", removed)), Reason.STEP_COUNT_CHANGED)
        inserted = (twin[0], twin[0], twin[1], twin[2])
        self.assertIs(
            _reason(structure(ORIGINAL, "r", 2, "r", inserted)), Reason.STEP_COUNT_CHANGED
        )
        self.assertIs(_reason(structure(ORIGINAL, "r", 2, "s", tuple(twin))), Reason.ROLE_CHANGED)

    def test_multiple_or_unattributable_defects_are_ambiguous(self) -> None:
        twin = list(_specs(ORIGINAL))
        edited = replace(twin[0], assertion="x")
        cases = {
            "assertion and locator": _specs(
                ORIGINAL, a=(0, "assertion", "x"), b=(1, "locator", "button:Go")
            ),
            "two assertions": _specs(ORIGINAL, a=(0, "assertion", "x"), b=(1, "assertion", "y")),
            "swap and edit": (twin[1], edited, twin[2]),
            "removal and edit": (edited, twin[2]),
            "swap and moved locator": (replace(twin[1], locator="button:Go"), twin[0], twin[2]),
        }
        for name, steps in cases.items():
            with self.subTest(name):
                self.assertIs(_reason(structure(ORIGINAL, "r", 2, "r", steps)), Reason.AMBIGUOUS)

    def test_reorder_with_repeated_steps_is_not_aligned_by_guess(self) -> None:
        repeated = _procedure(
            ("open", "row:a", "navigate|/a"),
            ("open", "row:b", "navigate|/a"),
            ("save", "button:Save", "create|/b"),
        )
        steps = (
            StepSpec("save", "button:Store", "create|/b"),
            StepSpec("open", "row:a", "navigate|/a"),
            StepSpec("open", "row:b", "navigate|/a"),
        )
        found = structure(repeated, "r", 2, "r", steps)
        self.assertIn(Dimension.ALIGNMENT, {d.dimension for d in found})
        self.assertIs(_reason(found), Reason.AMBIGUOUS)

    def test_unchanged_failing_locator_is_not_a_repair(self) -> None:
        same = tuple(StepSpec(s.action, s.locator, s.assertion) for s in ORIGINAL.steps)
        found = structure(ORIGINAL, "r", 2, "r", same)
        self.assertEqual([d.dimension for d in found], [Dimension.FAILING_LOCATOR_UNCHANGED])


class SubmissionMapperTests(unittest.TestCase):
    def _valid(self) -> Submission:
        return Submission("t", "p", "procedure:k", 1, "abc", 2, "r", _specs(ORIGINAL), "run-1")

    def test_round_trip(self) -> None:
        document = submission_to_document(self._valid())
        self.assertEqual(document["schema"], SCHEMA)
        self.assertEqual(submission_from_document(document), self._valid())

    def test_lookalikes_and_unknown_fields_are_shape_differences(self) -> None:
        good = submission_to_document(self._valid())
        steps = cast(list[dict[str, str]], good["steps"])
        cases: dict[str, Any] = {
            "bool revision": good | {"revision": True},
            "float base": good | {"base_revision": 1.0},
            "zero revision": good | {"revision": 0},
            "padded role": good | {"role": " r"},
            "blank run": good | {"failed_run": " "},
            "unknown field": good | {"verified": True},
            "wrong schema": good | {"schema": "other"},
            "empty steps": good | {"steps": []},
            "step with extra key": good | {"steps": [steps[0] | {"x": 1}, *steps[1:]]},
            "blank assertion": good | {"steps": [steps[0] | {"assertion": ""}, *steps[1:]]},
            "not a mapping": ["schema"],
        }
        for name, document in cases.items():
            with self.subTest(name):
                parsed = submission_from_document(document)
                self.assertIsInstance(parsed, tuple)
                assert isinstance(parsed, tuple)
                self.assertTrue(parsed)
                self.assertEqual({d.dimension for d in parsed}, {Dimension.SHAPE})


class CatalogueTests(unittest.TestCase):
    def test_register_once_and_advance_only_from_current(self) -> None:
        bench = harness.Bench(DOUBLE, harness.limits_from(harness.protocol()))
        first = bench.plans[0]
        catalogue = Catalogue()
        catalogue.register(first)
        with self.assertRaises(ValueError):
            catalogue.register(first)
        promoted = first.with_procedure(replace(first.procedure, revision=2))
        catalogue.advance(first, promoted)
        self.assertEqual(catalogue.current(first.procedure.scope, first.procedure.key), promoted)
        self.assertEqual(catalogue.known(first.digest), first)
        with self.assertRaises(ValueError):
            catalogue.advance(first, promoted)


class DoubleStudies(unittest.TestCase):
    """The three studies of the harness on the contract double."""

    result: ClassVar[dict[str, Any]]

    @classmethod
    @override
    def setUpClass(cls) -> None:
        document = harness.protocol()
        cls.result = harness.measure_target(
            DOUBLE, harness.limits_from(document), document["controls"]
        )

    def test_every_check_passes_on_the_double(self) -> None:
        failed = {k: v for k, v in self.result["checks"].items() if not v}
        mismatched = {
            control: (observed.get("stage"), observed.get("reason"))
            for control, observed in self.result["observed"].items()
            if not self.result["matches"].get(control, False)
        }
        self.assertEqual(failed, {}, mismatched)

    def test_each_refusal_lists_its_differences(self) -> None:
        for control, observed in self.result["observed"].items():
            with self.subTest(control):
                record = observed["record"]
                if record["delegated"] is None:
                    self.assertTrue(record["differences"])
                else:
                    self.assertEqual(record["differences"], [])
                    self.assertTrue(record["note"])

    def test_role_change_names_the_role_field_only(self) -> None:
        for control in ("C09", "C18"):
            differences = self.result["observed"][control]["record"]["differences"]
            self.assertEqual([d[0] for d in differences], ["evidence_role"], control)

    def test_mixed_and_uniform_unsuccessful_differ(self) -> None:
        observed = self.result["observed"]
        self.assertEqual(observed["C12"]["reason"], "evidence_outcomes_mixed")
        self.assertEqual(observed["C13"]["reason"], "evidence_unsuccessful")


class DeskEdgeTests(unittest.TestCase):
    """Limits, unknown ids and lookalike components on the double, all atomic."""

    @override
    def setUp(self) -> None:
        self.bench = harness.Bench(DOUBLE, harness.limits_from(harness.protocol()))
        p, self.failed = self.bench.failure()
        proposal = self.bench.diagnosed(p, self.failed)
        self.twin = submission_for(p, proposal.repair.candidate, self.failed.id)

    def _refused(self, action: Any) -> Any:
        before = self.bench.state()
        result = action()
        self.assertIsInstance(result, Refusal)
        self.assertEqual(self.bench.state(), before)
        return result

    def test_limits_and_counts(self) -> None:
        long = replace(self.twin, steps=self.twin.steps * 6)
        self.assertIs(self._refused(lambda: self.bench.desk.admit(long)).reason, Reason.OVER_LIMIT)
        admitted = self.bench.desk.admit(self.twin)
        assert isinstance(admitted, Admitted)
        candidate = admitted.proposal.candidate
        runs = tuple(self.bench.run(candidate, f"fresh-7{i}") for i in range(5))
        self.bench.grants.grant(SCOPE, candidate.procedure.key, harness.REVIEWER)
        desk = self.bench.desk
        many = self._refused(lambda: desk.approve(admitted.id, harness.REVIEWER, runs))
        self.assertIs(many.reason, Reason.OVER_LIMIT)
        one = self._refused(lambda: desk.approve(admitted.id, harness.REVIEWER, runs[:1]))
        self.assertIs(one.reason, Reason.UNCLASSIFIED)
        self.assertEqual([d.dimension for d in one.differences], [Dimension.EVIDENCE_COUNT])

    def test_unknown_ids_lookalikes_and_foreign_failures(self) -> None:
        desk = self.bench.desk
        unknown = self._refused(lambda: desk.approve("admission-9999", harness.REVIEWER, ()))
        self.assertEqual([d.dimension for d in unknown.differences], [Dimension.ADMISSION])
        missing = self._refused(lambda: desk.promote("approval-9999", ()))
        self.assertEqual([d.dimension for d in missing.differences], [Dimension.APPROVAL])
        lookalike = replace(self.twin, revision=True)  # type: ignore[arg-type]
        self.assertIs(self._refused(lambda: desk.admit(lookalike)).reason, Reason.MALFORMED)
        nowhere = replace(self.twin, failed_run="run-9999")
        found = self._refused(lambda: desk.admit(nowhere))
        self.assertEqual([d.dimension for d in found.differences], [Dimension.FAILURE_RECORD])
        other = replace(self.twin, procedure="procedure:unknown")
        found = self._refused(lambda: desk.admit(other))
        self.assertEqual([d.dimension for d in found.differences], [Dimension.SUBJECT])
        based = replace(self.twin, base_revision=2)
        found = self._refused(lambda: desk.admit(based))
        self.assertEqual({d.dimension for d in found.differences}, {Dimension.BASE})
        admitted = desk.admit(self.twin)
        assert isinstance(admitted, Admitted)
        automation = self._refused(lambda: desk.approve(admitted.id, "Replayer", ()))
        self.assertIn(Dimension.REVIEWER, {d.dimension for d in automation.differences})


class RediscoveredLocatorTests(unittest.TestCase):
    def test_failing_locator_must_be_the_rediscovered_one(self) -> None:
        twin = _specs(ORIGINAL)
        exact = structure(ORIGINAL, "r", 2, "r", twin, "button:Store")
        self.assertEqual(exact, ())
        for name, locator in (("label", "button:Elsewhere"), ("control", "link:Store")):
            with self.subTest(name):
                steps = _specs(ORIGINAL, a=(2, "locator", locator))
                found = structure(ORIGINAL, "r", 2, "r", steps, "button:Store")
                self.assertEqual(
                    [d.dimension for d in found], [Dimension.FAILING_LOCATOR_NOT_REDISCOVERED]
                )
                self.assertIs(_reason(found), Reason.UNCLASSIFIED)
        both = _specs(ORIGINAL, a=(2, "locator", "button:Elsewhere"), b=(0, "assertion", "x"))
        self.assertIs(
            _reason(structure(ORIGINAL, "r", 2, "r", both, "button:Store")), Reason.AMBIGUOUS
        )
        swapped = (twin[1], twin[0], replace(twin[2], locator="button:Elsewhere"))
        self.assertIs(
            _reason(structure(ORIGINAL, "r", 2, "r", swapped, "button:Store")), Reason.AMBIGUOUS
        )
        removed = (twin[1], replace(twin[2], locator="button:Elsewhere"))
        self.assertIs(
            _reason(structure(ORIGINAL, "r", 2, "r", removed, "button:Store")), Reason.AMBIGUOUS
        )


class RunShapeTests(unittest.TestCase):
    failed: ClassVar[Run]

    @classmethod
    @override
    def setUpClass(cls) -> None:
        bench = harness.Bench(DOUBLE, harness.limits_from(harness.protocol()))
        cls.failed = bench.failure()[1]

    def test_valid_run_has_no_shape_problem(self) -> None:
        self.assertEqual(run_shape(0, self.failed), ())

    def test_lookalikes_are_reported_without_raising(self) -> None:
        run = self.failed
        request = run.request
        cases: dict[str, object] = {
            "not a run": "run-0001",
            "request None": replace(run, request=None),  # type: ignore[arg-type]
            "list id": replace(run, id=[]),  # type: ignore[arg-type]
            "blank id": replace(run, id=" "),
            "bool revision": replace(run, revision=True),
            "float revision": replace(run, revision=1.0),  # type: ignore[arg-type]
            "text status": replace(run, status="passed"),  # type: ignore[arg-type]
            "int cleaned": replace(run, cleaned=1),  # type: ignore[arg-type]
            "list steps": replace(run, steps=list(run.steps)),  # type: ignore[arg-type]
            "bool pin": replace(run, decisions=(("x", True),)),
            "dict scope": replace(run, request=replace(request, scope={})),  # type: ignore[arg-type]
            "list role": replace(run, request=replace(request, role=[])),  # type: ignore[arg-type]
        }
        for name, value in cases.items():
            with self.subTest(name):
                found = run_shape(3, value)
                self.assertTrue(found)
                self.assertEqual({d.dimension for d in found}, {Dimension.EVIDENCE_SHAPE})
                self.assertTrue(all(d.where.startswith("runs[3]") for d in found))


class DoubleRegressions(unittest.TestCase):
    """The 1.1 probes on the contract double."""

    def test_every_probe_as_fixed_and_the_twin_then_promotes_once(self) -> None:
        expected = regressions.manifest()["regressions"]["probes"]
        result = regressions.score(
            regressions.study(DOUBLE, harness.limits_from(harness.protocol())), expected
        )
        self.assertEqual({k: v for k, v in result["checks"].items() if not v}, {})
        self.assertEqual(result["twin"]["promotions"], 1)


class NoForeignSourceTests(unittest.TestCase):
    """The typed entry point reads no case ids, expectations, tampers or messages."""

    def test_core_has_no_target_vocabulary_or_harness_imports(self) -> None:
        for name in CORE:
            text = (PACKAGE / name).read_text()
            lowered = text.lower()
            for word in VOCABULARY:
                self.assertNotIn(word, lowered, f"{name}: {word}")
            for node in ast.walk(ast.parse(text)):
                if isinstance(node, ast.ImportFrom) and node.module is not None:
                    self.assertNotIn("targets", node.module, name)
                    self.assertFalse(node.module.endswith(".run"), name)
                    self.assertFalse(node.module.endswith(".scenario"), name)
                    self.assertNotIn("p04_acceptance", node.module, name)

    def test_no_reason_is_read_from_text_or_protocol(self) -> None:
        text = (PACKAGE / "entry.py").read_text()
        tree = ast.parse(text)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                self.assertNotIn(node.func.attr, {"startswith", "endswith", "find", "search"})
        for name in CORE:
            source = (PACKAGE / name).read_text()
            self.assertNotIn("protocol", source.replace("Protocol", ""), name)
            self.assertNotIn("C0", source, name)
        reasons = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "Reason"
        ]
        self.assertEqual({n.attr for n in reasons}, {"UNCLASSIFIED"})


class FreezeTests(unittest.TestCase):
    def test_v1_manifest_protocol_and_results_are_kept_byte_for_byte(self) -> None:
        latest = regressions.manifest()
        self.assertEqual(latest["contract"], "p04-refusals-1.1")
        self.assertEqual(
            sorted(latest["pins"]), ["evidence/results.json", "freeze.json", "protocol.json"]
        )
        for name, expected in latest["pins"].items():
            with self.subTest(file=name):
                self.assertEqual(
                    hashlib.sha256((PACKAGE / name).read_bytes()).hexdigest(), expected
                )
        v1 = json.loads((PACKAGE / "freeze.json").read_text())
        self.assertEqual(v1["contract"], harness.protocol()["contract"])
        self.assertEqual(
            sorted(latest["changed_since_p04-refusals-1"]),
            sorted(n for n, h in v1["files"].items() if latest["files"][n] != h),
        )

    def test_frozen_files_match_the_current_manifest(self) -> None:
        manifest = regressions.manifest()
        for name, expected in manifest["files"].items():
            with self.subTest(file=name):
                self.assertEqual(
                    hashlib.sha256((PACKAGE / name).read_bytes()).hexdigest(), expected
                )

    def test_earlier_freezes_are_unchanged(self) -> None:
        self.assertTrue(harness.frozen_manifests())

    def test_protocol_lists_every_control_and_check(self) -> None:
        document = harness.protocol()
        self.assertEqual(sorted(document["controls"]), [f"C{i:02d}" for i in range(1, 25)])
        self.assertEqual(sorted(document["checks"]), sorted(f"R{i}" for i in range(1, 11)))
        self.assertEqual(harness.limits_from(document), harness.Limits())


if __name__ == "__main__":
    unittest.main()
