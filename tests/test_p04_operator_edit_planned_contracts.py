"""Contract tests for planned orders and edits from a planned baseline (#127, v2).

They use the generic #111 port double only, never the two public evaluation targets,
so the version 2 interfaces were frozen before any measurement on those targets.
"""

from __future__ import annotations

import ast
import hashlib
import json
import unittest
from dataclasses import replace
from pathlib import Path

from experiments.p04_discovery.port import Control, Locator
from experiments.p04_integration.gate import admitted
from experiments.p04_integration.pipeline import Executed
from experiments.p04_operator_edit.edit import Edit, EditKind, commitment
from experiments.p04_operator_edit.planned import PlannedOrder, bind_order, order_seal
from experiments.p04_operator_edit.planned_replay import (
    PlannedExecution,
    PlannedGate,
    PlannedReplay,
)
from experiments.p04_promotion.gate import approve
from experiments.p04_replay.evaluation.recorder import records
from experiments.p04_replay.plan import Plan
from experiments.p04_replay.repair import Proposal, diagnose
from experiments.p04_replay.replay import Policy, Request, Run
from experiments.p04_resilient_replay.attempt import Completion, Outcome
from tests.test_p04_operator_edit_contracts import OPERATOR, RELABEL, REVIEWER, Bench, Counting
from tests.test_p04_replay_contracts import SCOPE, Shelf

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "experiments" / "p04_operator_edit"
CORE = ("planned.py", "planned_replay.py")


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _visible(dataset: str) -> tuple[str, str]:
    """Evaluator-side oracle on its own instance: a non-default row and choice."""
    app = Shelf()
    start = app.reset(dataset=dataset, role="writer")
    rows = [e.label for e in start.elements if e.control is Control.ROW]
    app.act(Locator(Control.ROW, rows[-1]), {})
    form = app.act(Locator(Control.BUTTON, "Open"), {})
    kinds = next(e.options for e in form.elements if e.name == "kind")
    return rows[-1], kinds[-1]


class Planned:
    """The version 1 double bench plus a planned replay and planned gate."""

    def __init__(self) -> None:
        self.bench = Bench()
        self.planned = PlannedReplay(self.bench.pipeline, self.bench.operators)
        self.gate = PlannedGate(self.bench.gate, self.planned.book)
        self.filing = self.bench.filing

    def arguments(self, dataset: str, qty: str = "4") -> tuple[tuple[str, str], ...]:
        row, kind = _visible(dataset)
        return (("s2.kind", kind), ("s2.qty", qty), ("{row-0}", row))

    def order(self, p: Plan, dataset: str, arguments: tuple[tuple[str, str], ...] = ()):
        return self.planned.bind(p, Request(SCOPE, p.role, dataset, Policy.DEMONSTRATED, arguments))

    def edit(self, p: Plan, at: str, **changes: object) -> Edit:
        base = Edit(SCOPE, p.procedure.key, p.digest, p.role, at, 2, "s2.qty", "4", "1",
                    OPERATOR)  # fmt: skip
        return replace(base, **changes)  # type: ignore[arg-type]

    def run(
        self, order: PlannedOrder, p: Plan, app: Shelf, *, edit: Edit | None = None
    ) -> PlannedExecution:
        result = self.planned.execute(
            order, p, app, order.request(), read=lambda: records(app), edit=edit
        )
        assert isinstance(result, PlannedExecution), result
        return result

    def state(self) -> tuple[object, ...]:
        return (*self.bench.state(), len(self.planned.book.records()), len(self.planned.log))


class BaselineTests(unittest.TestCase):
    def test_planned_inputs_replay_autonomously_with_the_planned_values(self) -> None:
        planned = Planned()
        p = planned.filing
        arguments = planned.arguments("fresh-30")
        order = planned.order(p, "fresh-30", arguments)
        result = planned.run(order, p, Shelf())
        attempt = result.executed.attempt
        self.assertIs(attempt.outcome, Outcome.PASSED)
        self.assertIs(attempt.completion, Completion.AUTONOMOUS)
        self.assertEqual(dict(attempt.run.bindings), dict(arguments))
        self.assertEqual(str(result.executed.evidence.verdict), "verified")
        self.assertFalse(result.record.assisted)
        self.assertIsNone(result.binding)

    def test_ordinary_baseline_without_arguments_is_autonomous(self) -> None:
        planned = Planned()
        order = planned.order(planned.filing, "fresh-31")
        result = planned.run(order, planned.filing, Shelf())
        self.assertIs(result.executed.attempt.completion, Completion.AUTONOMOUS)
        self.assertEqual(order.arguments, ())


class EditTests(unittest.TestCase):
    def test_edit_replaces_one_planned_number_and_keeps_the_other_planned_values(self) -> None:
        planned = Planned()
        p = planned.filing
        planned.bench.grant(p)
        arguments = planned.arguments("fresh-40")
        order = planned.order(p, "fresh-40", arguments)
        result = planned.run(order, p, Shelf(), edit=planned.edit(p, "fresh-40"))
        attempt = result.executed.attempt
        self.assertIs(attempt.outcome, Outcome.PASSED)
        self.assertIs(attempt.completion, Completion.ASSISTED)
        self.assertEqual(dict(attempt.run.bindings), {**dict(arguments), "s2.qty": "1"})
        self.assertEqual([(i.actor, i.step) for i in attempt.interventions], [(OPERATOR, 2)])
        assert result.binding is not None and result.record.edit is not None
        record = result.record.edit
        self.assertTrue(result.binding.dispatched)
        self.assertIs(record.kind, EditKind.REPLACE_INPUT)
        self.assertEqual(record.before, commitment(record.id, "s2.qty", "4"))
        self.assertEqual(record.after, commitment(record.id, "s2.qty", "1"))
        self.assertTrue(result.record.assisted)
        self.assertEqual(order.arguments, arguments)  # the sealed order is unchanged

    def test_edit_of_an_unplanned_number_expects_the_replayer_default(self) -> None:
        planned = Planned()
        p = planned.filing
        planned.bench.grant(p)
        order = planned.order(p, "fresh-41")
        edit = planned.edit(p, "fresh-41", expected="2", replacement="3")
        result = planned.run(order, p, Shelf(), edit=edit)
        self.assertEqual(dict(result.executed.attempt.run.bindings)["s2.qty"], "3")

    def test_refusals_before_dispatch_change_nothing(self) -> None:
        planned = Planned()
        p = planned.filing
        planned.bench.grant(p)
        d = "fresh-50"
        order = planned.order(p, d, planned.arguments(d))
        baseline = order.request()
        changed = tuple((k, "3" if k == "s2.qty" else v) for k, v in order.arguments)
        reordered = tuple(reversed(order.arguments))
        forged = replace(order, arguments=changed)
        cases: dict[str, tuple[PlannedOrder, Request, Edit | None, str]] = {
            "unattributed number change": (
                order, replace(baseline, overrides=changed), None, "unattributed"
            ),
            "unattributed change with an edit": (
                order, replace(baseline, overrides=changed), planned.edit(p, d), "unattributed"
            ),
            "reordered arguments": (
                order, replace(baseline, overrides=reordered), None, "unattributed"
            ),
            "missing planned argument": (
                order, replace(baseline, overrides=order.arguments[1:]), None, "unattributed"
            ),
            "boundary policy": (order, replace(baseline, policy=Policy.BOUNDARY), None, "unattr"),
            "another dataset": (order, replace(baseline, dataset="fresh-51"), None, "unattr"),
            "forged order": (forged, forged.request(), None, "registered"),
            "stale edit (default, not planned)": (
                order, baseline, planned.edit(p, d, expected="2"), "stale"
            ),
            "kind as plain text": (
                order, baseline, planned.edit(p, d, kind="replace_input"), "kind"
            ),
            "replacement not text": (order, baseline, planned.edit(p, d, replacement=1), "text"),
            "replacement outside bound": (
                order, baseline, planned.edit(p, d, replacement="5"), "violates"
            ),
            "replacement equals planned": (
                order, baseline, planned.edit(p, d, replacement="4"), "equals"
            ),
            "leading zero": (order, baseline, planned.edit(p, d, replacement="01"), "decimal"),
            "row input": (
                order, baseline, planned.edit(p, d, step=0, slot="{row-0}"), "cannot be edited"
            ),
            "choice input": (order, baseline, planned.edit(p, d, slot="s2.kind"), "cannot be"),
            "unknown input": (order, baseline, planned.edit(p, d, slot="s2.colour"), "unknown"),
            "ungranted actor": (order, baseline, planned.edit(p, d, actor="operator-x"), "grant"),
            "edit for another dataset": (
                order, baseline, planned.edit(p, d, dataset="fresh-51"), "dataset"
            ),
            "stale plan digest": (order, baseline, planned.edit(p, d, digest="0" * 16), "stale"),
        }  # fmt: skip
        for name, (o, request, edit, message) in cases.items():
            with self.subTest(name):
                app, before = Counting(Shelf()), planned.state()
                with self.assertRaisesRegex(ValueError, message):
                    planned.planned.execute(
                        o, p, app, request, read=lambda: records(Shelf()), edit=edit
                    )
                self.assertEqual((app.calls, planned.state()), (0, before))
        with self.assertRaisesRegex(ValueError, "plan differs"):
            planned.planned.execute(
                order, planned.bench.harness.plans[1], Shelf(), baseline,
                read=lambda: records(Shelf()),
            )  # fmt: skip
        # the untouched order then runs once, and never twice
        planned.run(order, p, Shelf())
        with self.assertRaisesRegex(ValueError, "already executed"):
            planned.run(order, p, Shelf())


class BindTests(unittest.TestCase):
    def test_bind_refuses_unknown_duplicate_and_invalid_fields(self) -> None:
        planned = Planned()
        p = planned.filing
        knowledge = planned.bench.harness.session.knowledge
        good = Request(SCOPE, p.role, "fresh-60")
        cases: dict[str, tuple[Request, str]] = {
            "unknown input": (replace(good, overrides=(("s9.x", "1"),)), "unknown"),
            "duplicate input": (
                replace(good, overrides=(("s2.qty", "1"), ("s2.qty", "2"))), "duplicate"
            ),
            "value not text": (replace(good, overrides=(("s2.qty", 1),)), "text"),
            "padded value": (replace(good, overrides=(("s2.kind", " Teal"),)), "padded"),
            "invalid number": (replace(good, overrides=(("s2.qty", "1.5"),)), "decimal"),
            "number outside bound": (replace(good, overrides=(("s2.qty", "5"),)), "violates"),
            "list of arguments": (replace(good, overrides=[("s2.qty", "1")]), "tuple"),
            "another tenant": (
                replace(good, scope=replace(SCOPE, tenant="tenant-double-other")), "scope"
            ),
            "another role": (replace(good, role="checker"), "role"),
            "padded dataset": (replace(good, dataset=" fresh-60"), "dataset"),
        }  # fmt: skip
        for name, (request, message) in cases.items():
            with self.subTest(name), self.assertRaisesRegex(ValueError, message):
                bind_order(p, request, knowledge=knowledge, order_id="order-x")
        order = bind_order(p, good, knowledge=knowledge, order_id="order-x")
        self.assertEqual(order.seal, order_seal(order))
        planned.planned.bind(p, good)
        with self.assertRaisesRegex(ValueError, "already registered"):
            planned.planned.bind(p, good)
        with self.assertRaisesRegex(ValueError, "sealed"):
            planned.planned.book.register(replace(order, id="order-y", seal="0"))


class PromotionTests(unittest.TestCase):
    def _proposal(self, planned: Planned) -> Proposal:
        app = Shelf(release="shelf 2", labels=RELABEL)
        order = planned.order(planned.filing, "fresh-10")
        original = planned.run(order, planned.filing, app).executed.attempt.run
        planned.bench.harness.session.explore(app)
        proposal = diagnose(planned.filing, original, planned.bench.harness.session)
        assert isinstance(proposal, Proposal), proposal
        return proposal

    def _refused(self, planned: Planned, proposal: Proposal, runs: tuple[Run, ...]) -> list[str]:
        bench = planned.bench
        approval = approve(
            REVIEWER, proposal, proposal.plan.procedure, runs, bench.ledger, bench.grants
        )
        messages = []
        for call in ("approve", "promote"):
            before = planned.state()
            with self.assertRaises(ValueError) as caught:
                if call == "approve":
                    planned.gate.approve(
                        REVIEWER, proposal, proposal.plan.procedure, runs, ledger=bench.ledger,
                        grants=bench.grants, clarifications=bench.clarifications,
                    )  # fmt: skip
                else:
                    planned.gate.promote(
                        proposal, current=proposal.plan.procedure, runs=runs, approval=approval
                    )
            self.assertEqual(planned.state(), before)
            messages.append(str(caught.exception))
        return messages

    def test_edited_and_unaudited_reproductions_are_refused_then_baselines_promote(self) -> None:
        planned = Planned()
        bench = planned.bench
        proposal = self._proposal(planned)
        candidate = proposal.candidate
        bench.grant(candidate)
        bench.grants.grant(SCOPE, candidate.procedure.key, REVIEWER)
        app = Shelf(release="shelf 2", labels=RELABEL)
        genuine = planned.run(planned.order(candidate, "fresh-11"), candidate, app)
        edited = planned.run(
            planned.order(candidate, "fresh-12", (("s2.qty", "4"),)), candidate, app,
            edit=planned.edit(candidate, "fresh-12"),
        )  # fmt: skip
        self.assertIs(edited.executed.attempt.completion, Completion.ASSISTED)
        legacy = bench.pipeline.execute(
            candidate, app,
            Request(SCOPE, candidate.role, "fresh-14", overrides=(("s2.qty", "3"),)),
            read=lambda: records(app),
        )  # fmt: skip
        assert isinstance(legacy, Executed)
        one = genuine.executed.attempt.run
        # the frozen integrated admission alone admits the unattributed raw override
        admitted(proposal, (one, legacy.attempt.run), bench.book, bench.ledger,
                 bench.clarifications)  # fmt: skip
        for message in self._refused(planned, proposal, (one, edited.executed.attempt.run)):
            self.assertIn("assisted: operator replace_input", message)
        for message in self._refused(planned, proposal, (one, legacy.attempt.run)):
            self.assertIn("unaudited", message)
        two = planned.run(planned.order(candidate, "fresh-13"), candidate, app).executed
        runs = (one, two.attempt.run)
        approval = planned.gate.approve(
            REVIEWER, proposal, proposal.plan.procedure, runs, ledger=bench.ledger,
            grants=bench.grants, clarifications=bench.clarifications,
        )  # fmt: skip
        result = planned.gate.promote(
            proposal, current=proposal.plan.procedure, runs=runs, approval=approval
        )
        self.assertEqual(result.promotion.promotion.procedure, proposal.repair.candidate)
        self.assertEqual(bench.frozen.consumed, {one.id, two.attempt.run.id})

    def test_unaudited_or_edited_original_failure_is_refused(self) -> None:
        for kind in ("legacy", "edited"):
            with self.subTest(kind):
                planned = Planned()
                bench = planned.bench
                app = Shelf(release="shelf 2", labels=RELABEL)
                if kind == "legacy":
                    proposal, _ = bench.proposal()
                else:
                    bench.grant(planned.filing)
                    order = planned.order(planned.filing, "fresh-10", (("s2.qty", "4"),))
                    run = planned.run(
                        order, planned.filing, app, edit=planned.edit(planned.filing, "fresh-10")
                    ).executed.attempt.run
                    bench.harness.session.explore(app)
                    found = diagnose(planned.filing, run, bench.harness.session)
                    assert isinstance(found, Proposal)
                    proposal = found
                candidate = proposal.candidate
                bench.grants.grant(SCOPE, candidate.procedure.key, REVIEWER)
                runs = tuple(
                    planned.run(planned.order(candidate, d), candidate, app).executed.attempt.run
                    for d in ("fresh-11", "fresh-12")
                )
                expected = "unaudited" if kind == "legacy" else "assisted: operator replace_input"
                for message in self._refused(planned, proposal, runs):
                    self.assertIn(expected, message)
                    self.assertIn("original failure", message)


class BoundaryTests(unittest.TestCase):
    def test_core_modules_have_no_target_vocabulary_or_target_imports(self) -> None:
        banned = ("seed", "harbor", "berth", "packet", "loan", "skipper", "curator", "scenario")
        for name in CORE:
            source = (PACKAGE / name).read_text()
            for node in ast.walk(ast.parse(source)):
                if isinstance(node, ast.ImportFrom):
                    module = node.module or ""
                    self.assertFalse(
                        any(b in module for b in (*banned, "targets", ".run")), (name, module)
                    )
            for word in banned:
                self.assertNotIn(word, source.lower(), (name, word))

    def test_version_1_files_and_results_are_unchanged(self) -> None:
        manifest = json.loads((PACKAGE / "freeze.json").read_text())
        for relative, digest in manifest["files"].items():
            with self.subTest(relative):
                self.assertEqual(_sha(ROOT / relative), digest)
        pins = json.loads((PACKAGE / "freeze-2.json").read_text())["pins"]
        for relative, digest in pins.items():
            with self.subTest(relative):
                self.assertEqual(_sha(ROOT / relative), digest)

    def test_this_contract_matches_its_freeze_manifest(self) -> None:
        pinned = json.loads((PACKAGE / "freeze-2.json").read_text())["files"]
        for relative, digest in pinned.items():
            with self.subTest(relative):
                self.assertEqual(_sha(ROOT / relative), digest)


if __name__ == "__main__":
    unittest.main()
