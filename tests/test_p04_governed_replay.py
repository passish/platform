"""Contract tests for #134: one governed history behind one pre-replay interface.

Target-free: a hand-built plan and a generic port double only. The two public
synthetic targets are exercised by the frozen measurement in
tests/test_p04_governed_replay_measurement.py.
"""

import unittest
from collections.abc import Mapping
from dataclasses import replace

from experiments.p04_clarification.gate import Gate, HoldReason, guarded_run
from experiments.p04_clarification.ledger import Clarifications
from experiments.p04_clarification.model import Requirement, Rule
from experiments.p04_decision_expiry.ledger import Decisions
from experiments.p04_decision_expiry.model import Conflict, Limits
from experiments.p04_discovery.knowledge import (
    Assertion,
    AssertionKind,
    Bound,
    Hypothesis,
    HypothesisStatus,
    Knowledge,
)
from experiments.p04_discovery.port import Locator, Observation, Profile
from experiments.p04_governed_replay.history import GovernedDecisions
from experiments.p04_governed_replay.interface import (
    Clearance,
    Hold,
    Reason,
    to_replay_decision,
)
from experiments.p04_governed_replay.mapping import answer_record, clearance_record, repin
from experiments.p04_governed_replay.model import (
    Action,
    Outcome,
    QuestionKind,
    QuestionStatus,
    Trigger,
)
from experiments.p04_governed_replay.view import HistoryView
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
INTRUDER = "visitor"
MAX3 = Rule(Bound.MAX, 3)
MAX2 = Rule(Bound.MAX, 2)
MAX5 = Rule(Bound.MAX, 5)
ASSERTION = f"assertion:{COUNT}"


class Touched(RuntimeError):
    pass


class CountingPort:
    """Generic port double: counts every call, reset included, and stops at the first."""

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
        scope=scope, key=key, revision=1, steps=(Step("submit", "button:Save", "create|/x"),)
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


def governed(limits: Limits | None = None) -> tuple[Knowledge, GovernedDecisions]:
    knowledge = Knowledge(SCOPE)
    knowledge.propose(
        Assertion(ASSERTION, AssertionKind.BOUND, "count is bounded", (COUNT,), 0, "0|count")
    )
    history = GovernedDecisions(knowledge, limits)
    for actor in (OWNER, PEER):
        history.grant(actor, COUNT)
        history.grant(actor, NOTE)
    return knowledge, history


def statement(
    rule: Rule | None, source: str = "guide", kind: Kind = Kind.INFERRED, subject: str = COUNT
) -> Requirement:
    return Requirement(SCOPE, subject, source, kind, "Only a few.", rule, 0, 0, "count")


def some[T](value: T | None) -> T:
    assert value is not None
    return value


def request(dataset: str = "fresh-1", scope: Scope = SCOPE) -> Request:
    return Request(scope, "member", dataset)


def state(history: GovernedDecisions) -> tuple[object, ...]:
    return (
        history.now,
        history.log,
        history.queue,
        history.history(COUNT),
        history.questions(COUNT),
        history.pin(COUNT),
    )


def reasons(clearance: Clearance) -> set[Reason]:
    return {hold.reason for hold in clearance.holds}


def reaches_port(history: GovernedDecisions, plan: Plan) -> tuple[Gate, list[str]]:
    """Run through the frozen replayer behind the #120 adapter; report every port call."""
    port = CountingPort()
    replayer = Replayer(HistoryView(history), frozenset({"sample"}))
    try:
        decision, _ = guarded_run(history, replayer, plan, port, request())
    except Touched:
        return Gate.PROCEED, port.calls
    return decision.gate, port.calls


def approved(history: GovernedDecisions, rule: Rule = MAX3, **options: object) -> None:
    """Open a review question and let the owner approve it."""
    asked = history.submit(statement(rule))
    assert asked.question is not None
    history.approve(
        COUNT,
        rule,
        actor=OWNER,
        read=history.revision(COUNT),
        seen=asked.question.revision,
        **options,  # ty: ignore[invalid-argument-type]
    )


class QuestionTests(unittest.TestCase):
    def test_vague_statement_opens_a_scoped_question_and_pauses_only_dependents(self) -> None:
        _, h = governed()
        asked = h.submit(statement(None))
        self.assertIsNotNone(asked.question)
        assert asked.question is not None
        self.assertIs(asked.question.kind, QuestionKind.AMBIGUOUS)
        self.assertEqual(asked.question.key, f"question:{COUNT}")
        clearance = h.clear(repin(make_plan(COUNT), h), request())
        self.assertIs(clearance.gate, Gate.PAUSE)
        self.assertEqual(reasons(clearance), {Reason.AMBIGUOUS})
        self.assertEqual(reaches_port(h, repin(make_plan(COUNT), h)), (Gate.PAUSE, []))
        gate, calls = reaches_port(h, make_plan(NOTE, key="procedure:demo-1"))
        self.assertIs(gate, Gate.PROCEED)
        self.assertTrue(calls)
        other = h.clear(make_plan(COUNT), request(scope=OTHER))
        self.assertEqual((other.gate, reasons(other)), (Gate.REFUSE, {Reason.SCOPE}))

    def test_question_kinds_follow_the_sources(self) -> None:
        _, h = governed()
        self.assertIs(some(h.submit(statement(MAX3)).question).kind, QuestionKind.REVIEW)
        self.assertIs(some(h.submit(statement(MAX5, "desk")).question).kind, QuestionKind.CONFLICT)
        self.assertIs(some(h.submit(statement(None, "desk")).question).kind, QuestionKind.AMBIGUOUS)
        # the same statement again changes nothing
        before = state(h)
        h.submit(statement(None, "desk"))
        self.assertEqual(state(h), before)

    def test_stale_answers_and_feedback_change_nothing(self) -> None:
        _, h = governed()
        h.submit(statement(MAX3))
        before = state(h)
        with self.assertRaisesRegex(ValueError, "stale question"):
            h.approve(COUNT, MAX3, actor=OWNER, read=0, seen=2)
        with self.assertRaises(Conflict):
            h.approve(COUNT, MAX3, actor=OWNER, read=1, seen=1)
        for seen in (True, 1.0, "1"):
            with self.assertRaises(ValueError):
                h.approve(COUNT, MAX3, actor=OWNER, read=0, seen=seen)  # ty: ignore[invalid-argument-type]
        self.assertEqual(state(h), before)
        feedback = h.approve(COUNT, MAX3, actor=INTRUDER, read=0, seen=1)
        self.assertIs(feedback.outcome, Outcome.FEEDBACK)
        self.assertIsNone(feedback.decision)
        self.assertEqual(h.revision(COUNT), 0)
        self.assertEqual(h.log[-1].action, Action.FEEDBACK)
        self.assertEqual(h.log[-1].actor, INTRUDER)
        self.assertIsNotNone(h.open_question(COUNT))

    def test_approval_resolves_the_question_and_stale_pins_are_refused(self) -> None:
        _, h = governed()
        old = repin(make_plan(COUNT), h)
        approved(h)
        self.assertEqual(some(h.question(COUNT)).status, QuestionStatus.RESOLVED)
        self.assertEqual(h.pin(COUNT), Constraint(COUNT, 1, Bound.MAX, 3))
        self.assertEqual(reaches_port(h, old), (Gate.REFUSE, []))
        gate, calls = reaches_port(h, repin(make_plan(COUNT), h))
        self.assertIs(gate, Gate.PROCEED)
        self.assertEqual(calls[0], "profile")
        self.assertEqual(constraint(HistoryView(h), COUNT), h.pin(COUNT))


class DisputeTests(unittest.TestCase):
    def test_equal_authority_dispute_pauses_without_overriding(self) -> None:
        _, h = governed()
        approved(h)
        pinned = repin(make_plan(COUNT), h)
        with self.assertRaises(Conflict):
            h.correct(COUNT, MAX2, actor=PEER, read=0)
        disputed = h.dispute(COUNT, MAX2, actor=PEER, read=1, evidence=("note:peer",))
        self.assertIs(disputed.outcome, Outcome.DISPUTED)
        self.assertEqual(disputed.claim, f"dispute:{COUNT}:{PEER}")
        assert disputed.question is not None
        self.assertIs(disputed.question.kind, QuestionKind.DISPUTE)
        self.assertEqual([q.trigger for q in disputed.queued], [Trigger.DISPUTE])
        self.assertEqual(h.pin(COUNT), Constraint(COUNT, 1, Bound.MAX, 3))
        self.assertEqual(HistoryView(h).decision(COUNT), (Bound.MAX, 3))
        clearance = h.clear(pinned, request())
        self.assertEqual((clearance.gate, reasons(clearance)), (Gate.PAUSE, {Reason.DISPUTE}))
        self.assertEqual(reaches_port(h, pinned), (Gate.PAUSE, []))
        with self.assertRaisesRegex(ValueError, "is open"):
            h.correct(COUNT, MAX2, actor=OWNER, read=1)
        # lower authority while disputed: retained and queued, no override
        kept = h.submit(statement(MAX5, "desk", Kind.OBSERVED))
        self.assertEqual([q.trigger for q in kept.queued], [Trigger.LOWER_AUTHORITY])
        self.assertIs(some(h.open_question(COUNT)).kind, QuestionKind.DISPUTE)

    def test_confirmation_keeps_valid_pins_valid(self) -> None:
        _, h = governed()
        approved(h)
        pinned = repin(make_plan(COUNT), h)
        question = h.dispute(COUNT, MAX2, actor=PEER, read=1).question
        assert question is not None
        confirmed = h.approve(COUNT, MAX3, actor=OWNER, read=1, seen=question.revision)
        self.assertIs(confirmed.outcome, Outcome.CONFIRMED)
        self.assertEqual(h.revision(COUNT), 1)
        self.assertEqual(h.clear(pinned, request()).gate, Gate.PROCEED)
        self.assertEqual(reaches_port(h, pinned)[0], Gate.PROCEED)

    def test_resolution_with_another_rule_writes_a_revision(self) -> None:
        _, h = governed()
        approved(h)
        pinned = repin(make_plan(COUNT), h)
        question = h.dispute(COUNT, MAX2, actor=PEER, read=1).question
        assert question is not None
        resolved = h.approve(COUNT, MAX2, actor=OWNER, read=1, seen=question.revision)
        self.assertIs(resolved.outcome, Outcome.CORRECTED)
        self.assertEqual(h.revision(COUNT), 2)
        self.assertEqual(h.clear(pinned, request()).gate, Gate.REFUSE)

    def test_invalid_disputes_are_rejected(self) -> None:
        _, h = governed()
        with self.assertRaisesRegex(ValueError, "no decision in force"):
            h.dispute(COUNT, MAX2, actor=PEER, read=0)
        approved(h)
        before = state(h)
        with self.assertRaisesRegex(ValueError, "different rule"):
            h.dispute(COUNT, MAX3, actor=PEER, read=1)
        with self.assertRaisesRegex(ValueError, "corrects instead"):
            h.dispute(COUNT, MAX2, actor=OWNER, read=1)
        self.assertEqual(state(h), before)
        self.assertIs(h.dispute(COUNT, MAX2, actor=INTRUDER, read=1).outcome, Outcome.FEEDBACK)


class ExpiryTests(unittest.TestCase):
    def test_exclusive_expiry_opens_the_question_and_revives_nothing(self) -> None:
        _, h = governed()
        approved(h)
        h.correct(COUNT, MAX2, actor=PEER, read=1, expires=h.now + 4)
        expires = h.history(COUNT)[-1].expires
        h.advance(2)
        pinned = repin(make_plan(COUNT), h)
        self.assertEqual(h.clear(pinned, request()).gate, Gate.PROCEED)
        lapsed = h.advance(1)
        self.assertEqual(h.now, expires)
        self.assertEqual(
            [(q.trigger, q.actor, q.tick) for q in lapsed], [(Trigger.EXPIRY, None, expires)]
        )
        self.assertIsNone(h.in_force(COUNT))
        self.assertEqual(h.pin(COUNT), Constraint(COUNT, 2, None, None))
        self.assertIsNone(HistoryView(h).decision(COUNT))
        self.assertIs(some(h.open_question(COUNT)).kind, QuestionKind.EXPIRED)
        stale = h.clear(pinned, request())
        self.assertEqual(stale.gate, Gate.REFUSE)
        self.assertEqual(reasons(stale), {Reason.EXPIRED, Reason.STALE})
        rebuilt = h.clear(repin(make_plan(COUNT), h), request())
        self.assertEqual((rebuilt.gate, reasons(rebuilt)), (Gate.PAUSE, {Reason.EXPIRED}))
        self.assertEqual(reaches_port(h, repin(make_plan(COUNT), h)), (Gate.PAUSE, []))
        self.assertEqual([d.rule for d in h.history(COUNT)], [MAX3, MAX2])

    def test_statement_after_expiry_revises_the_question_and_correct_needs_an_answer(
        self,
    ) -> None:
        _, h = governed()
        approved(h, expires=4)
        h.advance(3)
        self.assertIsNone(h.in_force(COUNT))
        revised = h.submit(statement(MAX2, "desk", Kind.OBSERVED))
        assert revised.question is not None
        self.assertIs(revised.question.kind, QuestionKind.REVIEW)
        self.assertEqual(revised.queued, ())
        with self.assertRaisesRegex(ValueError, "is open"):
            h.correct(COUNT, MAX2, actor=OWNER, read=1)
        again = h.approve(
            COUNT, MAX5, actor=OWNER, read=1, seen=revised.question.revision, effective=h.now - 3
        )
        self.assertIs(again.outcome, Outcome.APPROVED)
        self.assertEqual(some(again.decision).revision, 2)
        self.assertEqual(h.clear(repin(make_plan(COUNT), h), request()).gate, Gate.PROCEED)

    def test_writes_crossing_the_subjects_own_expiry_are_rejected_without_change(self) -> None:
        _, h = governed()
        approved(h, expires=4)
        h.advance(1)
        before = state(h)
        with self.assertRaisesRegex(ValueError, "advance the clock"):
            h.submit(statement(MAX2, "desk", Kind.OBSERVED))
        self.assertEqual(state(h), before)

    def test_limits_are_checked_before_any_change(self) -> None:
        _, h = governed(Limits(max_lifetime=5, max_backdate=2))
        approved(h)
        before = state(h)
        at = h.now + 1
        for options in ({"expires": at + 6}, {"effective": at - 3}, {"expires": at}):
            with self.assertRaises(ValueError):
                h.correct(COUNT, MAX2, actor=PEER, read=1, **options)  # ty: ignore[invalid-argument-type]
        self.assertEqual(state(h), before)


class GapTests(unittest.TestCase):
    """Each earlier gate alone lets through a plan that the governed history holds."""

    def test_decision_expiry_alone_misses_an_ambiguous_question(self) -> None:
        knowledge, h = governed()
        h.submit(statement(None))
        expiry = Decisions(knowledge)
        self.assertEqual(expiry.decide(make_plan(COUNT), request()).gate, Gate.PROCEED)
        self.assertEqual(h.decide(make_plan(COUNT), request()).gate, Gate.PAUSE)

    def test_clarification_alone_misses_an_expiry(self) -> None:
        knowledge, h = governed()
        clarify = Clarifications(Knowledge(SCOPE))
        clarify.grant(OWNER, COUNT)
        question = clarify.submit(statement(MAX3)).question
        assert question is not None
        clarify.approve(question.key, MAX3, actor=OWNER, read=0, seen=question.revision)
        approved(h, expires=3)
        h.advance(2)
        pinned = replace(make_plan(COUNT), constraints=(Constraint(COUNT, 1, Bound.MAX, 3),))
        self.assertEqual(clarify.decide(pinned, request()).gate, Gate.PROCEED)
        self.assertEqual(h.decide(pinned, request()).gate, Gate.REFUSE)
        self.assertIsNone(knowledge.decision(COUNT))


class InterfaceTests(unittest.TestCase):
    def test_mapping_preserves_gate_and_narrows_reasons(self) -> None:
        for reason, expected in (
            (Reason.DISPUTE, HoldReason.CONFLICT),
            (Reason.EXPIRED, HoldReason.REVIEW),
            (Reason.LEARNER, HoldReason.CONFLICT),
            (Reason.DIVERGED, HoldReason.STALE),
            (Reason.AMBIGUOUS, HoldReason.AMBIGUOUS),
        ):
            clearance = Clearance(
                Gate.PAUSE, "p", "d", 3, (COUNT,), (Hold(COUNT, "k", 2, reason),), ("a",)
            )
            decision = to_replay_decision(clearance)
            self.assertIs(decision.gate, Gate.PAUSE)
            self.assertEqual(decision.holds[0].reason, expected)
            self.assertEqual((decision.holds[0].question, decision.holds[0].revision), ("k", 2))
            self.assertEqual(decision.reverify, ("a",))

    def test_malformed_pins_and_second_history_are_refused_before_the_port(self) -> None:
        knowledge, h = governed()
        p = make_plan(COUNT)
        for pins in ((), (Constraint(COUNT, True, None, None),), (*p.constraints, *p.constraints)):
            bad = replace(p, constraints=pins)
            self.assertEqual(reasons(h.clear(bad, request())), {Reason.PIN})
            self.assertEqual(reaches_port(h, bad), (Gate.REFUSE, []))
        # a learner question in the frozen knowledge pauses
        for value in (3, 5):
            knowledge.hypothesize(
                Hypothesis(f"h:{value}", COUNT, Bound.MAX, value, "guide", HypothesisStatus.OPEN)
            )
        knowledge.reconcile(COUNT)
        self.assertIn(Reason.LEARNER, reasons(h.clear(p, request())))
        # a decision written to the frozen knowledge is a second history
        knowledge.journal.append(
            Claim(SCOPE, f"decision:{COUNT}", 1, COUNT, "max 3", Kind.APPROVED, "x", 99, 99),
            expected=0,
            authority=(SCOPE, COUNT),
        )
        diverged = h.clear(p, request())
        self.assertIs(diverged.gate, Gate.REFUSE)
        self.assertIn(Reason.DIVERGED, reasons(diverged))

    def test_records_are_plain_data(self) -> None:
        _, h = governed()
        asked = h.submit(statement(MAX3))
        answer = h.approve(COUNT, MAX3, actor=OWNER, read=0, seen=some(asked.question).revision)
        record = answer_record(answer)
        self.assertEqual(record["outcome"], "approved")
        self.assertEqual(record["decision"]["rule"], "max 3")  # ty: ignore[not-subscriptable]
        cleared = clearance_record(h.clear(repin(make_plan(COUNT), h), request()))
        self.assertEqual(cleared["gate"], "proceed")
        self.assertEqual(cleared["reverify"], [ASSERTION])


if __name__ == "__main__":
    unittest.main()
