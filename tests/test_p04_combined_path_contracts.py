"""Contract tests for the combined Phase 4 path (#138, stage 1 and contract 1.1).

Generic doubles only: the #111 ``Shelf`` port double, its evaluator expectations, the
evaluator-side adapter over the #136 contract 2 witness and a tampering wrapper around
it. Neither public synthetic target is constructed, and no protocol is frozen or
measured here.
"""

from __future__ import annotations

import ast
import hashlib
import json
import unittest
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import override

from evaluation.p04_combined_path.adapter import OUTCOMES, EffectAdapter
from evaluation.p04_effect_integration.classify import RULES, Template
from evaluation.p04_effect_integration.classify import Outcome as EffectOutcome
from experiments.p04_clarification.gate import Gate
from experiments.p04_clarification.mapping import plan_subjects
from experiments.p04_clarification.model import Requirement, Rule
from experiments.p04_combined_path.mapping import binding_record, refusal_record
from experiments.p04_combined_path.model import (
    CombinedRefusal,
    Finding,
    Guard,
    Stage,
    combined_reason,
)
from experiments.p04_combined_path.path import CombinedPath, Dispatched, Withheld, compose
from experiments.p04_combined_path.seam import (
    EVALUATOR_ERROR,
    Assessment,
    Basis,
    Confirmation,
    Connection,
    ObservationCommitment,
    Regression,
    Rejection,
    RoleMatch,
)
from experiments.p04_discovery.knowledge import Bound
from experiments.p04_discovery.learner import Session
from experiments.p04_discovery.port import Application
from experiments.p04_governed_replay.history import GovernedDecisions
from experiments.p04_governed_replay.interface import Reason
from experiments.p04_governed_replay.mapping import repin
from experiments.p04_integration.attempts import AttemptRecord
from experiments.p04_integration.pipeline import Executed
from experiments.p04_learning.claims import Kind, Scope
from experiments.p04_numeric_discovery.session import NumericSession
from experiments.p04_operator_edit.edit import Edit
from experiments.p04_promotion.evidence import EvidenceRecord, Verdict
from experiments.p04_refusals.entry import Admitted, Approved, Promoted
from experiments.p04_refusals.mapping import submission_for
from experiments.p04_refusals.model import PREREG3
from experiments.p04_refusals.model import Reason as RefusalReason
from experiments.p04_replay.evaluation.recorder import Snapshot, records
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


class Tampering:
    """The real evaluator adapter, with its assessment replaced or withheld on request."""

    def __init__(self) -> None:
        self.adapter = EffectAdapter(EXPECT)
        self.changes: dict[str, object] = {}
        self.missing = False
        self.uncommitted = False
        self.per_run: dict[str, dict[str, object]] = {}
        self.commit_changes: dict[str, object] = {}
        self.seen: list[str] = []

    def instrument(
        self, plan: Plan, request: Request, app: Application, read: Callable[[], Snapshot]
    ) -> Application:
        return self.adapter.instrument(plan, request, app, read)

    def commit(
        self, record: AttemptRecord, evidence: EvidenceRecord
    ) -> ObservationCommitment | None:
        commitment = None if self.uncommitted else self.adapter.commit(record, evidence)
        if commitment is None:
            return None
        return replace(commitment, **self.commit_changes)

    def assess(self, record: AttemptRecord, evidence: EvidenceRecord) -> Assessment | None:
        self.seen.append(record.run.id)
        assessment = self.adapter.assess(record, evidence)
        if self.missing or assessment is None:
            return None
        return replace(assessment, **{**self.changes, **self.per_run.get(record.run.id, {})})


class Bench:
    """NumericSession, one governed history and the composed path on the Shelf double."""

    def __init__(
        self,
        *,
        expires: int | None = None,
        seam: Tampering | None = None,
        connected: bool = True,
        learner: bool = False,
    ) -> None:
        self.session = NumericSession(SCOPE)
        # without a numeric statement in the demonstration the learner opens no question
        demonstration = FILE if learner else replace(FILE, statements=())
        self.session.explore(Shelf(), (demonstration, CHECK))
        self.history = GovernedDecisions(self.session.knowledge)
        for actor in (OWNER, PEER):
            self.history.grant(actor, QTY)
        asked = self.history.submit(
            Requirement(SCOPE, QTY, "notes", Kind.INFERRED, "at most four", MAX4, 0, 0, "qty")
        )
        if asked.question is not None:
            self.history.approve(
                QTY, MAX4, actor=OWNER, read=0, seen=asked.question.revision, expires=expires
            )
        plans = tuple(repin(plan(self.session, d, SCOPE), self.history)
                      for d in self.session.drafts())  # fmt: skip
        adapter = seam or (EffectAdapter(EXPECT) if connected else None)
        self.path: CombinedPath = compose(
            self.session, self.history, plans, expectations=EXPECT, seam=adapter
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
        with self.assertRaisesRegex(ValueError, "own knowledge"):
            compose(bench.session, other, plans, expectations=EXPECT)
        twin = Bench()  # same scope, another learner and history
        with self.assertRaisesRegex(ValueError, "own knowledge"):
            compose(bench.session, twin.history, plans, expectations=EXPECT)
        with self.assertRaisesRegex(ValueError, "own knowledge"):
            compose(twin.session, bench.history, plans, expectations=EXPECT)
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
    def test_disconnected_seam_refuses_approval_and_promotion(self) -> None:
        bench = Bench(connected=False)
        self.assertIs(bench.desk.connection, Connection.UNCONNECTED)
        admitted, runs = bench.reviewed()
        before = bench.desk.state()
        result = refused(bench.desk.approve(admitted.id, REVIEWER, runs), Stage.APPROVAL)
        self.assertEqual(result.guards, {Guard.EVIDENCE})
        self.assertIs(result.reason, RefusalReason.UNCLASSIFIED)
        self.assertEqual(bench.desk.state(), before)

    def test_the_adapter_confirms_a_recorded_verification_bound_to_the_run(self) -> None:
        bench = Bench()
        admitted, runs = bench.reviewed()
        adapter = bench.path.replay.seam
        assert isinstance(adapter, EffectAdapter)
        for run in runs:
            record = bench.path.book.get(run.id)
            evidence, seal = bench.path.ledger.get(run.id)
            assessment = adapter.assess(record, evidence)
            assert assessment is not None
            dispatched = bench.path.replay.dispatched(run.id)
            assert dispatched is not None
            self.assertEqual(
                (assessment.run, assessment.seal, assessment.plan, assessment.initial),
                (run.id, seal, dispatched.plan, evidence.initial),
            )
            self.assertIs(assessment.basis, Basis.RECORDED)
            self.assertIs(assessment.effect, Confirmation.CONFIRMED)
            self.assertIs(assessment.verdict, Verdict.VERIFIED)
            self.assertRegex(assessment.observations, "^[0-9a-f]{64}$")

    def test_missing_stale_mismatched_or_unconfirmed_assessments_fail_closed(self) -> None:
        seam = Tampering()
        bench = Bench(seam=seam)
        admitted, runs = bench.reviewed()
        cases: dict[str, dict[str, object]] = {
            "stale seal": {"seal": "0" * 64},
            "other run": {"run": "run-9999"},
            "other plan": {"plan": "1" * 64},
            "other observations": {"initial": "2" * 16},
            "no observation digest": {"observations": ""},
            "verdict not verified": {"verdict": Verdict.DISPUTED},
            "no basis": {"basis": Basis.NONE},
            "other role": {"role": RoleMatch.OTHER_ROLE},
            "visible rejection": {"rejection": Rejection.VISIBLE},
            "silent rejection": {"rejection": Rejection.SILENT},
            "regression": {"regression": Regression.OBSERVED},
            "effect not confirmed": {"effect": Confirmation.NOT_CONFIRMED},
            "unknown effect": {"effect": Confirmation.UNKNOWN},
            "effect as plain text": {"effect": "confirmed"},
        }
        for name, changes in [("missing", {}), *cases.items()]:
            with self.subTest(name):
                seam.missing, seam.changes = name == "missing", changes
                before = bench.desk.state()
                result = refused(bench.desk.approve(admitted.id, REVIEWER, runs), Stage.APPROVAL)
                self.assertEqual(result.guards, {Guard.EVIDENCE})
                self.assertIs(result.reason, RefusalReason.UNCLASSIFIED)
                self.assertEqual(bench.desk.state(), before)
        seam.missing, seam.changes = False, {}
        approved = bench.desk.approve(admitted.id, REVIEWER, runs)
        assert isinstance(approved, Approved)
        self.assertEqual(set(seam.seen), {r.id for r in runs})
        seam.changes = {"effect": Confirmation.NOT_CONFIRMED}
        promotion = refused(bench.desk.promote(approved.id, runs), Stage.PROMOTION)
        self.assertEqual(promotion.guards, {Guard.EVIDENCE})
        seam.changes = {}
        self.assertIsInstance(bench.desk.promote(approved.id, runs), Promoted)

    def test_only_a_confirmed_template_classification_confirms(self) -> None:
        self.assertEqual(set(OUTCOMES), set(EffectOutcome))
        for outcome, (role, rejection, regression, effect) in OUTCOMES.items():
            with self.subTest(outcome):
                confirmed = outcome is EffectOutcome.EFFECT_CONFIRMED
                self.assertEqual(effect is Confirmation.CONFIRMED, confirmed)
                if confirmed:
                    affirmative = (RoleMatch.MATCHED, Rejection.NONE, Regression.NONE)
                    self.assertEqual((role, rejection, regression), affirmative)
        self.assertEqual(OUTCOMES[EffectOutcome.ROLE_UNAUTHORIZED][0], RoleMatch.OTHER_ROLE)
        self.assertEqual(OUTCOMES[EffectOutcome.INPUT_REJECTED][1], Rejection.VISIBLE)
        self.assertEqual(OUTCOMES[EffectOutcome.EFFECT_MISSING][1], Rejection.SILENT)
        self.assertEqual(OUTCOMES[EffectOutcome.UNEXPECTED_WRITE][2], Regression.OBSERVED)
        self.assertEqual(len({rule.action for rule in RULES.values()}), len(RULES))


class ObservationBindingTests(unittest.TestCase):
    def _refused(self, bench: Bench, result: object, stage: Stage) -> CombinedRefusal:
        refusal = refused(result, stage)
        self.assertEqual(refusal.guards, {Guard.EVIDENCE})
        self.assertIn("observations", {f.where.rsplit(".", 1)[-1] for f in refusal.findings})
        self.assertIs(refusal.reason, RefusalReason.UNCLASSIFIED)
        return refusal

    def test_the_dispatch_binding_holds_the_evaluator_digest(self) -> None:
        bench = Bench()
        admitted, runs = bench.reviewed()
        adapter = bench.path.replay.seam
        assert isinstance(adapter, EffectAdapter)
        for run in runs:
            binding = bench.path.replay.dispatched(run.id)
            assert binding is not None
            record, (evidence, _) = bench.path.book.get(run.id), bench.path.ledger.get(run.id)
            assessment = adapter.assess(record, evidence)
            assert assessment is not None
            self.assertRegex(binding.observations, "^[0-9a-f]{64}$")
            self.assertEqual(assessment.observations, binding.observations)
            self.assertEqual(binding_record(binding)["observations_sha256"], binding.observations)
        first = bench.path.replay.dispatched(runs[0].id)
        second = bench.path.replay.dispatched(runs[1].id)
        assert first is not None and second is not None
        self.assertNotEqual(first.observations, second.observations)

    def test_a_well_formed_substitution_is_refused_at_approval(self) -> None:
        seam = Tampering()
        bench = Bench(seam=seam)
        admitted, runs = bench.reviewed()
        seam.changes = {"observations": "f" * 64}
        before = bench.desk.state()
        self._refused(bench, bench.desk.approve(admitted.id, REVIEWER, runs), Stage.APPROVAL)
        self.assertEqual(bench.desk.state(), before)
        seam.changes = {}
        approved = bench.desk.approve(admitted.id, REVIEWER, runs)
        assert isinstance(approved, Approved)
        self.assertIsInstance(bench.desk.promote(approved.id, runs), Promoted)

    def test_a_well_formed_substitution_is_refused_at_promotion(self) -> None:
        seam = Tampering()
        bench = Bench(seam=seam)
        admitted, runs = bench.reviewed()
        approved = bench.desk.approve(admitted.id, REVIEWER, runs)
        assert isinstance(approved, Approved)
        seam.changes = {"observations": "e" * 64}
        before = bench.desk.state()
        self._refused(bench, bench.desk.promote(approved.id, runs), Stage.PROMOTION)
        self.assertEqual(bench.desk.state(), before)
        seam.changes = {}
        self.assertIsInstance(bench.desk.promote(approved.id, runs), Promoted)

    def test_cross_run_swaps_are_refused_at_both_stages(self) -> None:
        seam = Tampering()
        bench = Bench(seam=seam)
        admitted, runs = bench.reviewed()
        digests = {}
        for run in runs:
            binding = bench.path.replay.dispatched(run.id)
            assert binding is not None
            digests[run.id] = binding.observations
        a, b = (run.id for run in runs)
        swaps: dict[str, dict[str, dict[str, object]]] = {
            "one borrowed": {b: {"observations": digests[a]}},
            "both swapped": {a: {"observations": digests[b]}, b: {"observations": digests[a]}},
            "whole assessment of the other run": {b: {"run": a, "observations": digests[a]}},
        }
        for name, per_run in swaps.items():
            with self.subTest(stage="approval", swap=name):
                seam.per_run = per_run
                before = bench.desk.state()
                result = refused(bench.desk.approve(admitted.id, REVIEWER, runs), Stage.APPROVAL)
                self.assertEqual(result.guards, {Guard.EVIDENCE})
                self.assertEqual(bench.desk.state(), before)
        seam.per_run = {}
        approved = bench.desk.approve(admitted.id, REVIEWER, runs)
        assert isinstance(approved, Approved)
        for name, per_run in swaps.items():
            with self.subTest(stage="promotion", swap=name):
                seam.per_run = per_run
                before = bench.desk.state()
                result = refused(bench.desk.promote(approved.id, runs), Stage.PROMOTION)
                self.assertEqual(result.guards, {Guard.EVIDENCE})
                self.assertEqual(bench.desk.state(), before)
        seam.per_run = {}
        self.assertIsInstance(bench.desk.promote(approved.id, runs), Promoted)

    def test_a_missing_or_unbinding_commitment_leaves_no_binding_and_refuses(self) -> None:
        cases: dict[str, tuple[bool, dict[str, object]]] = {
            "no commitment": (True, {}),
            "other run": (False, {"run": "run-9999"}),
            "other seal": (False, {"seal": "0" * 64}),
            "other plan": (False, {"plan": "1" * 64}),
            "other initial": (False, {"initial": "2" * 16}),
            "malformed digest": (False, {"observations": "F" * 64}),
            "digest as bytes": (False, {"observations": b"f" * 64}),
        }
        for name, (uncommitted, changes) in cases.items():
            with self.subTest(name):
                seam = Tampering()
                bench = Bench(seam=seam)
                admitted = bench.admitted()
                seam.uncommitted, seam.commit_changes = uncommitted, changes
                runs = bench.reproductions(admitted)
                for run in runs:
                    binding = bench.path.replay.dispatched(run.id)
                    assert binding is not None
                    self.assertEqual(binding.observations, "")
                seam.uncommitted, seam.commit_changes = False, {}
                bench.path.grants.grant(SCOPE, admitted.proposal.candidate.procedure.key,
                                        REVIEWER)  # fmt: skip
                before = bench.desk.state()
                self._refused(
                    bench, bench.desk.approve(admitted.id, REVIEWER, runs), Stage.APPROVAL
                )
                self.assertEqual(bench.desk.state(), before)
                # untouched twin reproductions, committed at dispatch, then succeed
                twins = bench.reproductions(admitted)
                approved = bench.desk.approve(admitted.id, REVIEWER, twins)
                assert isinstance(approved, Approved)
                self.assertIsInstance(bench.desk.promote(approved.id, twins), Promoted)


class ReasonTests(unittest.TestCase):
    def test_combined_guards_are_unclassified_and_mixed_classes_ambiguous(self) -> None:
        guard = Finding(Guard.DELEGATED, "approval", "#127 audits pass", "refused")
        self.assertIs(combined_reason((guard,), None), RefusalReason.UNCLASSIFIED)
        self.assertIs(
            combined_reason((guard,), RefusalReason.ROLE_CHANGED), RefusalReason.AMBIGUOUS
        )
        typed = Finding(Guard.TYPED, "approval", "accepted", "role_changed")
        self.assertIs(
            combined_reason((typed,), RefusalReason.ROLE_CHANGED), RefusalReason.ROLE_CHANGED
        )

    def test_single_prereg3_defects_keep_their_reason_through_the_combined_desk(self) -> None:
        bench = Bench()
        admitted, runs = bench.reviewed()
        other = replace(runs[1], request=replace(runs[1].request, role="checker"))
        cases = {
            RefusalReason.GRANT_MISSING_OR_OUT_OF_SCOPE: ("reviewer-z", runs),
            RefusalReason.EVIDENCE_NOT_DISTINCT: (REVIEWER, (runs[0], runs[0])),
            RefusalReason.ROLE_CHANGED: (REVIEWER, (runs[0], other)),
        }
        for reason, (reviewer, submitted) in cases.items():
            with self.subTest(reason):
                before = bench.desk.state()
                result = refused(bench.desk.approve(admitted.id, reviewer, submitted),
                                 Stage.APPROVAL)  # fmt: skip
                self.assertIs(result.reason, reason)
                self.assertEqual(result.guards, {Guard.TYPED})
                self.assertEqual(bench.desk.state(), before)

    def test_a_combined_guard_with_a_prereg3_defect_is_ambiguous_and_previewed(self) -> None:
        bench = Bench()
        admitted, runs = bench.reviewed()
        candidate = admitted.proposal.candidate
        dataset = next(bench.datasets)
        edited = bench.dispatch(candidate, dataset=dataset, edit=bench.edit(candidate, dataset))
        assert isinstance(edited, Dispatched)
        before = bench.desk.state()
        submitted = (runs[0], edited.execution.executed.attempt.run)
        result = refused(bench.desk.approve(admitted.id, "reviewer-z", submitted), Stage.APPROVAL)
        self.assertEqual(result.guards, {Guard.ASSISTED})
        self.assertIs(result.reason, RefusalReason.AMBIGUOUS)
        self.assertIn("grant", {str(d.dimension) for d in result.preview})
        self.assertEqual(bench.desk.desk.refusals, [])  # the preview recorded nothing
        self.assertEqual(bench.desk.state(), before)

    def test_a_superseded_original_keeps_original_not_current(self) -> None:
        bench = Bench()
        admitted, runs = bench.reviewed()
        approved = bench.desk.approve(admitted.id, REVIEWER, runs)
        assert isinstance(approved, Approved)
        self.assertIsInstance(bench.desk.promote(approved.id, runs), Promoted)
        before = bench.desk.state()
        again = refused(bench.desk.admit(admitted.submission), Stage.ADMISSION)
        self.assertIs(again.reason, RefusalReason.ORIGINAL_NOT_CURRENT)
        self.assertNotIn(Guard.CATALOGUE, again.guards)
        self.assertEqual(bench.desk.state(), before)


class InstrumentTests(unittest.TestCase):
    def test_redispatching_an_executed_order_keeps_the_evaluator_observations(self) -> None:
        bench = Bench()
        admitted = bench.admitted()
        candidate = admitted.proposal.candidate
        runs, orders = [], []
        for _ in range(2):
            order = bench.path.replay.bind(candidate, Request(SCOPE, candidate.role,
                                                              next(bench.datasets)))  # fmt: skip
            assert not isinstance(order, CombinedRefusal)
            app = Shelf(release="shelf 2", labels=RELABEL)
            result = bench.path.replay.dispatch(order, candidate, app, order.request(),
                                                read=lambda app=app: records(app))  # fmt: skip
            assert isinstance(result, Dispatched)
            runs.append(result.execution.executed.attempt.run)
            orders.append(order)
        counting = Counting(Shelf(release="shelf 2", labels=RELABEL))
        again = bench.path.replay.dispatch(orders[0], candidate, counting, orders[0].request(),
                                           read=lambda: records(Shelf()))  # fmt: skip
        self.assertEqual(refused(again, Stage.DISPATCH).guards, {Guard.DELEGATED})
        self.assertEqual(counting.calls, 0)
        # a direct second instrumentation never replaces observations of a run
        adapter = bench.path.replay.seam
        assert isinstance(adapter, EffectAdapter)
        adapter.instrument(candidate, orders[0].request(), Shelf(), lambda: records(Shelf()))
        bench.path.grants.grant(SCOPE, candidate.procedure.key, REVIEWER)
        self.assertIsInstance(bench.desk.approve(admitted.id, REVIEWER, tuple(runs)), Approved)


class NineReasonTests(unittest.TestCase):
    def test_all_nine_prereg3_reasons_stay_distinct_through_the_combined_desk(self) -> None:
        observed: set[RefusalReason] = set()
        bench = Bench()
        run = bench.failure()
        bench.session.explore(Shelf(release="shelf 2", labels=RELABEL))
        proposal = diagnose(bench.filing, run, bench.session)
        assert isinstance(proposal, Proposal)
        twin = submission_for(bench.filing, proposal.repair.candidate, run.id)
        steps = list(twin.steps)
        structural = {
            RefusalReason.ASSERTION_CHANGED: (
                replace(steps[0], assertion=steps[0].assertion + "x"), *steps[1:]),
            RefusalReason.STEP_COUNT_CHANGED: (steps[0], steps[2]),
            RefusalReason.STEP_ORDER_CHANGED: (steps[1], steps[0], steps[2]),
            RefusalReason.LOCATOR_CHANGED_OUTSIDE_FAILURE: (
                replace(steps[0], locator="row:Other"), *steps[1:]),
        }  # fmt: skip
        for reason, changed in structural.items():
            with self.subTest(reason):
                before = bench.desk.state()
                result = refused(bench.desk.admit(replace(twin, steps=changed)), Stage.ADMISSION)
                self.assertIs(result.reason, reason)
                self.assertEqual(bench.desk.state(), before)
                observed.add(result.reason)
        role = refused(bench.desk.admit(replace(twin, role="checker")), Stage.ADMISSION)
        observed.add(role.reason)
        admitted = bench.desk.admit(twin)
        assert isinstance(admitted, Admitted)
        runs = bench.reproductions(admitted)
        bench.path.grants.grant(SCOPE, admitted.proposal.candidate.procedure.key, REVIEWER)
        # same release, another label: the repaired locator is absent, so the run stops
        unrelabelled = bench.dispatch(
            admitted.proposal.candidate, app=Shelf(release="shelf 2", labels={"Save": "Keep"})
        )
        assert isinstance(unrelabelled, Dispatched)
        paused = unrelabelled.execution.executed.attempt.run
        other = replace(runs[1], request=replace(runs[1].request, role="checker"))
        evidence = {
            "grant": ("reviewer-z", runs),
            "distinct": (REVIEWER, (runs[0], runs[0])),
            "role": (REVIEWER, (runs[0], other)),
            "mixed": (REVIEWER, (runs[0], paused)),
        }
        for name, (reviewer, submitted) in evidence.items():
            with self.subTest(name):
                before = bench.desk.state()
                result = refused(bench.desk.approve(admitted.id, reviewer, submitted),
                                 Stage.APPROVAL)  # fmt: skip
                self.assertEqual(bench.desk.state(), before)
                observed.add(result.reason)
        approved = bench.desk.approve(admitted.id, REVIEWER, runs)
        assert isinstance(approved, Approved)
        self.assertIsInstance(bench.desk.promote(approved.id, runs), Promoted)
        stale = refused(bench.desk.admit(twin), Stage.ADMISSION)
        observed.add(stale.reason)
        self.assertEqual(observed, set(PREREG3))


class GapTests(unittest.TestCase):
    def test_a_learner_conflict_question_holds_dependent_dispatch(self) -> None:
        bench = Bench(learner=True)
        result = bench.dispatch(bench.filing, app=Shelf())
        self.assertIsInstance(result, Withheld)
        assert isinstance(result, Withheld)
        self.assertIn(Reason.LEARNER, {h.reason for h in result.binding.clearance.holds})

    def test_a_snapshot_variant_under_the_catalogue_digest_is_refused_at_admission(self) -> None:
        bench = Bench()
        variant = _slots(bench.filing, "s2.qty", demonstrated="3")
        self.assertEqual(variant.digest, bench.filing.digest)
        result = bench.dispatch(variant)
        assert isinstance(result, Dispatched)
        run = result.execution.executed.attempt.run
        bench.session.explore(Shelf(release="shelf 2", labels=RELABEL))
        proposal = diagnose(bench.filing, run, bench.session)
        assert isinstance(proposal, Proposal)
        before = bench.desk.state()
        refusal = refused(
            bench.desk.admit(submission_for(bench.filing, proposal.repair.candidate, run.id)),
            Stage.ADMISSION,
        )
        self.assertIn(Guard.CATALOGUE, refusal.guards)
        self.assertIs(refusal.reason, RefusalReason.UNCLASSIFIED)
        self.assertEqual(bench.desk.state(), before)
        self.assertEqual(bench.desk.desk.admissions, {})

    def test_an_order_bound_before_an_edit_cannot_dispatch_the_edited_value(self) -> None:
        bench = Bench()
        p = bench.filing
        early = bench.path.replay.bind(
            p, Request(SCOPE, p.role, "fresh-97", overrides=(("s2.qty", "3"),))
        )
        assert not isinstance(early, CombinedRefusal)
        dataset = next(bench.datasets)
        edited = bench.dispatch(p, app=Shelf(), dataset=dataset, edit=bench.edit(p, dataset))
        assert isinstance(edited, Dispatched)
        counting = Counting(Shelf())
        before = bench.desk.state()
        result = bench.path.replay.dispatch(
            early,
            p,
            counting,
            early.request(),
            read=lambda: records(Shelf()),
        )
        self.assertEqual(refused(result, Stage.DISPATCH).guards, {Guard.RESUBMITTED_EDIT})
        self.assertEqual((counting.calls, bench.desk.state()), (0, before))


class Templated(Tampering):
    """The real adapter, assessing every run as if its goal were a #136 template action.

    Generic double only: the Shelf run is unchanged, so the template classifier sees
    the adapter's real observations of a run that is not that template's action.
    """

    def __init__(self, template: Template) -> None:
        super().__init__()
        self.action = RULES[template].action
        self.on = True

    @override
    def assess(self, record: AttemptRecord, evidence: EvidenceRecord) -> Assessment | None:
        if self.on:
            record = replace(record, run=replace(record.run, goal=self.action))
        return super().assess(record, evidence)


class Raising(Tampering):
    """The real adapter, whose ``assess`` raises while ``raises`` is set."""

    def __init__(self) -> None:
        super().__init__()
        self.raises = False
        self.commit_raises = False

    @override
    def commit(
        self, record: AttemptRecord, evidence: EvidenceRecord
    ) -> ObservationCommitment | None:
        if self.commit_raises:
            raise RuntimeError("commit failed")
        return super().commit(record, evidence)

    @override
    def assess(self, record: AttemptRecord, evidence: EvidenceRecord) -> Assessment | None:
        if self.raises:
            raise RuntimeError(f"assess failed for {record.run.id}")
        return super().assess(record, evidence)


class EvaluatorBoundaryTests(unittest.TestCase):
    """Contract 1.1: the template branch runs, and evaluator exceptions refuse typed."""

    def _errored(self, result: object, stage: Stage, runs: tuple[Run, ...]) -> CombinedRefusal:
        refusal = refused(result, stage)
        self.assertEqual(refusal.guards, {Guard.EVIDENCE})
        self.assertIs(refusal.reason, RefusalReason.UNCLASSIFIED)
        errors = [f for f in refusal.findings if f.observed == EVALUATOR_ERROR]
        self.assertEqual({f.where for f in errors}, {f"{r.id}.assessment" for r in runs})
        for finding in errors:
            self.assertRegex(finding.cause, r"^RuntimeError: assess failed for run-")
        record = refusal_record(refusal)
        findings = record["findings"]
        assert isinstance(findings, list)
        self.assertTrue(all(f["cause"].startswith("RuntimeError") for f in findings
                            if f["observed"] == EVALUATOR_ERROR))  # fmt: skip
        return refusal

    def test_the_template_branch_assesses_with_the_adapter_observations(self) -> None:
        for template in Template:
            with self.subTest(template):
                seam = Templated(template)
                bench = Bench(seam=seam)
                admitted, runs = bench.reviewed()
                for run in runs:
                    record = bench.path.book.get(run.id)
                    evidence, seal = bench.path.ledger.get(run.id)
                    goal = replace(record, run=replace(record.run, goal=seam.action))
                    assessment = seam.adapter.assess(goal, evidence)
                    assert assessment is not None
                    binding = bench.path.replay.dispatched(run.id)
                    assert binding is not None
                    self.assertIs(assessment.basis, Basis.TEMPLATE)
                    self.assertIn(assessment.detail, set(EffectOutcome))
                    self.assertEqual(
                        (assessment.run, assessment.seal, assessment.plan, assessment.initial,
                         assessment.observations),
                        (run.id, seal, binding.plan, evidence.initial, binding.observations),
                    )  # fmt: skip
                    # the Shelf run is not this template's action: never confirmed
                    self.assertIsNot(assessment.effect, Confirmation.CONFIRMED)
                before = bench.desk.state()
                refusal = refused(bench.desk.approve(admitted.id, REVIEWER, runs),
                                  Stage.APPROVAL)  # fmt: skip
                self.assertEqual(refusal.guards, {Guard.EVIDENCE})
                self.assertNotIn(EVALUATOR_ERROR, {f.observed for f in refusal.findings})
                self.assertEqual(bench.desk.state(), before)
                seam.on = False
                approved = bench.desk.approve(admitted.id, REVIEWER, runs)
                assert isinstance(approved, Approved)
                self.assertIsInstance(bench.desk.promote(approved.id, runs), Promoted)

    def test_an_assess_exception_refuses_approval_and_promotion_unchanged(self) -> None:
        seam = Raising()
        bench = Bench(seam=seam)
        admitted, runs = bench.reviewed()
        seam.raises = True
        before = bench.desk.state()
        self._errored(bench.desk.approve(admitted.id, REVIEWER, runs), Stage.APPROVAL, runs)
        self.assertEqual(bench.desk.state(), before)
        self.assertEqual(bench.desk.desk.approvals, {})
        seam.raises = False
        approved = bench.desk.approve(admitted.id, REVIEWER, runs)
        assert isinstance(approved, Approved)
        seam.raises = True
        before = bench.desk.state()
        self._errored(bench.desk.promote(approved.id, runs), Stage.PROMOTION, runs)
        self.assertEqual(bench.desk.state(), before)
        seam.raises = False
        self.assertIsInstance(bench.desk.promote(approved.id, runs), Promoted)

    def test_an_untouched_twin_succeeds_after_an_assess_exception(self) -> None:
        seam, twin = Raising(), Bench()
        bench = Bench(seam=seam)
        admitted, runs = bench.reviewed()
        seam.raises = True
        self._errored(bench.desk.approve(admitted.id, REVIEWER, runs), Stage.APPROVAL, runs)
        twin_admitted, twin_runs = twin.reviewed()
        approved = twin.desk.approve(twin_admitted.id, REVIEWER, twin_runs)
        assert isinstance(approved, Approved)
        self.assertIsInstance(twin.desk.promote(approved.id, twin_runs), Promoted)

    def test_only_assess_is_guarded_and_a_missing_commitment_blocks_promotion(self) -> None:
        seam = Raising()
        bench = Bench(seam=seam)
        admitted = bench.admitted()
        seam.commit_raises = True
        with self.assertRaisesRegex(RuntimeError, "commit failed"):
            bench.reproductions(admitted, 1)
        seam.commit_raises, seam.uncommitted = False, True
        uncommitted = bench.reproductions(admitted)
        seam.uncommitted = False
        committed = bench.reproductions(admitted)
        bench.path.grants.grant(SCOPE, admitted.proposal.candidate.procedure.key, REVIEWER)
        approved = bench.desk.approve(admitted.id, REVIEWER, committed)
        assert isinstance(approved, Approved)
        before = bench.desk.state()
        refusal = refused(bench.desk.promote(approved.id, uncommitted), Stage.PROMOTION)
        self.assertIn(Guard.EVIDENCE, refusal.guards)
        missing = {f.where for f in refusal.findings if f.guard is Guard.EVIDENCE}
        self.assertEqual(missing, {f"{r.id}.observations" for r in uncommitted})
        self.assertEqual(bench.desk.state(), before)
        self.assertIsInstance(bench.desk.promote(approved.id, committed), Promoted)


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
                    self.assertFalse(module.startswith("evaluation"), module)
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
