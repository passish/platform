"""End-to-end controls for the #119, #120 and #121 composition on both public targets.

Offline and deterministic. The targets, demonstrations, releases and conditions are
the public synthetic ones from the frozen #111, #120 and #121 scenarios. No private
case, model or network service is used, and nothing is scored.
"""

from __future__ import annotations

import unittest
from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Any, ClassVar

from experiments.p04_clarification import scenario as clarification
from experiments.p04_clarification.gate import Gate as Pre
from experiments.p04_clarification.ledger import Clarifications
from experiments.p04_clarification.mapping import plan_subjects, requirement_from_slot
from experiments.p04_discovery.learner import LabelChange, Session
from experiments.p04_discovery.port import Application, Locator, Observation, Profile
from experiments.p04_integration.attempts import AttemptBook
from experiments.p04_integration.gate import IntegratedGate, approve_admitted
from experiments.p04_integration.pipeline import Executed, Held, Pipeline
from experiments.p04_learning.claims import Kind
from experiments.p04_promotion.authority import Grants
from experiments.p04_promotion.evidence import Ledger, Observer, Verdict, attest
from experiments.p04_promotion.gate import Approval, VerifiedGate, approve, order_for
from experiments.p04_replay.evaluation.recorder import Recorder, records
from experiments.p04_replay.plan import Plan, parse_locator, plan
from experiments.p04_replay.repair import Gate, Proposal, diagnose
from experiments.p04_replay.replay import Replayer, Request, Run, Status
from experiments.p04_replay.run import FACTORIES
from experiments.p04_replay.scenario import HARBOR, SEED
from experiments.p04_replay.scenario import Target as Spec
from experiments.p04_resilient_replay.attempt import (
    Cleanup,
    Completion,
    InterventionKind,
    Outcome,
)
from experiments.p04_resilient_replay.hook import Decision, Hook
from experiments.p04_resilient_replay.hook import Verdict as HookVerdict
from experiments.p04_resilient_replay.isolation import Candidate, isolate
from experiments.p04_resilient_replay.resilient import ResilientReplayer
from experiments.p04_resilient_replay.scenario import CASES

REVIEWER = "reviewer-integration"
HELPER = "office-helper"
CLARIFY = {"A": clarification.SEED, "B": clarification.HARBOR}
RESILIENT = {case.spec.name: case for case in CASES}


class Counting:
    """Test double: counts every port call, to show a hold never reaches the target."""

    def __init__(self, app: Application) -> None:
        self._app = app
        self.calls = 0

    def profile(self) -> Profile:
        self.calls += 1
        return self._app.profile()

    def reset(self, *, dataset: str, role: str) -> Observation:
        self.calls += 1
        return self._app.reset(dataset=dataset, role=role)

    def act(self, locator: Locator, inputs: Mapping[str, str]) -> Observation:
        self.calls += 1
        return self._app.act(locator, inputs)


class Bench:
    """One discovery session composed with #120, #121 and #119 on one public target.

    ``vague`` builds the session from the #120 journeys without numeric statements, so
    no question is open until a statement is submitted. Otherwise the #111 journeys are
    used and the frozen learner's question is answered as in the #111 harness.
    """

    def __init__(self, spec: Spec, *, vague: bool = False) -> None:
        self.spec = spec
        self.factory: Callable[..., Application] = FACTORIES[spec.name]
        self.session = Session(spec.scope)
        if vague:
            self.session.explore(self.factory(), CLARIFY[spec.name].demonstrations)
        else:
            self.session.explore(self.factory(), spec.demonstrations)
            knowledge = self.session.knowledge
            knowledge.grant(spec.owner, spec.subject)
            question = knowledge.open_for(spec.subject)
            assert question is not None
            chosen = next(
                h.key for h in knowledge.hypotheses(spec.subject) if h.claim == spec.approve
            )
            knowledge.answer(question.key, chosen, actor=spec.owner, read=0)
        knowledge = self.session.knowledge
        self.clarifications = Clarifications(knowledge)
        seen = frozenset(item.dataset for item in self.session.evidence())
        self.replayer = Replayer(knowledge, seen)
        self.layer = ResilientReplayer(self.replayer)
        self.ledger, self.book, self.grants = Ledger(), AttemptBook(), Grants()
        self.frozen = Gate(knowledge)
        self.verified = VerifiedGate(self.frozen, self.ledger, self.grants)
        self.gate = IntegratedGate(self.verified, self.book, self.clarifications)
        self.pipeline = Pipeline(self.clarifications, self.layer, self.ledger, self.book)
        self.plans = [plan(self.session, d, spec.scope) for d in self.session.drafts()]

    # targets ---------------------------------------------------------------
    def relabelled(self) -> Application:
        return self.factory(release=self.spec.relabel_release, labels=dict(self.spec.relabel))

    def execute(
        self, p: Plan, app: Application, dataset: str, *, hook: Hook | None = None
    ) -> Held | Executed:
        request = Request(self.spec.scope, p.role, dataset)
        return self.pipeline.execute(p, app, request, read=lambda: records(app), hook=hook)

    def executed(self, p: Plan, app: Application, dataset: str, **options: Any) -> Executed:
        result = self.execute(p, app, dataset, **options)
        assert isinstance(result, Executed), result
        return result

    # preparation -----------------------------------------------------------
    def proposals(self) -> list[Proposal]:
        """Original failures on the relabel release through the pipeline, then diagnose."""
        failed = []
        for p in self.plans:
            result = self.executed(p, self.relabelled(), "fresh-303")
            if result.attempt.outcome is Outcome.INCONCLUSIVE:
                failed.append((p, result.attempt.run))
        self.session.explore(self.relabelled())
        found = [diagnose(p, run, self.session) for p, run in failed]
        assert found and all(isinstance(f, Proposal) for f in found), found
        return [f for f in found if isinstance(f, Proposal)]

    def reproduce(self, proposal: Proposal, *datasets: str, hook: Hook | None = None) -> list[Run]:
        return [
            self.executed(proposal.candidate, self.relabelled(), d, hook=hook).attempt.run
            for d in datasets
        ]

    def approval(self, proposal: Proposal, runs: tuple[Run, ...]) -> Approval:
        self.grants.grant(self.spec.scope, proposal.candidate.procedure.key, REVIEWER)
        return approve(REVIEWER, proposal, proposal.plan.procedure, runs, self.ledger, self.grants)

    def assisting(self, proposal: Proposal) -> Hook:
        """A named human approves the final, submitting step of the candidate."""
        candidate = proposal.candidate
        last = len(candidate.procedure.steps) - 1
        return Hook(
            self.spec.scope,
            candidate.procedure.key,
            frozenset({last}),
            lambda _: Decision(
                HookVerdict.ALLOW, HELPER, "confirmed the submission", InterventionKind.APPROVED
            ),
        )

    # observation -------------------------------------------------------------
    def state(self) -> tuple[object, ...]:
        return (
            self.ledger.seals(),
            len(self.book),
            frozenset(self.frozen.consumed),
            len(self.frozen.promotions),
            len(self.verified.promotions),
            len(self.gate.promotions),
            len(self.replayer.runs),
        )

    def refused(self, proposal: Proposal, runs: tuple[Run, ...], approval: Approval | None) -> str:
        before = self.state()
        with self_raises() as caught:
            self.gate.promote(
                proposal, current=proposal.plan.procedure, runs=runs, approval=approval
            )
        assert self.state() == before, "a refusal changed state"
        return caught.message

    def verified_alone(self, proposal: Proposal, runs: tuple[Run, ...], approval: Approval) -> bool:
        """Would the #119 gate alone promote? Uses a throwaway frozen gate; no state change."""
        throwaway = VerifiedGate(Gate(self.session.knowledge), self.ledger, self.grants)
        try:
            throwaway.promote(
                proposal, current=proposal.plan.procedure, runs=runs, approval=approval
            )
        except ValueError:
            return False
        return True


class self_raises:  # noqa: N801 - small context manager used like assertRaises
    message = ""

    def __enter__(self) -> self_raises:
        return self

    def __exit__(self, kind: object, error: object, _: object) -> bool:
        if not isinstance(error, ValueError):
            raise AssertionError(f"expected a ValueError refusal, got {error!r}")
        self.message = str(error)
        return True


class Controls:
    """Controls run once per product; subclasses set ``SPEC``."""

    SPEC: ClassVar[Spec]
    assertEqual: Any
    assertIn: Any
    assertTrue: Any
    assertFalse: Any
    assertIsInstance: Any
    assertIs: Any
    assertIsNotNone: Any
    assertRaisesRegex: Any

    # valid promotion -----------------------------------------------------------
    def test_valid_promotion_keeps_the_original_failure(self) -> None:
        bench = Bench(self.SPEC)
        proposal = bench.proposals()[0]
        runs = tuple(bench.reproduce(proposal, "fresh-311", "fresh-312"))
        approval = approve_admitted(
            REVIEWER,
            proposal,
            proposal.plan.procedure,
            runs,
            book=bench.book,
            ledger=bench.ledger,
            grants=_granted(bench, proposal),
            clarifications=bench.clarifications,
        )
        result = bench.gate.promote(
            proposal, current=proposal.plan.procedure, runs=runs, approval=approval
        )
        original = proposal.plan.procedure
        self.assertEqual(result.promotion.promotion.procedure, proposal.repair.candidate)
        self.assertEqual(result.promotion.promotion.procedure.revision, original.revision + 1)
        self.assertEqual(result.failure, proposal.repair.failure)
        self.assertEqual(result.failure.reason, proposal.run.reason)
        self.assertEqual(result.promotion.promotion.failed_run, proposal.run)
        self.assertEqual(result.original.run, proposal.run)
        self.assertIs(result.original.outcome, Outcome.INCONCLUSIVE)
        self.assertIs(bench.book.get(proposal.run.id).verdict, Verdict.AUTOMATION)
        self.assertTrue(proposal.run in bench.replayer.runs)
        for record in result.attempts:
            self.assertIs(record.completion, Completion.AUTONOMOUS)
            self.assertIs(record.cleanup, Cleanup.CLEANED)
            self.assertTrue(record.journal)
            self.assertEqual(record.seal, bench.ledger.get(record.run.id)[1])
        self.assertEqual([r.run for r in result.attempts], list(runs))
        self.assertEqual(len(bench.gate.promotions), 1)
        # the same evidence is consumed and cannot promote again
        bench.refused(proposal, runs, approval)

    # assisted success ------------------------------------------------------------
    def test_assisted_success_mixed_into_reproductions_is_not_promoted(self) -> None:
        bench = Bench(self.SPEC)
        proposal = bench.proposals()[0]
        (autonomous,) = bench.reproduce(proposal, "fresh-311")
        (assisted,) = bench.reproduce(proposal, "fresh-312", hook=bench.assisting(proposal))
        record = bench.book.get(assisted.id)
        self.assertIs(assisted.status, Status.PASSED)
        self.assertIs(record.completion, Completion.ASSISTED)
        self.assertIs(record.verdict, Verdict.VERIFIED)
        self.assertEqual([i.actor for i in record.interventions], [HELPER])
        runs = (autonomous, assisted)
        approval = bench.approval(proposal, runs)
        # the gap: #111 runs lose assistance, so #119 alone would promote
        self.assertTrue(bench.verified_alone(proposal, runs, approval))
        with self.assertRaisesRegex(ValueError, "completion assisted"):
            approve_admitted(
                REVIEWER,
                proposal,
                proposal.plan.procedure,
                runs,
                book=bench.book,
                ledger=bench.ledger,
                grants=bench.grants,
                clarifications=bench.clarifications,
            )
        self.assertIn("completion assisted", bench.refused(proposal, runs, approval))
        self.assertIn(
            "completion assisted", bench.refused(proposal, (assisted, autonomous), approval)
        )
        # an autonomous replacement promotes once afterwards
        (again,) = bench.reproduce(proposal, "fresh-313")
        valid = bench.approval(proposal, (autonomous, again))
        bench.gate.promote(
            proposal, current=proposal.plan.procedure, runs=(autonomous, again), approval=valid
        )
        self.assertEqual(len(bench.gate.promotions), 1)

    # #121 pause ------------------------------------------------------------------
    def test_a_paused_attempt_is_not_admitted(self) -> None:
        bench = Bench(self.SPEC)
        proposal = bench.proposals()[0]
        candidate = proposal.candidate
        last = len(candidate.procedure.steps) - 1
        pause = Hook(
            self.SPEC.scope,
            candidate.procedure.key,
            frozenset({last}),
            lambda _: Decision(HookVerdict.PAUSE, HELPER, "waiting for the desk"),
        )
        (one,) = bench.reproduce(proposal, "fresh-311")
        (paused,) = bench.reproduce(proposal, "fresh-312", hook=pause)
        record = bench.book.get(paused.id)
        self.assertIs(record.outcome, Outcome.PAUSED)
        approval = bench.approval(proposal, (one, paused))
        self.assertIn("outcome paused", bench.refused(proposal, (one, paused), approval))

    def test_assisted_original_failure_is_not_kept_as_the_failure(self) -> None:
        bench = Bench(self.SPEC)
        p = bench.plans[0]
        first = Hook(
            self.SPEC.scope,
            p.procedure.key,
            frozenset({0}),
            lambda _: Decision(
                HookVerdict.ALLOW, HELPER, "opened the record", InterventionKind.PERFORMED
            ),
        )
        original = bench.executed(p, bench.relabelled(), "fresh-303", hook=first)
        self.assertIs(original.attempt.outcome, Outcome.INCONCLUSIVE)
        self.assertIs(original.evidence.verdict, Verdict.AUTOMATION)
        self.assertTrue(original.attempt.interventions)
        bench.session.explore(bench.relabelled())
        proposal = diagnose(p, original.attempt.run, bench.session)
        assert isinstance(proposal, Proposal), proposal
        runs = tuple(bench.reproduce(proposal, "fresh-311", "fresh-312"))
        approval = bench.approval(proposal, runs)
        self.assertTrue(bench.verified_alone(proposal, runs, approval))
        message = bench.refused(proposal, runs, approval)
        self.assertIn("is not an original failure", message)
        self.assertIn("assisted", message)

    # missing and mismatched attempts ---------------------------------------------
    def test_missing_attempt_is_refused_although_evidence_exists(self) -> None:
        bench = Bench(self.SPEC)
        proposal = bench.proposals()[0]
        (one,) = bench.reproduce(proposal, "fresh-311")
        # a second reproduction attested by the evaluator, but outside the pipeline
        app = bench.relabelled()
        observer = Observer(app)
        recorder = Recorder(observer, lambda: records(app))
        references, mark, seen = recorder.references(), recorder.mark(), observer.mark()
        request = Request(self.SPEC.scope, proposal.candidate.role, "fresh-312")
        direct = bench.replayer.cleanup(
            recorder, bench.replayer.run(proposal.candidate, recorder, request)
        )
        evidence = attest(
            order_for(proposal.candidate, "fresh-312"),
            direct.record(),
            recorder.since(mark),
            observer.since(seen),
            references,
        )
        self.assertIs(evidence.verdict, Verdict.VERIFIED)
        bench.ledger.append(evidence)
        runs = (one, direct)
        approval = bench.approval(proposal, runs)
        self.assertTrue(bench.verified_alone(proposal, runs, approval))
        self.assertIn(f"no attempt record for {direct.id}", bench.refused(proposal, runs, approval))
        # an original failure that the pipeline never recorded is refused too
        foreign = replace(proposal, run=replace(proposal.run, id="run-9999"))
        self.assertIn("no attempt record for run-9999", bench.refused(foreign, (one,), approval))

    def test_mismatched_attempt_is_refused(self) -> None:
        bench = Bench(self.SPEC)
        proposal = bench.proposals()[0]
        one, two = bench.reproduce(proposal, "fresh-311", "fresh-312")
        approval = bench.approval(proposal, (one, two))
        edited = replace(two, reason="edited after the attempt")
        # #119 compares facts only; the edited reason passes it
        self.assertTrue(bench.verified_alone(proposal, (one, edited), approval))
        for changed in (
            edited,
            replace(two, revision=float(two.revision)),
            replace(two, cleaned=1),
            replace(two, steps=two.steps[:-1]),
            replace(two, id=one.id),
        ):
            message = bench.refused(proposal, (one, changed), approval)
            self.assertIn("not the run its attempt recorded", message)
        # the original failure must be exactly the recorded one
        moved = replace(proposal, run=replace(proposal.run, reason="automation: edited"))
        self.assertIn(
            "not the run its attempt recorded", bench.refused(moved, (one, two), approval)
        )
        stale = replace(proposal, run=replace(proposal.run, failed_step=None))
        self.assertIn(
            "not the run its attempt recorded", bench.refused(stale, (one, two), approval)
        )
        # the unchanged evidence still promotes once
        bench.gate.promote(
            proposal, current=proposal.plan.procedure, runs=(one, two), approval=approval
        )
        self.assertEqual(len(bench.gate.promotions), 1)

    # masked regression -------------------------------------------------------------
    def test_masked_regression_is_not_promoted(self) -> None:
        case = RESILIENT[self.SPEC.name]
        bench = Bench(self.SPEC)
        options: dict[str, object] = {
            "release": case.masked_release,
            "labels": dict(case.relabel),
            **dict(case.masked),
        }
        bench.session.explore(bench.factory(**options))
        p = next(x for x in bench.plans if x.procedure.steps[-1].action == case.regressed)
        original = bench.executed(p, bench.factory(**options), "fresh-401")
        self.assertIs(original.attempt.outcome, Outcome.INCONCLUSIVE)
        self.assertIsInstance(diagnose(p, original.attempt.run, bench.session), str)
        found = isolate(p, original.attempt.run, bench.session)
        self.assertIsInstance(found, Candidate)
        assert isinstance(found, Candidate)
        # lift the #121 candidate into a #111 proposal so it can reach the gate
        step = p.procedure.steps[found.failure.index]
        before = parse_locator(step.locator)[1]
        after = parse_locator(found.locator)[1]
        change = LabelChange(step.action, before, after, case.masked_release, 0)
        proposal = Proposal(p, original.attempt.run, change, found.repair)
        runs = []
        for dataset in ("fresh-402", "fresh-403"):
            result = bench.executed(proposal.candidate, bench.factory(**options), dataset)
            self.assertIs(result.attempt.run.status, Status.FAILED)
            self.assertIs(result.evidence.verdict, Verdict.REGRESSION)
            runs.append(result.attempt.run)
        approval = bench.approval(proposal, tuple(runs))
        self.assertFalse(bench.verified_alone(proposal, tuple(runs), approval))
        message = bench.refused(proposal, tuple(runs), approval)
        self.assertIn("outcome failed", message)
        self.assertIn("evaluator verdict regression", message)
        with self.assertRaisesRegex(ValueError, "outcome failed"):
            approve_admitted(
                REVIEWER,
                proposal,
                p.procedure,
                tuple(runs),
                book=bench.book,
                ledger=bench.ledger,
                grants=bench.grants,
                clarifications=bench.clarifications,
            )
        self.assertEqual(bench.gate.promotions, [])

    # dependent pause -----------------------------------------------------------------
    def test_dependent_pause_holds_replay_and_blocks_promotion(self) -> None:
        case = CLARIFY[self.SPEC.name]
        bench = Bench(self.SPEC, vague=True)
        proposal = next(x for x in bench.proposals() if case.subject in plan_subjects(x.candidate))
        runs = tuple(bench.reproduce(proposal, "fresh-311", "fresh-312"))
        approval = bench.approval(proposal, runs)
        draft = next(d for d in bench.session.drafts() if d.key == proposal.plan.procedure.key)
        bench.clarifications.submit(
            requirement_from_slot(
                self.SPEC.scope,
                draft,
                proposal.plan,
                case.slot,
                source=case.source,
                kind=Kind.INFERRED,
                text=case.vague,
                rule=None,
            )
        )
        self.assertIsNotNone(bench.clarifications.open_for(case.subject))
        # a further replay of the dependent candidate is held before the target is touched
        counting = Counting(bench.relabelled())
        before = bench.state()
        held = bench.execute(proposal.candidate, counting, "fresh-313")
        self.assertIsInstance(held, Held)
        assert isinstance(held, Held)
        self.assertIs(held.decision.gate, Pre.PAUSE)
        self.assertEqual(counting.calls, 0)
        self.assertEqual(bench.state(), before)
        # promotion re-asks #120 and refuses, although #119 alone would promote
        self.assertTrue(bench.verified_alone(proposal, runs, approval))
        self.assertIn("#120 now gives pause", bench.refused(proposal, runs, approval))
        with self.assertRaisesRegex(ValueError, "#120 now gives pause"):
            approve_admitted(
                REVIEWER,
                proposal,
                proposal.plan.procedure,
                runs,
                book=bench.book,
                ledger=bench.ledger,
                grants=bench.grants,
                clarifications=bench.clarifications,
            )

    def test_refused_request_never_reaches_the_target(self) -> None:
        bench = Bench(self.SPEC)
        p = bench.plans[0]
        counting = Counting(bench.factory())
        other = replace(self.SPEC.scope, tenant=self.SPEC.scope.tenant + "-other")
        before = bench.state()
        held = bench.pipeline.execute(
            p, counting, Request(other, p.role, "fresh-321"), read=lambda: records(counting)
        )
        self.assertIsInstance(held, Held)
        assert isinstance(held, Held)
        self.assertIs(held.decision.gate, Pre.REFUSE)
        self.assertEqual(counting.calls, 0)
        self.assertEqual(bench.state(), before)


def _granted(bench: Bench, proposal: Proposal) -> Grants:
    bench.grants.grant(bench.spec.scope, proposal.candidate.procedure.key, REVIEWER)
    return bench.grants


class SeedLibraryControls(Controls, unittest.TestCase):
    SPEC = SEED


class HarborDeskControls(Controls, unittest.TestCase):
    SPEC = HARBOR


if __name__ == "__main__":
    unittest.main()
