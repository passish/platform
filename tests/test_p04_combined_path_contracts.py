"""Contract tests for the combined Phase 4 path (#138, stage 1).

Generic doubles only: the #111 ``Shelf`` port double, its evaluator expectations and a
role and rejection seam double. Neither public synthetic target is constructed, and no
protocol is frozen or measured here.
"""

from __future__ import annotations

import ast
import hashlib
import json
import unittest
from dataclasses import replace
from pathlib import Path

from experiments.p04_clarification.gate import Gate
from experiments.p04_clarification.mapping import plan_subjects
from experiments.p04_clarification.model import Requirement, Rule
from experiments.p04_combined_path.mapping import binding_record, refusal_record
from experiments.p04_combined_path.model import CombinedRefusal, Guard, Stage
from experiments.p04_combined_path.path import CombinedPath, Dispatched, Withheld, compose
from experiments.p04_combined_path.seam import (
    Assessment,
    Connection,
    Regression,
    Rejection,
    RoleMatch,
)
from experiments.p04_discovery.knowledge import Bound
from experiments.p04_discovery.learner import Session
from experiments.p04_governed_replay.history import GovernedDecisions
from experiments.p04_governed_replay.interface import Reason
from experiments.p04_governed_replay.mapping import repin
from experiments.p04_integration.attempts import AttemptRecord
from experiments.p04_integration.pipeline import Executed
from experiments.p04_learning.claims import Kind, Scope
from experiments.p04_numeric_discovery.session import NumericSession
from experiments.p04_operator_edit.edit import Edit
from experiments.p04_promotion.evidence import EvidenceRecord
from experiments.p04_refusals.entry import Admitted, Approved, Promoted
from experiments.p04_refusals.mapping import submission_for
from experiments.p04_refusals.model import Reason as RefusalReason
from experiments.p04_replay.evaluation.recorder import records
from experiments.p04_replay.plan import Plan, plan
from experiments.p04_replay.repair import Proposal, diagnose
from experiments.p04_replay.replay import Request, Run
from experiments.p04_resilient_replay.attempt import Completion, Outcome
from tests.test_p04_operator_edit_contracts import Counting
from tests.test_p04_replay_contracts import CHECK, EXPECT, FILE, QTY, SCOPE, Shelf

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "experiments" / "p04_combined_path"
CORE = ("__init__.py", "model.py", "seam.py", "path.py", "mapping.py")
VOCABULARY = ("seed", "harbor", "berth", "vessel", "packet", "variety", "loan", "shelf")
OWNER, PEER, REVIEWER, OPERATOR = "owner-a", "owner-b", "reviewer-a", "operator-a"
MAX4, MAX3 = Rule(Bound.MAX, 4), Rule(Bound.MAX, 3)
RELABEL = {"Save": "Store"}
# the latest manifest of every layer the composition uses; none may change
MANIFESTS = (
    "p04_discovery/freeze.json",
    "p04_numeric_discovery/freeze.json",
    "p04_replay/freeze-1.1.json",
    "p04_clarification/freeze-1.1.json",
    "p04_decision_expiry/freeze-1.1.json",
    "p04_promotion/freeze-1.1.json",
    "p04_resilient_replay/freeze.json",
    "p04_operator_edit/freeze-3.json",
    "p04_refusals/freeze-1.1.json",
    "p04_governed_replay/freeze-1.1.json",
)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _slots(p: Plan, name: str, **changes: object) -> Plan:
    return replace(
        p,
        slots=tuple(replace(s, **changes) if s.name == name else s for s in p.slots),  # type: ignore[arg-type]
    )


class Seam:
    """A role and rejection assessor double that answers what it is told."""

    def __init__(self) -> None:
        self.answer = (RoleMatch.MATCHED, Rejection.NONE, Regression.NONE)
        self.seen: list[str] = []

    def assess(self, record: AttemptRecord, evidence: EvidenceRecord) -> Assessment:
        self.seen.append(record.run.id)
        return Assessment(record.run.id, *self.answer)


class Bench:
    """NumericSession, one governed history and the composed path on the Shelf double."""

    def __init__(self, *, expires: int | None = None, seam: Seam | None = None) -> None:
        self.session = NumericSession(SCOPE)
        # no numeric statement in the demonstration, so the learner opens no question
        self.session.explore(Shelf(), (replace(FILE, statements=()), CHECK))
        self.history = GovernedDecisions(self.session.knowledge)
        for actor in (OWNER, PEER):
            self.history.grant(actor, QTY)
        asked = self.history.submit(
            Requirement(SCOPE, QTY, "notes", Kind.INFERRED, "at most four", MAX4, 0, 0, "qty")
        )
        assert asked.question is not None
        self.history.approve(
            QTY, MAX4, actor=OWNER, read=0, seen=asked.question.revision, expires=expires
        )
        plans = tuple(repin(plan(self.session, d, SCOPE), self.history)
                      for d in self.session.drafts())  # fmt: skip
        self.path: CombinedPath = compose(
            self.session, self.history, plans, expectations=EXPECT, seam=seam
        )
        self.filing = next(p for p in plans if QTY in plan_subjects(p))
        self.datasets = iter(f"fresh-{n}" for n in range(10, 99))

    @property
    def desk(self):
        return self.path.desk

    def dispatch(
        self,
        p: Plan,
        *,
        app: Shelf | None = None,
        edit: Edit | None = None,
        arguments: tuple[tuple[str, str], ...] = (),
        dataset: str | None = None,
    ) -> Dispatched | Withheld | CombinedRefusal:
        target = app or Shelf(release="shelf 2", labels=RELABEL)
        order = self.path.replay.bind(
            p, Request(SCOPE, p.role, dataset or next(self.datasets), overrides=arguments)
        )
        assert not isinstance(order, CombinedRefusal), order
        return self.path.replay.dispatch(
            order, p, target, order.request(), read=lambda: records(target), edit=edit
        )

    def edit(self, p: Plan, dataset: str, replacement: str = "3") -> Edit:
        self.path.operators.grant(SCOPE, p.procedure.key, p.role, OPERATOR)
        return Edit(SCOPE, p.procedure.key, p.digest, p.role, dataset, 2, "s2.qty", "2",
                    replacement, OPERATOR)  # fmt: skip

    def failure(self, *, edit: bool = False) -> Run:
        dataset = next(self.datasets)
        e = self.edit(self.filing, dataset) if edit else None
        result = self.dispatch(self.filing, edit=e, dataset=dataset)
        assert isinstance(result, Dispatched), result
        assert result.execution.executed.attempt.outcome is Outcome.INCONCLUSIVE
        return result.execution.executed.attempt.run

    def admitted(self, run: Run | None = None) -> Admitted:
        run = run or self.failure()
        self.session.explore(Shelf(release="shelf 2", labels=RELABEL))
        proposal = diagnose(self.filing, run, self.session)
        assert isinstance(proposal, Proposal), proposal
        result = self.desk.admit(submission_for(self.filing, proposal.repair.candidate, run.id))
        assert isinstance(result, Admitted), result
        return result

    def reproductions(self, admitted: Admitted, count: int = 2) -> tuple[Run, ...]:
        runs = []
        for _ in range(count):
            result = self.dispatch(admitted.proposal.candidate)
            assert isinstance(result, Dispatched), result
            runs.append(result.execution.executed.attempt.run)
        return tuple(runs)

    def reviewed(self) -> tuple[Admitted, tuple[Run, ...]]:
        admitted = self.admitted()
        runs = self.reproductions(admitted)
        self.path.grants.grant(SCOPE, admitted.proposal.candidate.procedure.key, REVIEWER)
        return admitted, runs


def refused(result: object, stage: Stage) -> CombinedRefusal:
    assert isinstance(result, CombinedRefusal), result
    assert result.stage is stage, result
    return result


class CompositionTests(unittest.TestCase):
    def test_one_history_feeds_replay_review_and_promotion(self) -> None:
        bench = Bench()
        path = bench.path
        self.assertIs(path.view._history, path.history)  # noqa: SLF001
        self.assertIs(path.replayer.knowledge, path.view)
        self.assertIs(path.pipeline.clarifications, path.history)
        self.assertIs(path.gate.clarifications, path.history)
        self.assertIs(path.gate.verified.gate.knowledge, path.view)
        self.assertIs(path.replay.snapshots.planned.pipeline, path.pipeline)
        self.assertIs(path.desk.desk.gate, path.gate)
        self.assertIs(path.desk.desk.catalogue, path.catalogue)

    def test_evaluator_checks_are_injected_only_through_the_pipeline(self) -> None:
        bench = Bench()
        self.assertIs(bench.path.pipeline.expectations, EXPECT)
        learner = vars(bench.session) if hasattr(bench.session, "__dict__") else {}
        self.assertNotIn(id(EXPECT), {id(v) for v in learner.values()})
        self.assertFalse(hasattr(bench.path.replayer, "expectations"))

    def test_compose_refuses_other_learners_histories_and_stale_pins(self) -> None:
        bench = Bench()
        plans = (bench.filing,)
        plain = Session(SCOPE)
        with self.assertRaisesRegex(ValueError, "numeric learner"):
            compose(plain, bench.history, plans, expectations=EXPECT)  # ty: ignore[invalid-argument-type]
        other = GovernedDecisions(NumericSession(Scope("t-other", "p-other")).knowledge)
        with self.assertRaisesRegex(ValueError, "one governed history"):
            compose(bench.session, other, plans, expectations=EXPECT)
        unpinned = tuple(
            replace(c, revision=0, bound=None, value=None) for c in bench.filing.constraints
        )
        stale = replace(bench.filing, constraints=unpinned)
        with self.assertRaisesRegex(ValueError, "current pins"):
            compose(bench.session, bench.history, (stale,), expectations=EXPECT)


class HappyPathTests(unittest.TestCase):
    def test_clearance_is_bound_at_every_stage_and_the_candidate_promotes_once(self) -> None:
        bench = Bench()
        admitted, runs = bench.reviewed()
        approved = bench.desk.approve(admitted.id, REVIEWER, runs)
        self.assertIsInstance(approved, Approved)
        assert isinstance(approved, Approved)
        promoted = bench.desk.promote(approved.id, runs)
        self.assertIsInstance(promoted, Promoted)
        stages = [b.stage for b in bench.desk.bindings()]
        self.assertEqual(stages, [Stage.DISPATCH, Stage.ADMISSION, Stage.DISPATCH,
                                  Stage.DISPATCH, Stage.APPROVAL, Stage.PROMOTION])  # fmt: skip
        candidate = admitted.proposal.candidate
        for binding in bench.desk.bindings():
            self.assertIs(binding.clearance.gate, Gate.PROCEED)
            self.assertEqual(binding.tick, bench.history.now)
            self.assertTrue(binding.consistent)
            self.assertEqual(binding.clearance.tick, binding.tick)
        approval = bench.desk.bindings(Stage.APPROVAL)[0]
        seals = bench.path.ledger.seals()
        self.assertEqual(approval.attempts, tuple((r.id, seals[r.id]) for r in runs))
        self.assertEqual((approval.revision, approval.digest),
                         (candidate.procedure.revision, candidate.digest))  # fmt: skip
        self.assertEqual(approval.catalogue, (bench.filing.procedure.revision,
                                              bench.filing.digest))  # fmt: skip
        promotion = bench.desk.bindings(Stage.PROMOTION)[0]
        self.assertEqual(promotion.catalogue, (candidate.procedure.revision, candidate.digest))
        self.assertEqual(bench.desk.records.refusals, [])
        json.dumps([binding_record(b) for b in bench.desk.bindings()])
        again = bench.desk.promote(approved.id, runs)
        self.assertIsInstance(again, CombinedRefusal)


class DispatchTests(unittest.TestCase):
    def _withheld(self, bench: Bench, reason: Reason) -> None:
        app = Shelf(release="shelf 2", labels=RELABEL)
        counting = Counting(app)
        before = bench.desk.state()[:-1]
        result = bench.dispatch(bench.filing, app=counting)  # ty: ignore[invalid-argument-type]
        self.assertIsInstance(result, Withheld)
        assert isinstance(result, Withheld)
        self.assertIn(reason, {h.reason for h in result.binding.clearance.holds})
        self.assertEqual(result.binding.attempts, ())
        self.assertEqual(counting.calls, 0)
        self.assertEqual(bench.desk.state()[:-1], before)

    def test_dispute_and_expiry_withhold_dispatch_with_their_own_reasons(self) -> None:
        bench = Bench()
        bench.history.dispute(QTY, MAX3, actor=PEER, read=1)
        self._withheld(bench, Reason.DISPUTE)
        lapsing = Bench(expires=8)
        lapsing.history.advance(8 - lapsing.history.now)
        self._withheld(lapsing, Reason.EXPIRED)

    def test_unbound_mutated_and_other_requests_are_refused_before_contact(self) -> None:
        bench = Bench()
        replay = bench.path.replay
        p = bench.filing
        legacy = replay.snapshots.planned.bind(p, Request(SCOPE, p.role, "fresh-90"))
        order = replay.bind(p, Request(SCOPE, p.role, "fresh-91"))
        assert not isinstance(order, CombinedRefusal)
        cases = {
            Guard.UNBOUND: (legacy, p, legacy.request()),
            Guard.SNAPSHOT: (order, _slots(p, "s2.qty", demonstrated="3"), order.request()),
            Guard.REQUEST: (order, p, replace(order.request(), dataset="fresh-92")),
        }
        for guard, (o, plan_, request) in cases.items():
            with self.subTest(guard):
                counting = Counting(Shelf())
                before = bench.desk.state()
                result = replay.dispatch(o, plan_, counting, request, read=lambda: {})  # type: ignore[arg-type]
                self.assertEqual(refused(result, Stage.DISPATCH).guards, {guard})
                self.assertEqual((counting.calls, bench.desk.state()), (0, before))
        self.assertIsInstance(
            replay.dispatch(order, p, Shelf(), order.request(), read=lambda: records(Shelf())),
            Dispatched,
        )

    def test_an_edited_value_is_not_accepted_back_as_a_planned_input(self) -> None:
        bench = Bench()
        dataset = next(bench.datasets)
        edited = bench.dispatch(bench.filing, app=Shelf(), dataset=dataset,
                                edit=bench.edit(bench.filing, dataset))  # fmt: skip
        assert isinstance(edited, Dispatched)
        self.assertIs(edited.execution.executed.attempt.completion, Completion.ASSISTED)
        p = bench.filing
        before = bench.desk.state()
        again = bench.path.replay.bind(
            p, Request(SCOPE, p.role, "fresh-95", overrides=(("s2.qty", "3"),))
        )
        refusal = refused(again, Stage.DISPATCH)
        self.assertEqual(refusal.guards, {Guard.RESUBMITTED_EDIT})
        self.assertNotIn('"3"', json.dumps(refusal_record(refusal)))
        self.assertEqual(bench.desk.state(), before)
        other = bench.path.replay.bind(
            p, Request(SCOPE, p.role, "fresh-96", overrides=(("s2.qty", "4"),))
        )
        self.assertNotIsInstance(other, CombinedRefusal)


class AdmissionTests(unittest.TestCase):
    def test_assisted_and_legacy_original_failures_are_refused(self) -> None:
        bench = Bench()
        run = bench.failure(edit=True)
        bench.session.explore(Shelf(release="shelf 2", labels=RELABEL))
        proposal = diagnose(bench.filing, run, bench.session)
        assert isinstance(proposal, Proposal)
        before = bench.desk.state()
        result = bench.desk.admit(submission_for(bench.filing, proposal.repair.candidate, run.id))
        self.assertIn(Guard.ASSISTED, refused(result, Stage.ADMISSION).guards)
        self.assertEqual(bench.desk.state(), before)
        app = Shelf(release="shelf 2", labels=RELABEL)
        raw = bench.path.pipeline.execute(
            bench.filing, app, Request(SCOPE, bench.filing.role, "fresh-80"),
            read=lambda: records(app),
        )  # fmt: skip
        assert isinstance(raw, Executed)
        before = bench.desk.state()
        legacy = bench.desk.admit(
            submission_for(bench.filing, proposal.repair.candidate, raw.attempt.run.id)
        )
        self.assertEqual(refused(legacy, Stage.ADMISSION).guards, {Guard.UNBOUND})
        self.assertEqual(bench.desk.state(), before)

    def test_a_dispute_at_admission_keeps_its_reason(self) -> None:
        bench = Bench()
        run = bench.failure()
        bench.history.dispute(QTY, MAX3, actor=PEER, read=1)
        bench.session.explore(Shelf(release="shelf 2", labels=RELABEL))
        proposal = diagnose(bench.filing, run, bench.session)
        assert isinstance(proposal, Proposal)
        result = refused(
            bench.desk.admit(submission_for(bench.filing, proposal.repair.candidate, run.id)),
            Stage.ADMISSION,
        )
        holds = {h.reason for f in result.findings for h in f.holds}
        self.assertEqual(result.guards, {Guard.CLEARANCE})
        self.assertIn(Reason.DISPUTE, holds)

    def test_a_typed_refusal_is_carried_unchanged(self) -> None:
        bench = Bench()
        run = bench.failure()
        bench.session.explore(Shelf(release="shelf 2", labels=RELABEL))
        proposal = diagnose(bench.filing, run, bench.session)
        assert isinstance(proposal, Proposal)
        submission = submission_for(bench.filing, proposal.repair.candidate, run.id)
        steps = list(submission.steps)
        steps[0] = replace(steps[0], assertion=steps[0].assertion + "x")
        result = refused(bench.desk.admit(replace(submission, steps=tuple(steps))),
                         Stage.ADMISSION)  # fmt: skip
        self.assertEqual(result.guards, {Guard.TYPED})
        assert result.typed is not None
        self.assertIs(result.typed.reason, RefusalReason.ASSERTION_CHANGED)
        self.assertIs(bench.desk.desk.refusals[-1], result.typed)


class ReviewTests(unittest.TestCase):
    def test_dispute_holds_approval_until_confirmed(self) -> None:
        bench = Bench()
        admitted, runs = bench.reviewed()
        disputed = bench.history.dispute(QTY, MAX3, actor=PEER, read=1)
        before = bench.desk.state()
        result = refused(bench.desk.approve(admitted.id, REVIEWER, runs), Stage.APPROVAL)
        self.assertEqual(result.guards, {Guard.CLEARANCE})
        self.assertIn(Reason.DISPUTE, {h.reason for f in result.findings for h in f.holds})
        self.assertEqual(result.tick, bench.history.now)
        self.assertEqual(bench.desk.state(), before)
        assert disputed.question is not None
        bench.history.approve(QTY, MAX4, actor=OWNER, read=1, seen=disputed.question.revision)
        self.assertIsInstance(bench.desk.approve(admitted.id, REVIEWER, runs), Approved)

    def test_expiry_between_approval_and_promotion_refuses_promotion(self) -> None:
        bench = Bench(expires=30)
        admitted, runs = bench.reviewed()
        approved = bench.desk.approve(admitted.id, REVIEWER, runs)
        assert isinstance(approved, Approved)
        bench.history.advance(30 - bench.history.now)
        before = bench.desk.state()
        result = refused(bench.desk.promote(approved.id, runs), Stage.PROMOTION)
        self.assertEqual(result.guards, {Guard.CLEARANCE})
        self.assertIn(Reason.EXPIRED, {h.reason for f in result.findings for h in f.holds})
        self.assertEqual(bench.desk.state(), before)
        self.assertEqual(bench.path.catalogue.current(SCOPE, bench.filing.procedure.key),
                         bench.filing)  # fmt: skip

    def test_assisted_legacy_and_other_snapshot_reproductions_are_refused(self) -> None:
        bench = Bench()
        admitted, runs = bench.reviewed()
        candidate = admitted.proposal.candidate
        dataset = next(bench.datasets)
        edited = bench.dispatch(candidate, dataset=dataset, edit=bench.edit(candidate, dataset))
        assert isinstance(edited, Dispatched)
        app = Shelf(release="shelf 2", labels=RELABEL)
        raw = bench.path.pipeline.execute(
            candidate, app, Request(SCOPE, candidate.role, "fresh-81"), read=lambda: records(app)
        )
        assert isinstance(raw, Executed)
        variant = bench.dispatch(_slots(candidate, "s2.qty", demonstrated="3"))
        assert isinstance(variant, Dispatched)
        cases = {
            Guard.ASSISTED: edited.execution.executed.attempt.run,
            Guard.UNBOUND: raw.attempt.run,
            Guard.SNAPSHOT: variant.execution.executed.attempt.run,
        }
        for guard, run in cases.items():
            with self.subTest(guard):
                before = bench.desk.state()
                result = bench.desk.approve(admitted.id, REVIEWER, (runs[0], run))
                self.assertEqual(refused(result, Stage.APPROVAL).guards, {guard})
                self.assertEqual(bench.desk.state(), before)
        self.assertIsInstance(bench.desk.approve(admitted.id, REVIEWER, runs), Approved)

    def test_typed_refusals_and_stage_order(self) -> None:
        bench = Bench()
        admitted, runs = bench.reviewed()
        before = bench.desk.state()
        ungranted = refused(bench.desk.approve(admitted.id, "reviewer-z", runs), Stage.APPROVAL)
        assert ungranted.typed is not None
        self.assertIs(ungranted.typed.reason, RefusalReason.GRANT_MISSING_OR_OUT_OF_SCOPE)
        malformed = refused(bench.desk.approve(admitted.id, REVIEWER, list(runs)),  # type: ignore[arg-type]
                            Stage.APPROVAL)  # fmt: skip
        self.assertEqual(malformed.guards, {Guard.TYPED})
        self.assertEqual(bench.desk.state(), before)
        direct = bench.desk.desk.admit(
            submission_for(bench.filing, admitted.proposal.repair.candidate,
                           admitted.proposal.run.id)
        )  # fmt: skip
        assert isinstance(direct, Admitted)
        skipped = refused(bench.desk.approve(direct.id, REVIEWER, runs), Stage.APPROVAL)
        self.assertEqual(skipped.guards, {Guard.STAGE_ORDER})


class SeamTests(unittest.TestCase):
    def test_unconnected_seam_is_recorded_and_does_not_block(self) -> None:
        bench = Bench()
        self.assertIs(bench.desk.connection, Connection.UNCONNECTED)
        admitted, runs = bench.reviewed()
        self.assertIsInstance(bench.desk.approve(admitted.id, REVIEWER, runs), Approved)

    def test_role_rejection_regression_and_unknown_fail_closed(self) -> None:
        seam = Seam()
        bench = Bench(seam=seam)
        self.assertIs(bench.desk.connection, Connection.CONNECTED)
        admitted, runs = bench.reviewed()
        answers = {
            "role": (RoleMatch.OTHER_ROLE, Rejection.NONE, Regression.NONE),
            "rejection": (RoleMatch.MATCHED, Rejection.VISIBLE, Regression.NONE),
            "silent": (RoleMatch.MATCHED, Rejection.SILENT, Regression.NONE),
            "regression": (RoleMatch.MATCHED, Rejection.NONE, Regression.OBSERVED),
            "unknown": (RoleMatch.UNKNOWN, Rejection.UNKNOWN, Regression.UNKNOWN),
        }
        for name, answer in answers.items():
            with self.subTest(name):
                seam.answer = answer
                before = bench.desk.state()
                result = refused(bench.desk.approve(admitted.id, REVIEWER, runs), Stage.APPROVAL)
                self.assertEqual(result.guards, {Guard.EVIDENCE})
                self.assertEqual(bench.desk.state(), before)
        seam.answer = (RoleMatch.MATCHED, Rejection.NONE, Regression.NONE)
        self.assertIsInstance(bench.desk.approve(admitted.id, REVIEWER, runs), Approved)
        self.assertEqual(set(seam.seen), {r.id for r in runs})


class BoundaryTests(unittest.TestCase):
    def test_core_has_no_target_vocabulary_and_imports_no_harness(self) -> None:
        for name in CORE:
            source = (PACKAGE / name).read_text()
            for word in VOCABULARY:
                self.assertNotIn(word, source.lower(), f"{name}: {word}")
            for node in ast.walk(ast.parse(source)):
                if isinstance(node, ast.ImportFrom) and node.module is not None:
                    module = node.module
                    self.assertFalse(module.endswith((".run", ".scenario", "planned_run",
                                                      "snapshot_run")), module)  # fmt: skip
                    self.assertNotIn("p04_effect_coverage", module)
                    self.assertNotIn("datasets", module)

    def test_latest_manifests_of_every_used_layer_still_match(self) -> None:
        experiments = ROOT / "experiments"
        for manifest in MANIFESTS:
            path = experiments / manifest
            data = json.loads(path.read_text())
            pinned = {**data.get("pins", {}), **data.get("files", {})}
            self.assertTrue(pinned, manifest)
            for name, digest in pinned.items():
                with self.subTest(manifest=manifest, file=name):
                    target = ROOT / name if (ROOT / name).is_file() else path.parent / name
                    self.assertEqual(_sha(target), digest)


if __name__ == "__main__":
    unittest.main()
