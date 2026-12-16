"""Contract tests for #120 clarification and the pre-replay gate.

These use a hand-built plan and a generic port double only. The two synthetic
targets are exercised by the frozen measurement in
tests/test_p04_clarification_measurement.py.
"""

import unittest
from collections.abc import Mapping
from dataclasses import replace

from experiments.p04_clarification.gate import Gate, HoldReason, guarded_run
from experiments.p04_clarification.ledger import Clarifications
from experiments.p04_clarification.mapping import (
    decision_record,
    format_rule,
    parse_rule,
    plan_subjects,
    rule_from_constraint,
)
from experiments.p04_clarification.model import (
    Action,
    Outcome,
    QuestionKind,
    QuestionStatus,
    Requirement,
    Rule,
    Trigger,
)
from experiments.p04_clarification.regressions import PROBES, probe_all
from experiments.p04_discovery.knowledge import Bound, Hypothesis, HypothesisStatus, Knowledge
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


def make_plan(knowledge: Knowledge, field: str, key: str = "procedure:demo-0") -> Plan:
    procedure = Procedure(
        scope=knowledge.scope,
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
    constraints = (constraint(knowledge, field),) if number else ()
    return Plan(procedure, "member", "release-1", "sample", (slot,), constraints)


def requirement(
    rule: Rule | None,
    *,
    source: str = "guide",
    kind: Kind = Kind.INFERRED,
    scope: Scope = SCOPE,
    subject: str = COUNT,
) -> Requirement:
    return Requirement(scope, subject, source, kind, "Keep orders small.", rule, 0, 0, "count")


def ledger() -> tuple[Knowledge, Clarifications]:
    knowledge = Knowledge(SCOPE)
    clarifications = Clarifications(knowledge)
    clarifications.grant(OWNER, COUNT)
    return knowledge, clarifications


def request(dataset: str = "fresh-1", scope: Scope = SCOPE) -> Request:
    return Request(scope, "member", dataset)


def state(knowledge: Knowledge, clarifications: Clarifications) -> tuple[object, ...]:
    return (
        clarifications.log,
        clarifications.queue,
        clarifications.questions(),
        knowledge.alternatives(COUNT),
    )


class MappingTests(unittest.TestCase):
    def test_rule_round_trip_uses_the_frozen_claim_value(self) -> None:
        rule = Rule(Bound.MAX, 3)
        self.assertEqual(format_rule(rule), "max 3")
        self.assertEqual(parse_rule("max 3"), rule)
        self.assertEqual(parse_rule("min -1"), Rule(Bound.MIN, -1))

    def test_malformed_rules_are_rejected(self) -> None:
        for value in ("", "max", "max three", "upto 3", "max 3 4", "MAX 3"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_rule(value)
        with self.assertRaises(ValueError):
            Rule("max", 3)  # ty: ignore[invalid-argument-type]
        with self.assertRaises(ValueError):
            Rule(Bound.MAX, True)

    def test_constraint_maps_to_a_rule_or_none(self) -> None:
        self.assertIsNone(rule_from_constraint(Constraint(COUNT, 0, None, None)))
        self.assertEqual(
            rule_from_constraint(Constraint(COUNT, 1, Bound.MIN, 2)), Rule(Bound.MIN, 2)
        )

    def test_requirement_cannot_claim_approval_or_be_blank(self) -> None:
        with self.assertRaises(ValueError):
            requirement(None, kind=Kind.APPROVED)
        with self.assertRaises(ValueError):
            Requirement(SCOPE, COUNT, " ", Kind.INFERRED, "x", None, 0, 0, "count")
        with self.assertRaises(ValueError):
            Requirement(SCOPE, COUNT, "guide", Kind.INFERRED, "x", None, -1, 0, "count")

    def test_plan_subjects_ignore_rows_and_include_pins(self) -> None:
        knowledge, _ = ledger()
        plan = make_plan(knowledge, COUNT)
        self.assertEqual(plan_subjects(plan), (COUNT,))
        self.assertEqual(plan_subjects(make_plan(knowledge, NOTE)), (NOTE,))


class QuestionTests(unittest.TestCase):
    def test_vague_single_source_opens_an_ambiguous_question(self) -> None:
        knowledge, clarifications = ledger()
        submission = clarifications.submit(requirement(None), evidence=("doc-1",))
        question = submission.question
        assert question is not None
        self.assertEqual(question.kind, QuestionKind.AMBIGUOUS)
        self.assertEqual(question.sources, ("guide",))
        self.assertEqual(question.impact, (f"assertion:{COUNT}",))
        self.assertEqual(question.owner, OWNER)
        self.assertIsNone(knowledge.decision(COUNT))
        self.assertIsNone(knowledge.open_for(COUNT))  # the frozen learner saw no conflict
        self.assertEqual(clarifications.log[-1].action, Action.OPENED)
        self.assertEqual(clarifications.log[-1].evidence, ("doc-1",))

    def test_uncontested_rule_needs_review_and_two_rules_conflict(self) -> None:
        _, clarifications = ledger()
        first = clarifications.submit(requirement(Rule(Bound.MAX, 3))).question
        assert first is not None
        self.assertEqual(first.kind, QuestionKind.REVIEW)
        second = clarifications.submit(requirement(Rule(Bound.MAX, 5), source="other")).question
        assert second is not None
        self.assertEqual((second.revision, second.kind), (2, QuestionKind.CONFLICT))
        self.assertEqual(second.proposals, (Rule(Bound.MAX, 3), Rule(Bound.MAX, 5)))

    def test_resubmission_is_idempotent(self) -> None:
        knowledge, clarifications = ledger()
        clarifications.submit(requirement(None))
        before = state(knowledge, clarifications)
        again = clarifications.submit(requirement(None))
        self.assertEqual(state(knowledge, clarifications), before)
        assert again.question is not None
        self.assertEqual(again.question.revision, 1)

    def test_other_scope_requirement_is_rejected(self) -> None:
        _, clarifications = ledger()
        with self.assertRaises(ValueError):
            clarifications.submit(requirement(None, scope=OTHER))


class DecisionTests(unittest.TestCase):
    def test_unauthorized_answer_is_feedback_only(self) -> None:
        knowledge, clarifications = ledger()
        clarifications.submit(requirement(Rule(Bound.MAX, 3)))
        key = f"clarification:{COUNT}"
        answer = clarifications.approve(key, Rule(Bound.MAX, 3), actor="intruder", read=0, seen=1)
        self.assertEqual(answer.outcome, Outcome.FEEDBACK)
        self.assertIsNone(knowledge.decision(COUNT))
        self.assertEqual(clarifications.question(key).status, QuestionStatus.OPEN)
        self.assertEqual(clarifications.queue, ())

    def test_stale_question_or_decision_revision_changes_nothing(self) -> None:
        knowledge, clarifications = ledger()
        clarifications.submit(requirement(None))
        clarifications.submit(requirement(Rule(Bound.MAX, 3), source="other"))
        key = f"clarification:{COUNT}"
        before = state(knowledge, clarifications)
        for read, seen in ((0, 1), (1, 2), (-1, 2)):
            with self.subTest(read=read, seen=seen), self.assertRaises(ValueError):
                clarifications.approve(key, Rule(Bound.MAX, 3), actor=OWNER, read=read, seen=seen)
        self.assertEqual(state(knowledge, clarifications), before)

    def test_approval_then_correction_with_revision_checks(self) -> None:
        knowledge, clarifications = ledger()
        clarifications.submit(requirement(None))
        key = f"clarification:{COUNT}"
        approved = clarifications.approve(
            key, Rule(Bound.MAX, 3), actor=OWNER, read=0, seen=1, evidence=("call-1",)
        )
        self.assertEqual((approved.outcome, approved.decision_revision), (Outcome.APPROVED, 1))
        self.assertEqual(knowledge.decision(COUNT), (Bound.MAX, 3))
        (queued,) = approved.queued
        self.assertEqual(
            (queued.trigger, queued.actor, queued.evidence, queued.decision_revision),
            (Trigger.DECISION, OWNER, ("call-1",), 1),
        )
        with self.assertRaises(ValueError):
            clarifications.approve(key, Rule(Bound.MAX, 2), actor=OWNER, read=1, seen=2)
        before = state(knowledge, clarifications)
        with self.assertRaises(ValueError):
            clarifications.correct(COUNT, Rule(Bound.MAX, 2), actor=OWNER, read=0)
        with self.assertRaises(ValueError):
            clarifications.correct(COUNT, Rule(Bound.MAX, 3), actor=OWNER, read=1)
        self.assertEqual(state(knowledge, clarifications), before)
        corrected = clarifications.correct(COUNT, Rule(Bound.MAX, 2), actor=OWNER, read=1)
        self.assertEqual(corrected.decision_revision, 2)
        self.assertEqual(corrected.queued[0].trigger, Trigger.CORRECTION)
        self.assertEqual(knowledge.decision(COUNT), (Bound.MAX, 2))
        ticks = [entry.tick for entry in clarifications.log]
        self.assertEqual(ticks, sorted(ticks))

    def test_correction_needs_a_decision(self) -> None:
        _, clarifications = ledger()
        with self.assertRaises(ValueError):
            clarifications.correct(COUNT, Rule(Bound.MAX, 2), actor=OWNER, read=0)

    def test_lower_authority_source_is_retained_and_queues_without_revoking(self) -> None:
        knowledge, clarifications = ledger()
        clarifications.submit(requirement(None))
        clarifications.approve(
            f"clarification:{COUNT}", Rule(Bound.MAX, 3), actor=OWNER, read=0, seen=1
        )
        late = clarifications.submit(
            requirement(Rule(Bound.MAX, 4), source="desk", kind=Kind.OBSERVED),
            evidence=("note-1",),
        )
        self.assertIsNone(late.question)
        self.assertEqual(late.claim, f"observed:{COUNT}:desk")
        self.assertEqual(knowledge.decision(COUNT), (Bound.MAX, 3))
        self.assertEqual(knowledge.decision_revision(COUNT), 1)
        (queued,) = late.queued
        self.assertEqual(
            (queued.trigger, queued.actor, queued.evidence),
            (Trigger.LOWER_AUTHORITY, "desk", ("note-1",)),
        )
        keys = {claim.key for claim in knowledge.alternatives(COUNT)}
        self.assertIn(f"decision:{COUNT}", keys)
        self.assertIn(f"observed:{COUNT}:desk", keys)
        agreeing = clarifications.submit(
            requirement(Rule(Bound.MAX, 3), source="desk-2", kind=Kind.OBSERVED)
        )
        self.assertEqual(agreeing.queued, ())
        self.assertEqual(clarifications.log[-1].action, Action.RETAINED)

    def test_observation_cannot_write_the_decision_key(self) -> None:
        knowledge, clarifications = ledger()
        clarifications.submit(requirement(None))
        clarifications.approve(
            f"clarification:{COUNT}", Rule(Bound.MAX, 3), actor=OWNER, read=0, seen=1
        )
        tick = knowledge.tick()
        forged = Claim(
            SCOPE, f"decision:{COUNT}", 2, COUNT, "max 9", Kind.OBSERVED, "x", tick, tick
        )
        with self.assertRaises(ValueError):
            knowledge.journal.append(forged, expected=1)

    def test_resolved_question_cannot_be_approved_again(self) -> None:
        _, clarifications = ledger()
        clarifications.submit(requirement(None))
        key = f"clarification:{COUNT}"
        clarifications.approve(key, Rule(Bound.MAX, 3), actor=OWNER, read=0, seen=1)
        with self.assertRaises(ValueError):
            clarifications.approve(key, Rule(Bound.MAX, 3), actor=OWNER, read=1, seen=2)


class GateTests(unittest.TestCase):
    def test_paused_plan_never_touches_the_port_and_independent_work_proceeds(self) -> None:
        knowledge, clarifications = ledger()
        clarifications.submit(requirement(None))
        dependent, independent = make_plan(knowledge, COUNT), make_plan(knowledge, NOTE, "p:1")
        replayer = Replayer(knowledge, frozenset({"sample"}))
        port = CountingPort()
        decision, run = guarded_run(clarifications, replayer, dependent, port, request())
        self.assertEqual((decision.gate, run, port.calls), (Gate.PAUSE, None, []))
        self.assertEqual(decision.holds[0].reason, HoldReason.AMBIGUOUS)
        self.assertEqual(replayer.runs, [])
        self.assertEqual(clarifications.decide(independent, request()).gate, Gate.PROCEED)
        with self.assertRaises(Touched):
            guarded_run(clarifications, replayer, independent, port, request())
        self.assertEqual(port.calls, ["profile", "reset:fresh-1"])

    def test_decide_is_pure(self) -> None:
        knowledge, clarifications = ledger()
        clarifications.submit(requirement(None))
        plan = make_plan(knowledge, COUNT)
        before = (state(knowledge, clarifications), knowledge.tick())
        first = clarifications.decide(plan, request())
        self.assertEqual(clarifications.decide(plan, request()), first)
        self.assertEqual(
            (state(knowledge, clarifications), knowledge.tick()), (before[0], before[1] + 1)
        )

    def test_stale_pin_and_scope_are_refused(self) -> None:
        knowledge, clarifications = ledger()
        clarifications.submit(requirement(None))
        old = make_plan(knowledge, COUNT)
        clarifications.approve(
            f"clarification:{COUNT}", Rule(Bound.MAX, 3), actor=OWNER, read=0, seen=1
        )
        stale = clarifications.decide(old, request())
        self.assertEqual(stale.gate, Gate.REFUSE)
        self.assertEqual(stale.holds[0].reason, HoldReason.STALE)
        fresh = clarifications.decide(make_plan(knowledge, COUNT), request())
        self.assertEqual((fresh.gate, fresh.reverify), (Gate.PROCEED, (f"assertion:{COUNT}",)))
        other = clarifications.decide(make_plan(knowledge, COUNT), request(scope=OTHER))
        self.assertEqual((other.gate, other.holds[0].reason), (Gate.REFUSE, HoldReason.SCOPE))
        self.assertEqual(decision_record(other)["gate"], "refuse")

    def test_frozen_conflict_question_pauses_and_absorbs_new_statements(self) -> None:
        knowledge, clarifications = ledger()
        for source, value in (("a", 3), ("b", 5)):
            knowledge.hypothesize(
                Hypothesis(
                    f"hypothesis:{COUNT}:{source}",
                    COUNT,
                    Bound.MAX,
                    value,
                    source,
                    HypothesisStatus.OPEN,
                )
            )
        knowledge.reconcile(COUNT)
        decision = clarifications.decide(make_plan(knowledge, COUNT), request())
        self.assertEqual(
            (decision.gate, decision.holds[0].reason), (Gate.PAUSE, HoldReason.CONFLICT)
        )
        submission = clarifications.submit(requirement(None))
        self.assertIsNone(submission.question)
        self.assertEqual(clarifications.questions(), ())


class RevisionOneOneRegressionTests(unittest.TestCase):
    """Defects reproduced on p04-clarification-1; revision 1.1 must reject them."""

    def test_reported_non_integer_seen_is_rejected_without_change(self) -> None:
        for seen in (True, 1.0):
            with self.subTest(seen=seen):
                knowledge, clarifications = ledger()
                make_plan(knowledge, COUNT)
                question = clarifications.submit(requirement(None)).question
                assert question is not None
                before = state(knowledge, clarifications)
                with self.assertRaises(ValueError):
                    clarifications.approve(
                        question.key,
                        Rule(Bound.MAX, 3),
                        actor=OWNER,
                        read=0,
                        seen=seen,  # ty: ignore[invalid-argument-type]
                    )
                self.assertEqual(state(knowledge, clarifications), before)
                self.assertIsNone(knowledge.decision(COUNT))

    def test_reported_missing_pin_after_approval_is_refused_untouched(self) -> None:
        knowledge, clarifications = ledger()
        plan = make_plan(knowledge, COUNT)
        question = clarifications.submit(requirement(None)).question
        assert question is not None
        clarifications.approve(question.key, Rule(Bound.MAX, 3), actor=OWNER, read=0, seen=1)
        unpinned = replace(make_plan(knowledge, COUNT), constraints=())
        decision = clarifications.decide(unpinned, request())
        self.assertEqual(decision.gate, Gate.REFUSE)
        self.assertEqual({h.reason for h in decision.holds}, {HoldReason.PIN})
        replayer, port = Replayer(knowledge, frozenset({"sample"})), CountingPort()
        _, run = guarded_run(clarifications, replayer, unpinned, port, request())
        self.assertEqual((run, port.calls, replayer.runs), (None, [], []))
        self.assertEqual(clarifications.decide(plan, request()).gate, Gate.REFUSE)  # stale

    def test_text_kind_is_rejected_before_any_assertion_exists(self) -> None:
        knowledge, clarifications = ledger()
        before = (knowledge.assertions(), state(knowledge, clarifications))
        with self.assertRaises(ValueError):
            requirement(None, kind="inferred")  # ty: ignore[invalid-argument-type]
        self.assertEqual((knowledge.assertions(), state(knowledge, clarifications)), before)

    def test_every_probe_is_rejected_or_refused_without_interaction(self) -> None:
        results = probe_all()
        self.assertEqual(set(results), set(PROBES))
        control = results.pop("control-valid-pins")
        self.assertEqual(control["outcome"], "touched target")
        for name, found in results.items():
            with self.subTest(probe=name):
                self.assertTrue(
                    str(found["outcome"]).startswith("rejected")
                    or found["outcome"] == "accepted: refuse",
                    found,
                )
                self.assertEqual(found["port_calls"], 0)
                self.assertTrue(found["state_unchanged"])

    def test_valid_pins_at_revision_zero_still_proceed(self) -> None:
        knowledge, clarifications = ledger()
        decision = clarifications.decide(make_plan(knowledge, COUNT), request())
        self.assertEqual((decision.gate, decision.holds), (Gate.PROCEED, ()))


if __name__ == "__main__":
    unittest.main()
