"""Contract tests for plan-snapshot binding (#127, version 3).

They use the generic #111 port double only, never the two public evaluation targets,
so the version 3 interfaces were frozen before any measurement on those targets.
"""

from __future__ import annotations

import ast
import hashlib
import json
import unittest
from dataclasses import replace
from pathlib import Path

from experiments.p04_discovery.knowledge import Bound
from experiments.p04_operator_edit.edit import Edit, EditKind
from experiments.p04_operator_edit.planned import PlannedOrder
from experiments.p04_operator_edit.planned_replay import PlannedExecution
from experiments.p04_operator_edit.snapshot import plan_snapshot, same_typed_request
from experiments.p04_operator_edit.snapshot_replay import SnapshotGate, SnapshotReplay
from experiments.p04_promotion.gate import approve
from experiments.p04_replay.evaluation.recorder import records
from experiments.p04_replay.plan import Plan, SlotKind
from experiments.p04_replay.repair import Proposal, diagnose
from experiments.p04_replay.replay import Policy, Request, Run
from experiments.p04_resilient_replay.attempt import Completion, Outcome
from tests.test_p04_operator_edit_contracts import RELABEL, REVIEWER, Counting
from tests.test_p04_operator_edit_planned_contracts import Planned
from tests.test_p04_replay_contracts import SCOPE, Shelf

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "experiments" / "p04_operator_edit"
CORE = ("snapshot.py", "snapshot_replay.py")


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _slots(p: Plan, name: str, **changes: object) -> Plan:
    return replace(
        p,
        slots=tuple(replace(s, **changes) if s.name == name else s for s in p.slots),  # type: ignore[arg-type]
    )


def _pin(p: Plan, **changes: object) -> Plan:
    return replace(p, constraints=tuple(replace(c, **changes) for c in p.constraints))  # type: ignore[arg-type]


def mutations(p: Plan) -> dict[str, Plan]:
    """Plans rebuilt after binding; the procedure digest is unchanged unless noted."""
    steps = p.procedure.steps
    edited_step = replace(steps[-1], assertion=steps[-1].assertion + "x")
    return {
        "number default changed": _slots(p, "s2.qty", demonstrated="4"),
        "choice ordinal changed": _slots(p, "s2.kind", ordinal=1),
        "row ordinal changed": _slots(p, "{row-0}", ordinal=1),
        "slot kind changed": _slots(p, "s2.qty", kind=SlotKind.TEXT),
        "slot field changed": _slots(p, "s2.qty", field="field:other"),
        "slot removed": replace(p, slots=p.slots[:-1]),
        "slot added": replace(p, slots=(*p.slots, replace(p.slots[-1], name="s2.extra"))),
        "constraint value changed": _pin(p, value=3),
        "pin revision changed": _pin(p, revision=2),
        "bound changed": _pin(p, bound=Bound.MIN),
        "constraint removed": replace(p, constraints=()),
        "release changed": replace(p, release=p.release + " b"),
        "demonstration dataset changed": replace(p, demonstration_dataset="other"),
        "step assertion changed (digest)": p.with_procedure(
            replace(p.procedure, steps=(*steps[:-1], edited_step))
        ),
        "boolean ordinal": _slots(p, "s2.kind", ordinal=False),
        "float ordinal": _slots(p, "s2.kind", ordinal=0.0),
        "boolean pin revision": _pin(p, revision=True),
        "float constraint value": _pin(p, value=4.0),
        "float slot step": _slots(p, "s2.qty", step=2.0),
        "kind as plain text": _slots(p, "s2.qty", kind="number"),
        "bound as plain text": _pin(p, bound="max"),
        "slots as a list": replace(p, slots=list(p.slots)),  # type: ignore[arg-type]
    }


class Snap:
    """The version 2 double bench with a snapshot replay and gate on top."""

    def __init__(self) -> None:
        self.planned = Planned()
        self.replay = SnapshotReplay(self.planned.planned)
        self.gate = SnapshotGate(self.planned.gate, self.replay)
        self.filing = self.planned.filing

    def order(self, p: Plan, dataset: str, arguments: tuple[tuple[str, str], ...] = ()):
        return self.replay.bind(p, Request(SCOPE, p.role, dataset, Policy.DEMONSTRATED, arguments))

    def run(
        self, order: PlannedOrder, p: Plan, app: Shelf, *, edit: Edit | None = None
    ) -> PlannedExecution:
        result = self.replay.execute(
            order, p, app, order.request(), read=lambda: records(app),
            edit=edit,
        )  # fmt: skip
        assert isinstance(result, PlannedExecution), result
        return result

    def state(self) -> tuple[object, ...]:
        return (*self.planned.state(), len(self.replay.bindings()))


class GapTests(unittest.TestCase):
    def test_version_2_accepts_a_plan_changed_after_binding(self) -> None:
        """Recorded gap: the version 2 entry point alone dispatches the changed default."""
        planned = Planned()
        p = planned.filing
        order = planned.order(p, "fresh-30")
        changed = _slots(p, "s2.qty", demonstrated="4")
        self.assertEqual(changed.digest, p.digest)
        result = planned.run(order, changed, Shelf())
        attempt = result.executed.attempt
        self.assertIs(attempt.completion, Completion.AUTONOMOUS)
        self.assertEqual(dict(attempt.run.bindings)["s2.qty"], "4")
        self.assertIsNone(result.record.edit)


class SnapshotTests(unittest.TestCase):
    def test_every_mutation_is_refused_before_contact_and_the_order_still_runs_once(self) -> None:
        snap = Snap()
        p = snap.filing
        order = snap.order(p, "fresh-40")
        for name, changed in mutations(p).items():
            with self.subTest(name):
                app, before = Counting(Shelf()), snap.state()
                with self.assertRaisesRegex(ValueError, "plan snapshot|plan differs"):
                    snap.replay.execute(
                        order, changed, app, order.request(), read=lambda: records(Shelf())
                    )
                self.assertEqual((app.calls, snap.state()), (0, before))
        result = snap.run(order, p, Shelf())
        attempt = result.executed.attempt
        self.assertIs(attempt.outcome, Outcome.PASSED)
        self.assertIs(attempt.completion, Completion.AUTONOMOUS)
        self.assertEqual(dict(attempt.run.bindings)["s2.qty"], "2")
        with self.assertRaisesRegex(ValueError, "already executed"):
            snap.run(order, p, Shelf())

    def test_refused_differences_name_fields_not_values(self) -> None:
        snap = Snap()
        order = snap.order(snap.filing, "fresh-41")
        with self.assertRaises(ValueError) as caught:
            snap.replay.check(
                order, _slots(snap.filing, "s2.qty", demonstrated="4"), order.request()
            )
        self.assertEqual(
            str(caught.exception), "plan differs from the bound plan snapshot: ['slots']"
        )

    def test_bind_refuses_lookalike_plans_without_registering(self) -> None:
        snap = Snap()
        for name in ("boolean ordinal", "float constraint value", "kind as plain text"):
            with self.subTest(name):
                before = snap.state()
                with self.assertRaisesRegex(ValueError, "plan snapshot"):
                    snap.order(mutations(snap.filing)[name], "fresh-42")
                self.assertEqual(snap.state(), before)
        snap.order(snap.filing, "fresh-42")  # the dataset is still free

    def test_requests_compare_with_exact_types(self) -> None:
        snap = Snap()
        p = snap.filing
        order = snap.order(p, "fresh-43", (("s2.qty", "3"),))
        baseline = order.request()
        self.assertTrue(same_typed_request(baseline, order.request()))
        lookalikes = {
            "policy as plain text": replace(baseline, policy="demonstrated"),
            "overrides as a list": replace(baseline, overrides=[("s2.qty", "3")]),
            "pair as a list": replace(baseline, overrides=(["s2.qty", "3"],)),
            "role as a subclass": replace(baseline, role=type("Text", (str,), {})(baseline.role)),
        }
        for name, request in lookalikes.items():
            with self.subTest(name):
                app, before = Counting(Shelf()), snap.state()
                with self.assertRaisesRegex(ValueError, "unattributed"):
                    snap.replay.execute(order, p, app, request, read=lambda: records(Shelf()))  # type: ignore[arg-type]
                self.assertEqual((app.calls, snap.state()), (0, before))
        self.assertIs(snap.run(order, p, Shelf()).executed.attempt.outcome, Outcome.PASSED)

    def test_unbound_order_is_refused(self) -> None:
        snap = Snap()
        order = snap.planned.order(snap.filing, "fresh-44")  # bound through version 2 only
        with self.assertRaisesRegex(ValueError, "not bound with a plan snapshot"):
            snap.replay.execute(order, snap.filing, Shelf(), order.request(), read=lambda: {})  # type: ignore[arg-type]

    def test_edit_through_the_snapshot_path_stays_assisted(self) -> None:
        snap = Snap()
        p = snap.filing
        snap.planned.bench.grant(p)
        order = snap.order(p, "fresh-45", (("s2.qty", "4"),))
        result = snap.run(order, p, Shelf(), edit=snap.planned.edit(p, "fresh-45"))
        self.assertIs(result.executed.attempt.completion, Completion.ASSISTED)
        assert result.record.edit is not None
        self.assertIs(result.record.edit.kind, EditKind.REPLACE_INPUT)
        self.assertEqual(dict(result.executed.attempt.run.bindings)["s2.qty"], "1")


class PromotionTests(unittest.TestCase):
    def test_bypass_and_mutated_runs_are_refused_then_snapshot_runs_promote(self) -> None:
        snap = Snap()
        bench = snap.planned.bench
        app = Shelf(release="shelf 2", labels=RELABEL)
        original = snap.run(snap.order(snap.filing, "fresh-10"), snap.filing, app)
        bench.harness.session.explore(app)
        proposal = diagnose(snap.filing, original.executed.attempt.run, bench.harness.session)
        assert isinstance(proposal, Proposal)
        candidate = proposal.candidate
        bench.grants.grant(SCOPE, candidate.procedure.key, REVIEWER)
        one = snap.run(snap.order(candidate, "fresh-11"), candidate, app).executed.attempt.run
        bypass_order = snap.order(candidate, "fresh-12")
        bypass = snap.planned.run(bypass_order, _slots(candidate, "s2.qty", demonstrated="4"), app)
        bypassed = bypass.executed.attempt.run
        self.assertIs(bypass.executed.attempt.completion, Completion.AUTONOMOUS)
        # the version 2 gate alone admits it: it has a planned record and no edit
        snap.planned.gate.approve(
            REVIEWER, proposal, proposal.plan.procedure, (one, bypassed), ledger=bench.ledger,
            grants=bench.grants, clarifications=bench.clarifications,
        )  # fmt: skip
        for message in self._refused(snap, proposal, (one, bypassed)):
            self.assertIn("did not run through a bound plan snapshot", message)
        two = snap.run(snap.order(candidate, "fresh-13"), candidate, app).executed.attempt.run
        runs = (one, two)
        approval = snap.gate.approve(
            REVIEWER, proposal, proposal.plan.procedure, runs, ledger=bench.ledger,
            grants=bench.grants, clarifications=bench.clarifications,
        )  # fmt: skip
        result = snap.gate.promote(
            proposal, current=proposal.plan.procedure, runs=runs, approval=approval
        )
        self.assertEqual(result.promotion.promotion.procedure, proposal.repair.candidate)
        self.assertEqual(bench.frozen.consumed, {one.id, two.id})

    def test_reproduction_with_another_plan_snapshot_is_refused(self) -> None:
        snap = Snap()
        bench = snap.planned.bench
        app = Shelf(release="shelf 2", labels=RELABEL)
        original = snap.run(snap.order(snap.filing, "fresh-10"), snap.filing, app)
        bench.harness.session.explore(app)
        proposal = diagnose(snap.filing, original.executed.attempt.run, bench.harness.session)
        assert isinstance(proposal, Proposal)
        candidate = proposal.candidate
        bench.grants.grant(SCOPE, candidate.procedure.key, REVIEWER)
        variant = _slots(candidate, "s2.qty", demonstrated="3")
        runs = tuple(
            snap.run(snap.order(variant, d), variant, app).executed.attempt.run
            for d in ("fresh-11", "fresh-12")
        )
        for message in self._refused(snap, proposal, runs):
            self.assertIn("ran with another plan snapshot", message)

    def _refused(self, snap: Snap, proposal: Proposal, runs: tuple[Run, ...]) -> list[str]:
        bench = snap.planned.bench
        approval = approve(
            REVIEWER, proposal, proposal.plan.procedure, runs, bench.ledger, bench.grants
        )
        messages = []
        for call in ("approve", "promote"):
            before = snap.state()
            with self.assertRaises(ValueError) as caught:
                if call == "approve":
                    snap.gate.approve(
                        REVIEWER, proposal, proposal.plan.procedure, runs, ledger=bench.ledger,
                        grants=bench.grants, clarifications=bench.clarifications,
                    )  # fmt: skip
                else:
                    snap.gate.promote(
                        proposal, current=proposal.plan.procedure, runs=runs, approval=approval
                    )
            self.assertEqual(snap.state(), before)
            messages.append(str(caught.exception))
        return messages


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

    def test_snapshot_is_canonical_and_stable(self) -> None:
        p = Snap().filing
        self.assertEqual(plan_snapshot(p), plan_snapshot(replace(p)))
        self.assertIsInstance(json.loads(plan_snapshot(p)), dict)

    def test_earlier_versions_and_this_manifest_are_unchanged(self) -> None:
        manifest = json.loads((PACKAGE / "freeze-3.json").read_text())
        for relative, digest in {**manifest["pins"], **manifest["files"]}.items():
            with self.subTest(relative):
                self.assertEqual(_sha(ROOT / relative), digest)
        for name in ("freeze.json", "freeze-2.json"):
            for relative, digest in json.loads((PACKAGE / name).read_text())["files"].items():
                with self.subTest(f"{name}:{relative}"):
                    self.assertEqual(_sha(ROOT / relative), digest)


if __name__ == "__main__":
    unittest.main()
