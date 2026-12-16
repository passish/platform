"""Contract tests for #129 decision expiry and the pre-replay gate.

These use a hand-built plan and a generic port double only. The two synthetic
targets are exercised by the frozen measurement in
tests/test_p04_decision_expiry_measurement.py.
"""

import unittest
from collections.abc import Mapping
from dataclasses import replace

from experiments.p04_clarification.gate import Gate, HoldReason, guarded_run
from experiments.p04_clarification.model import Requirement, Rule
from experiments.p04_decision_expiry.ledger import Decisions
from experiments.p04_decision_expiry.mapping import answer_record, repin
from experiments.p04_decision_expiry.model import (
    Action,
    Conflict,
    Limits,
    Outcome,
    Trigger,
)
from experiments.p04_decision_expiry.regressions import PROBES, expected, probe_all
from experiments.p04_decision_expiry.view import DecisionView
from experiments.p04_discovery.knowledge import (
    Assertion,
    AssertionKind,
    Bound,
    Hypothesis,
    HypothesisStatus,
    Knowledge,
)
from experiments.p04_discovery.port import Locator, Observation, Profile
from experiments.p04_learning.claims import Claim, Kind, Scope
from experiments.p04_learning.procedures import Procedure, Step
from experiments.p04_replay.plan import Constraint, Plan, Slot, SlotKind, constraint
from experiments.p04_replay.replay import Replayer, Request

SCOPE = Scope("tenant-test-a", "product-test-a")
OTHER = Scope("tenant-test-b", "product-test-b")
COUNT = "field:/items/{id}/order#count"
NOTE = "field:/notes/new#text"
OWNER = "owner-a"
PEER = "owner-b"
MAX3 = Rule(Bound.MAX, 3)
MAX2 = Rule(Bound.MAX, 2)
MAX5 = Rule(Bound.MAX, 5)
ASSERTION = f"assertion:{COUNT}"


class Touched(RuntimeError):
    pass


class CountingPort:
    """Generic port double: counts every call and stops at the first reset."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def profile(self) -> Profile:
        self.calls.append("profile")
        return Profile(roles=("member",), datasets=("sample",))

    def reset(self, *, dataset: str, role: str) -> Observation:
        self.calls.append(f"reset:{dataset}")
        raise Touched(dataset)

    def act(self, locator: Locator, inputs: Mapping[str, str]) -> Observation:
        self.calls.append(f"act:{locator}")
        raise Touched(str(locator))


def make_plan(field: str, key: str = "procedure:demo-0", scope: Scope = SCOPE) -> Plan:
    procedure = Procedure(
        scope=scope,
        key=key,
        revision=1,
        steps=(Step("submit", "button:Save", "create|/items/{id}"),),
    )
    number = field == COUNT
    slot = Slot(
        f"s0.{field.rsplit('#', 1)[1]}",
        0,
        SlotKind.NUMBER if number else SlotKind.TEXT,
        field,
        "2" if number else "hello",
        None,
    )
    constraints = (Constraint(field, 0, None, None),) if number else ()
    return Plan(procedure, "member", "release-1", "sample", (slot,), constraints)


def ledger(limits: Limits | None = None) -> tuple[Knowledge, Decisions]:
    knowledge = Knowledge(SCOPE)
    knowledge.propose(
        Assertion(ASSERTION, AssertionKind.BOUND, "count is bounded", (COUNT,), 0, "0|count")
    )
    decisions = Decisions(knowledge, limits)
    decisions.grant(OWNER, COUNT)
    decisions.grant(PEER, COUNT)
    return knowledge, decisions


def observed(rule: Rule | None, source: str = "desk-note") -> Requirement:
    return Requirement(
        SCOPE, COUNT, source, Kind.OBSERVED, "Seen at the desk.", rule, 0, 0, "count"
    )


def state(decisions: Decisions) -> tuple[object, ...]:
    return (
        decisions.now,
        decisions.log,
        decisions.queue,
        decisions.history(COUNT),
        decisions.pin(COUNT),
    )


def rule_now(decisions: Decisions) -> Rule | None:
    decided = decisions.in_force(COUNT)
    return None if decided is None else decided.rule


def request(dataset: str = "fresh-1", scope: Scope = SCOPE) -> Request:
    return Request(scope, "member", dataset)


def reaches_port(decisions: Decisions, plan: Plan) -> tuple[Gate, list[str]]:
    """Run through the frozen replayer; report the gate and every port call."""
    port = CountingPort()
    replayer = Replayer(DecisionView(decisions), frozenset({"sample"}))
    try:
        decision, _ = guarded_run(decisions, replayer, plan, port, request())
    except Touched:
        return Gate.PROCEED, port.calls
    return decision.gate, port.calls


class ExclusiveExpiryTests(unittest.TestCase):
    def test_a_decision_is_in_force_before_expiry_and_not_at_it(self) -> None:
        _, decisions = ledger()
        decisions.approve(COUNT, MAX3, actor=OWNER, read=0, expires=6)
        self.assertEqual(decisions.now, 1)
        decisions.advance(4)  # tick 5: last tick in force
        self.assertEqual(rule_now(decisions), MAX3)
        self.assertEqual(decisions.queue[-1].trigger, Trigger.DECISION)
        queued = decisions.advance(1)  # tick 6 == expires
        self.assertIsNone(decisions.in_force(COUNT))
        self.assertEqual([(q.trigger, q.assertion, q.actor) for q in queued],
                         [(Trigger.EXPIRY, ASSERTION, None)])  # fmt: skip
        self.assertEqual(queued[0].tick, 6)
        self.assertEqual(decisions.log[-1].action, Action.EXPIRED)
        self.assertEqual(decisions.log[-1].tick, 6)

    def test_expiry_crossed_inside_a_long_advance_is_logged_at_its_own_tick(self) -> None:
        _, decisions = ledger()
        decisions.approve(COUNT, MAX3, actor=OWNER, read=0, expires=4)
        decisions.advance(10)
        self.assertEqual(decisions.now, 11)
        self.assertEqual(decisions.log[-1].tick, 4)
        self.assertEqual(decisions.advance(5), ())  # never queued twice

    def test_expiry_must_follow_the_recording_tick(self) -> None:
        _, decisions = ledger()
        before = state(decisions)
        for expires in (0, 1, True, 3.0, "3"):
            with self.subTest(expires=expires), self.assertRaises(ValueError):
                decisions.approve(COUNT, MAX3, actor=OWNER, read=0, expires=expires)  # ty: ignore[invalid-argument-type]
        self.assertEqual(state(decisions), before)
        decisions.approve(COUNT, MAX3, actor=OWNER, read=0, expires=2)
        self.assertIsNotNone(decisions.in_force(COUNT))
        decisions.advance(1)
        self.assertIsNone(decisions.in_force(COUNT))


class NoRevivalTests(unittest.TestCase):
    def test_an_expired_correction_does_not_revive_the_superseded_decision(self) -> None:
        _, decisions = ledger()
        decisions.approve(COUNT, MAX3, actor=OWNER, read=0)  # tick 1, no expiry
        decisions.correct(COUNT, MAX2, actor=OWNER, read=1, expires=5)  # tick 2
        decisions.advance(3)  # tick 5
        self.assertIsNone(decisions.in_force(COUNT))
        self.assertEqual(decisions.pin(COUNT), Constraint(COUNT, 2, None, None))
        self.assertEqual([d.rule for d in decisions.history(COUNT)], [MAX3, MAX2])
        view = DecisionView(decisions)
        self.assertIsNone(view.decision(COUNT))
        self.assertEqual(constraint(view, COUNT), decisions.pin(COUNT))

    def test_late_as_of_queries_keep_effective_and_recorded_time(self) -> None:
        _, decisions = ledger()
        decisions.approve(COUNT, MAX3, actor=OWNER, read=0)  # effective 1, recorded 1
        decisions.advance(5)  # tick 6
        late = decisions.correct(COUNT, MAX2, actor=OWNER, read=1, effective=3, expires=10)
        assert late.decision is not None
        self.assertEqual((late.decision.effective, late.decision.recorded), (3, 7))
        rule = lambda e, r: getattr(decisions.as_of(COUNT, effective=e, recorded=r), "rule", None)  # noqa: E731
        self.assertEqual(rule(5, 6), MAX3)  # known at 6: correction not yet recorded
        self.assertEqual(rule(5, 7), MAX2)  # known at 7: correction applied from 3
        self.assertEqual(rule(2, 7), MAX3)  # before the correction was effective
        self.assertIsNone(rule(10, 10))  # exclusive expiry
        self.assertIsNone(rule(0, 7))  # before anything was effective
        decisions.advance(3)
        self.assertIsNone(decisions.in_force(COUNT))
        self.assertEqual(rule(9, 10), MAX2)  # history remains queryable after expiry

    def test_reapproval_after_expiry_names_the_expired_revision(self) -> None:
        _, decisions = ledger()
        decisions.approve(COUNT, MAX3, actor=OWNER, read=0, expires=3)
        decisions.advance(2)
        with self.assertRaises(Conflict):
            decisions.approve(COUNT, MAX3, actor=OWNER, read=0)
        with self.assertRaises(ValueError):
            decisions.correct(COUNT, MAX2, actor=OWNER, read=1)  # nothing in force
        again = decisions.approve(COUNT, MAX3, actor=OWNER, read=1, evidence=("renewal-1",))
        self.assertEqual(again.decision.revision if again.decision else None, 2)
        self.assertEqual(decisions.in_force(COUNT), again.decision)


class ConflictAfterApprovalTests(unittest.TestCase):
    def test_same_authority_answers_cannot_overwrite_an_approved_decision(self) -> None:
        _, decisions = ledger()
        first = decisions.approve(COUNT, MAX3, actor=OWNER, read=0, evidence=("answer-1",))
        before = state(decisions)
        with self.assertRaises(Conflict) as stale:
            decisions.approve(COUNT, MAX5, actor=PEER, read=0)
        self.assertEqual((stale.exception.read, stale.exception.current), (0, 1))
        with self.assertRaises(Conflict):
            decisions.correct(COUNT, MAX5, actor=PEER, read=0)
        with self.assertRaises(ValueError):
            decisions.approve(COUNT, MAX5, actor=PEER, read=1)  # in force: use correct()
        with self.assertRaises(ValueError):
            decisions.correct(COUNT, MAX3, actor=PEER, read=1)  # no change
        self.assertEqual(state(decisions), before)
        self.assertEqual(decisions.in_force(COUNT), first.decision)

    def test_a_peer_correction_naming_the_current_revision_is_kept_with_history(self) -> None:
        _, decisions = ledger()
        decisions.approve(COUNT, MAX3, actor=OWNER, read=0)
        corrected = decisions.correct(COUNT, MAX2, actor=PEER, read=1, evidence=("answer-2",))
        self.assertEqual(corrected.outcome, Outcome.CORRECTED)
        self.assertEqual([d.actor for d in decisions.history(COUNT)], [OWNER, PEER])
        self.assertEqual([q.trigger for q in corrected.queued], [Trigger.CORRECTION])
        with self.assertRaises(Conflict):
            decisions.correct(COUNT, MAX5, actor=OWNER, read=1)

    def test_an_actor_without_authority_leaves_feedback_only(self) -> None:
        _, decisions = ledger()
        decisions.approve(COUNT, MAX3, actor=OWNER, read=0)
        answer = decisions.correct(COUNT, MAX5, actor="volunteer", read=1)
        self.assertEqual(answer.outcome, Outcome.FEEDBACK)
        self.assertIsNone(answer.decision)
        self.assertEqual(answer.claim, f"feedback:{COUNT}:volunteer")
        self.assertEqual(rule_now(decisions), MAX3)
        self.assertEqual(decisions.revision(COUNT), 1)
        self.assertEqual(answer_record(answer)["decision"], None)


class LowerAuthorityTests(unittest.TestCase):
    def test_a_disagreeing_observation_is_retained_and_queued_without_override(self) -> None:
        _, decisions = ledger()
        decisions.approve(COUNT, MAX3, actor=OWNER, read=0)
        retained = decisions.observe(observed(MAX5), evidence=("note-1",))
        self.assertEqual(retained.claim, f"observed:{COUNT}:desk-note")
        self.assertEqual([q.trigger for q in retained.queued], [Trigger.LOWER_AUTHORITY])
        self.assertEqual(retained.queued[0].actor, "desk-note")
        self.assertEqual(rule_now(decisions), MAX3)
        self.assertEqual(decisions.revision(COUNT), 1)
        agreeing = decisions.observe(observed(MAX3, source="desk-note-2"))
        self.assertEqual(agreeing.queued, ())
        before = state(decisions)
        self.assertEqual(decisions.observe(observed(MAX5)).queued, ())  # same value again
        self.assertEqual(state(decisions), before)

    def test_an_observation_after_expiry_does_not_become_the_decision(self) -> None:
        _, decisions = ledger()
        decisions.approve(COUNT, MAX3, actor=OWNER, read=0, expires=3)
        decisions.advance(2)
        retained = decisions.observe(observed(MAX3))
        self.assertEqual(retained.queued, ())
        self.assertIsNone(decisions.in_force(COUNT))
        self.assertEqual(reaches_port(decisions, repin(make_plan(COUNT), decisions)),
                         (Gate.PAUSE, []))  # fmt: skip

    def test_an_approved_kind_or_other_scope_is_rejected_without_change(self) -> None:
        _, decisions = ledger()
        before = state(decisions)
        with self.assertRaises(ValueError):
            decisions.observe(replace(observed(MAX5), kind=Kind.APPROVED))
        with self.assertRaises(ValueError):
            decisions.observe(replace(observed(MAX5), scope=OTHER))
        self.assertEqual(state(decisions), before)


class PauseBeforeTargetTests(unittest.TestCase):
    def test_lapsed_decision_pauses_and_a_plan_pinned_to_it_is_refused(self) -> None:
        _, decisions = ledger()
        decisions.approve(COUNT, MAX3, actor=OWNER, read=0, expires=4)
        pinned = repin(make_plan(COUNT), decisions)
        self.assertEqual(
            reaches_port(decisions, pinned), (Gate.PROCEED, ["profile", "reset:fresh-1"])
        )
        decisions.advance(3)  # tick 4 == expires
        decision = decisions.decide(pinned, request())
        self.assertEqual(decision.gate, Gate.REFUSE)
        self.assertEqual([h.reason for h in decision.holds], [HoldReason.STALE])
        self.assertEqual(reaches_port(decisions, pinned), (Gate.REFUSE, []))
        rebuilt = repin(make_plan(COUNT), decisions)
        decision = decisions.decide(rebuilt, request())
        self.assertEqual(decision.gate, Gate.PAUSE)
        self.assertEqual(
            [(h.reason, h.question, h.revision) for h in decision.holds],
            [(HoldReason.REVIEW, f"decision:{COUNT}", 1)],
        )
        self.assertIn(ASSERTION, decision.reverify)
        self.assertEqual(reaches_port(decisions, rebuilt), (Gate.PAUSE, []))

    def test_independent_work_proceeds_while_a_dependent_plan_is_paused(self) -> None:
        _, decisions = ledger()
        decisions.approve(COUNT, MAX3, actor=OWNER, read=0, expires=2)
        decisions.advance(1)
        self.assertEqual(reaches_port(decisions, repin(make_plan(COUNT), decisions))[0], Gate.PAUSE)
        independent = make_plan(NOTE, key="procedure:demo-1")
        self.assertEqual(decisions.decide(independent, request()).holds, ())
        self.assertEqual(reaches_port(decisions, independent)[0], Gate.PROCEED)

    def test_never_decided_subjects_proceed_and_learner_conflicts_pause(self) -> None:
        knowledge, decisions = ledger()
        self.assertEqual(reaches_port(decisions, make_plan(COUNT))[0], Gate.PROCEED)
        for key, value in (("h1", 3), ("h2", 4)):
            knowledge.hypothesize(
                Hypothesis(key, COUNT, Bound.MAX, value, "guide", HypothesisStatus.OPEN)
            )
        knowledge.reconcile(COUNT)
        decision = decisions.decide(make_plan(COUNT), request())
        self.assertEqual([h.reason for h in decision.holds], [HoldReason.CONFLICT])
        self.assertEqual(reaches_port(decisions, make_plan(COUNT)), (Gate.PAUSE, []))

    def test_malformed_pins_and_other_scopes_are_refused_before_the_port(self) -> None:
        _, decisions = ledger()
        decisions.approve(COUNT, MAX3, actor=OWNER, read=0)
        good = repin(make_plan(COUNT), decisions)
        pin = good.constraints[0]
        bad = {
            "missing": replace(good, constraints=()),
            "duplicate": replace(good, constraints=(pin, pin)),
            "extraneous": replace(good, constraints=(pin, Constraint(NOTE, 0, None, None))),
            "bool revision": replace(good, constraints=(replace(pin, revision=True),)),
            "float value": replace(good, constraints=(replace(pin, value=3.0),)),
            "not a constraint": replace(good, constraints=("max 3",)),
        }
        for name, plan in bad.items():
            with self.subTest(name=name):
                decision = decisions.decide(plan, request())
                self.assertEqual(decision.gate, Gate.REFUSE)
                self.assertEqual({h.reason for h in decision.holds}, {HoldReason.PIN})
                self.assertEqual(reaches_port(decisions, plan), (Gate.REFUSE, []))
        other = decisions.decide(good, request(scope=OTHER))
        self.assertEqual([h.reason for h in other.holds], [HoldReason.SCOPE])
        foreign = make_plan(NOTE, scope=OTHER)
        self.assertEqual(decisions.decide(foreign, request()).gate, Gate.REFUSE)

    def test_decide_is_pure(self) -> None:
        _, decisions = ledger()
        decisions.approve(COUNT, MAX3, actor=OWNER, read=0, expires=3)
        before = state(decisions)
        for _ in range(3):
            decisions.decide(repin(make_plan(COUNT), decisions), request())
        self.assertEqual(state(decisions), before)


COLOUR = "field:/items/{id}/order#colour"


def choice_plan(field: str = COLOUR) -> Plan:
    procedure = Procedure(SCOPE, "procedure:demo-2", 1, (Step("submit", "button:Save", "x"),))
    slot = Slot("s0.colour", 0, SlotKind.CHOICE, field, "red", 0)
    return Plan(procedure, "member", "release-1", "sample", (slot,), ())


class NonNumericDependencyTests(unittest.TestCase):
    """Revision 1.1: a lapsed decision on a text or choice subject pauses its plan."""

    def lapsed(self, subject: str) -> Decisions:
        _, decisions = ledger()
        decisions.grant(OWNER, subject)
        decisions.approve(subject, MAX3, actor=OWNER, read=0, expires=3)
        decisions.advance(2)
        return decisions

    def test_lapsed_text_and_choice_subjects_pause_with_zero_target_calls(self) -> None:
        for subject, plan in ((NOTE, make_plan(NOTE)), (COLOUR, choice_plan())):
            with self.subTest(subject=subject):
                decisions = self.lapsed(subject)
                self.assertEqual(plan.constraints, ())  # no numeric pin to compare
                decision = decisions.decide(repin(plan, decisions), request())
                self.assertEqual(decision.gate, Gate.PAUSE)
                self.assertEqual(
                    [(h.subject, h.question, h.revision, h.reason) for h in decision.holds],
                    [(subject, f"decision:{subject}", 1, HoldReason.REVIEW)],
                )
                self.assertEqual(reaches_port(decisions, plan), (Gate.PAUSE, []))

    def test_controls_never_decided_in_force_reapproved_and_unrelated_proceed(self) -> None:
        _, decisions = ledger()
        decisions.grant(OWNER, NOTE)
        decisions.grant(OWNER, COLOUR)
        self.assertEqual(reaches_port(decisions, make_plan(NOTE))[0], Gate.PROCEED)
        self.assertEqual(reaches_port(decisions, choice_plan())[0], Gate.PROCEED)
        decisions.approve(COLOUR, MAX3, actor=OWNER, read=0, expires=9)
        self.assertEqual(decisions.decide(choice_plan(), request()).holds, ())
        self.assertEqual(reaches_port(decisions, choice_plan())[0], Gate.PROCEED)
        lapsed = self.lapsed(NOTE)
        other = make_plan("field:/notes/other#memo", key="procedure:demo-3")
        self.assertEqual(reaches_port(lapsed, other)[0], Gate.PROCEED)
        lapsed.approve(NOTE, MAX3, actor=OWNER, read=1)
        self.assertEqual(reaches_port(lapsed, make_plan(NOTE))[0], Gate.PROCEED)

    def test_the_regression_probes_meet_the_revision_1_1_expectation(self) -> None:
        results = probe_all()
        self.assertEqual([r["probe"] for r in results], [p.name for p in PROBES])
        for result in results:
            with self.subTest(probe=result["probe"]):
                self.assertTrue(expected(result))
                if result["slot"] != "number":
                    self.assertEqual(result["pins"], 0)


class LimitTests(unittest.TestCase):
    def test_lifetime_and_backdate_limits_are_inclusive_and_checked_first(self) -> None:
        _, decisions = ledger(Limits(max_lifetime=5, max_backdate=2))
        decisions.advance(4)  # now 4; next write records at 5
        before = state(decisions)
        with self.assertRaises(ValueError):
            decisions.approve(COUNT, MAX3, actor=OWNER, read=0, expires=11)  # lifetime 6
        with self.assertRaises(ValueError):
            decisions.approve(COUNT, MAX3, actor=OWNER, read=0, effective=2)  # backdate 3
        with self.assertRaises(ValueError):
            decisions.approve(COUNT, MAX3, actor=OWNER, read=0, effective=6)  # future
        with self.assertRaises(ValueError):
            decisions.approve(COUNT, MAX3, actor="volunteer", read=0, effective=2)
        self.assertEqual(state(decisions), before)
        edge = decisions.approve(COUNT, MAX3, actor=OWNER, read=0, effective=3, expires=8)
        assert edge.decision is not None
        self.assertEqual((edge.decision.effective, edge.decision.recorded), (3, 5))

    def test_limits_and_inputs_are_strictly_typed(self) -> None:
        for bad in ({"max_lifetime": 0}, {"max_backdate": True}, {"max_lifetime": 2.0}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                Limits(**bad)  # ty: ignore[invalid-argument-type]
        _, decisions = ledger()
        before = state(decisions)
        for kwargs in ({"read": True}, {"read": 0.0}, {"read": -1}, {"effective": True}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                decisions.approve(COUNT, MAX3, actor=OWNER, **{"read": 0, **kwargs})  # ty: ignore[invalid-argument-type]
        with self.assertRaises(ValueError):
            decisions.approve(COUNT, MAX3, actor=" ", read=0)
        with self.assertRaises(ValueError):
            decisions.approve(COUNT, MAX3, actor=OWNER, read=0, evidence=["e"])  # ty: ignore[invalid-argument-type]
        with self.assertRaises(ValueError):
            decisions.advance(0)
        self.assertEqual(state(decisions), before)


class JournalTests(unittest.TestCase):
    def test_the_decision_key_accepts_only_authorized_approved_revisions(self) -> None:
        knowledge, decisions = ledger()
        decisions.approve(COUNT, MAX3, actor=OWNER, read=0)
        journal = decisions._journal  # noqa: SLF001 - white-box check of the frozen journal
        forged = Claim(SCOPE, f"decision:{COUNT}", 2, COUNT, "max 99", Kind.OBSERVED, "x", 9, 9)
        with self.assertRaises(ValueError):
            journal.append(forged, expected=1)
        self.assertEqual(decisions.revision(COUNT), 1)
        self.assertIsNone(knowledge.decision(COUNT))  # frozen knowledge is never written


if __name__ == "__main__":
    unittest.main()
