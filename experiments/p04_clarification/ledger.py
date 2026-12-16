"""Clarification use cases for #120 around one frozen ``Knowledge`` (application layer).

Every source statement is kept as its own claim key in the ADR 0030 journal. A subject
without an approved decision gets a question even when only one source spoke: vague
text opens an ``ambiguous`` question and a single numeric rule opens a ``review``.
Only an actor granted authority for the subject approves. The decision goes to the
same ``decision:<subject>`` key the frozen learner and replay read, pinned to the
revision the actor read. A later source with lower authority is retained under its
own key, queues dependent assertions for re-verification and leaves the approved
decision in force. All checks run before any mutation.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from experiments.p04_clarification.gate import Gate, Hold, HoldReason, ReplayDecision
from experiments.p04_clarification.mapping import format_rule, plan_subjects
from experiments.p04_clarification.model import (
    Action,
    Approval,
    Clarification,
    Entry,
    Outcome,
    QuestionKind,
    QuestionStatus,
    Requirement,
    Reverification,
    Rule,
    Submission,
    Trigger,
    check_requirement,
    check_rule,
)
from experiments.p04_discovery.knowledge import Assertion, AssertionKind, Bound, Knowledge
from experiments.p04_learning.claims import Claim, Kind, Scope
from experiments.p04_replay.plan import Constraint, Plan, SlotKind, constraint
from experiments.p04_replay.replay import Request

__all__ = ["Clarifications"]

EVERY_SUBJECT = "*"
_KINDS = {
    QuestionKind.AMBIGUOUS: HoldReason.AMBIGUOUS,
    QuestionKind.REVIEW: HoldReason.REVIEW,
    QuestionKind.CONFLICT: HoldReason.CONFLICT,
}


@dataclass(frozen=True, slots=True)
class _Source:
    name: str
    claim: str
    rule: Rule | None


def _revision(name: str, value: object, *, minimum: int) -> None:
    """Revisions are strict integers: ``True`` and ``1.0`` equal ``1`` but are rejected."""
    if type(value) is not int or value < minimum:
        raise ValueError(f"{name} must be an integer of at least {minimum}")


def _actor(actor: object) -> None:
    if not isinstance(actor, str) or not actor.strip():
        raise ValueError("actor must be a nonblank string")


def _evidence(evidence: object) -> None:
    if not isinstance(evidence, tuple) or not all(
        isinstance(item, str) and item.strip() for item in evidence
    ):
        raise ValueError("evidence must be a tuple of nonblank strings")


def _numbers(plan: Plan) -> tuple[str, ...]:
    """Subjects of numeric slots: exactly the subjects #111 pins, revision 0 included."""
    return tuple(sorted({s.field for s in plan.slots if s.kind is SlotKind.NUMBER}))


def _raw(value: object) -> object:
    """Widen a declared field to ``object`` so its runtime value is checked, not trusted."""
    return value


def _malformed(pin: object) -> bool:
    if not isinstance(pin, Constraint):
        return True
    # Read fields as ``object``: a pin can carry any value despite its annotations.
    subject, revision = _raw(pin.subject), _raw(pin.revision)
    bound, value = _raw(pin.bound), _raw(pin.value)
    if not isinstance(subject, str) or not subject:
        return True
    if type(revision) is not int or revision < 0:
        return True
    if bound is None and value is None:
        return False  # unapproved; the stale check compares it with current knowledge
    return not isinstance(bound, Bound) or type(value) is not int


def _pin_holds(plan: Plan) -> tuple[Hold, ...]:
    """Pins must be well typed and cover each numeric slot subject exactly once."""
    constraints = _raw(plan.constraints)
    if not isinstance(constraints, tuple):
        return (Hold("", "", 0, HoldReason.PIN),)
    holds = [Hold("", "", 0, HoldReason.PIN) for pin in plan.constraints if _malformed(pin)]
    if holds:
        return tuple(holds)
    pinned = [pin.subject for pin in plan.constraints]
    expected = set(_numbers(plan))
    for subject in sorted(set(pinned) | expected):
        count = pinned.count(subject)
        if count != 1 or subject not in expected:
            holds.append(Hold(subject, f"decision:{subject}", count, HoldReason.PIN))
    return tuple(holds)


def _kind(sources: tuple[_Source, ...]) -> QuestionKind:
    if any(source.rule is None for source in sources):
        return QuestionKind.AMBIGUOUS
    if len({source.rule for source in sources}) > 1:
        return QuestionKind.CONFLICT
    return QuestionKind.REVIEW


class Clarifications:
    """Questions, decisions and re-verification for one knowledge scope."""

    __slots__ = ("_knowledge", "_log", "_owners", "_queue", "_questions", "_sources")

    def __init__(self, knowledge: Knowledge) -> None:
        if not isinstance(knowledge, Knowledge):
            raise ValueError("knowledge must be a Knowledge")
        self._knowledge = knowledge
        self._questions: dict[str, list[Clarification]] = {}
        self._sources: dict[str, tuple[_Source, ...]] = {}
        self._owners: dict[str, str] = {}
        self._queue: list[Reverification] = []
        self._log: list[Entry] = []

    @property
    def scope(self) -> Scope:
        return self._knowledge.scope

    # authority ------------------------------------------------------------
    def grant(self, actor: str, subject: str) -> None:
        """Grant decision authority in the frozen knowledge and name the owner."""
        self._knowledge.grant(actor, subject)
        self._owners.setdefault(subject, actor)

    def _owner(self, subject: str) -> str | None:
        return self._owners.get(subject) or self._owners.get(EVERY_SUBJECT)

    # queries --------------------------------------------------------------
    def question(self, key: str) -> Clarification:
        return self._questions[key][-1]

    def history(self, key: str) -> tuple[Clarification, ...]:
        return tuple(self._questions.get(key, ()))

    def questions(self, status: QuestionStatus | None = None) -> tuple[Clarification, ...]:
        return tuple(
            history[-1]
            for _, history in sorted(self._questions.items())
            if status is None or history[-1].status is status
        )

    def open_for(self, subject: str) -> Clarification | None:
        history = self._questions.get(f"clarification:{subject}", [])
        if history and history[-1].status is QuestionStatus.OPEN:
            return history[-1]
        return None

    @property
    def queue(self) -> tuple[Reverification, ...]:
        return tuple(self._queue)

    @property
    def log(self) -> tuple[Entry, ...]:
        return tuple(self._log)

    def _impact(self, subject: str) -> tuple[str, ...]:
        return tuple(a.key for a in self._knowledge.assertions() if subject in a.subjects)

    # submissions ----------------------------------------------------------
    def submit(self, requirement: Requirement, *, evidence: tuple[str, ...] = ()) -> Submission:
        """Retain a statement under its own key and open or revise its question."""
        check_requirement(requirement)
        _evidence(evidence)
        if requirement.scope != self.scope:
            raise ValueError("requirement scope differs from the knowledge scope")
        subject = requirement.subject
        key = f"{requirement.kind}:{subject}:{requirement.source}"
        value = requirement.text if requirement.rule is None else format_rule(requirement.rule)
        assertion = Assertion(  # built, and so validated, before any mutation
            key=f"assertion:{subject}",
            kind=AssertionKind.BOUND,
            description=f"{subject} enforces the approved rule",
            subjects=(subject,),
            demonstration=requirement.demonstration,
            expected=f"{requirement.step}|{requirement.name}",
        )
        claim = self._knowledge.claim(
            key=key,
            subject=subject,
            value=value,
            kind=requirement.kind,
            source=f"{requirement.kind}:{requirement.source}",
        )
        if all(a.key != assertion.key for a in self._knowledge.assertions()):
            self._knowledge.propose(assertion)
        if claim is None:  # same value already retained under this key
            revision = next(
                c.revision for c in self._knowledge.alternatives(subject) if c.key == key
            )
            return Submission(key, revision, self.open_for(subject), ())

        decided = self._knowledge.decision(subject)
        if decided is not None:
            queued: tuple[Reverification, ...] = ()
            if requirement.rule != Rule(*decided):
                queued = self._enqueue(
                    subject, Trigger.LOWER_AUTHORITY, claim, requirement.source, evidence
                )
            self._entry(Action.RETAINED, requirement.source, subject, None, claim, evidence)
            return Submission(key, claim.revision, None, queued)

        learned = self._knowledge.open_for(subject)
        if learned is not None:  # the frozen learner already holds a conflict question
            self._entry(Action.RETAINED, requirement.source, subject, learned.key, claim, evidence)
            return Submission(key, claim.revision, None, ())

        sources = (
            *(s for s in self._sources.get(subject, ()) if s.name != requirement.source),
            _Source(requirement.source, key, requirement.rule),
        )
        self._sources[subject] = sources
        question_key = f"clarification:{subject}"
        history = self._questions.setdefault(question_key, [])
        question = Clarification(
            key=question_key,
            revision=len(history) + 1,
            subject=subject,
            kind=_kind(sources),
            sources=tuple(s.name for s in sources),
            claims=tuple(s.claim for s in sources),
            proposals=tuple(dict.fromkeys(s.rule for s in sources if s.rule is not None)),
            impact=self._impact(subject),
            owner=self._owner(subject),
            status=QuestionStatus.OPEN,
            decision=None,
            tick=claim.recorded,
        )
        history.append(question)
        action = Action.OPENED if question.revision == 1 else Action.REVISED
        self._entry(action, requirement.source, subject, question_key, claim, evidence)
        return Submission(key, claim.revision, question, ())

    # decisions ------------------------------------------------------------
    def approve(
        self,
        key: str,
        rule: Rule,
        *,
        actor: str,
        read: int,
        seen: int,
        evidence: tuple[str, ...] = (),
    ) -> Approval:
        """Answer an open question. ``read`` is the decision revision the actor read and
        ``seen`` the question revision; either being stale rejects the answer."""
        check_rule(rule)
        _revision("seen", seen, minimum=1)
        _revision("read", read, minimum=0)
        _actor(actor)
        _evidence(evidence)
        if key not in self._questions:
            raise ValueError(f"unknown question {key!r}")
        current = self.question(key)
        if current.status is not QuestionStatus.OPEN:
            raise ValueError(f"{key} is resolved; use correct() with the current revision")
        if seen != current.revision:
            raise ValueError(
                f"stale question {key}: read revision {seen}, current {current.revision}"
            )
        subject = current.subject
        if not self._knowledge.authorized(actor, subject):
            return self._feedback(subject, rule, actor, evidence, current)
        claim = self._decide(subject, rule, actor, read)
        resolved = replace(
            current,
            revision=current.revision + 1,
            status=QuestionStatus.RESOLVED,
            decision=rule,
            impact=self._impact(subject),
            tick=claim.recorded,
        )
        self._questions[key].append(resolved)
        queued = self._enqueue(subject, Trigger.DECISION, claim, actor, evidence)
        self._entry(Action.APPROVED, actor, subject, key, claim, evidence)
        return Approval(
            Outcome.APPROVED, subject, claim.key, claim.revision, claim.revision, resolved, queued
        )

    def correct(
        self,
        subject: str,
        rule: Rule,
        *,
        actor: str,
        read: int,
        evidence: tuple[str, ...] = (),
    ) -> Approval:
        """Replace an approved decision with a new revision; ``read`` must be current."""
        check_rule(rule)
        _revision("read", read, minimum=0)
        _actor(actor)
        _evidence(evidence)
        if not isinstance(subject, str) or not subject.strip():
            raise ValueError("subject must be a nonblank string")
        decided = self._knowledge.decision(subject)
        if decided is None:
            raise ValueError(f"no approved decision for {subject} to correct")
        if not self._knowledge.authorized(actor, subject):
            return self._feedback(subject, rule, actor, evidence, None)
        if Rule(*decided) == rule:
            raise ValueError("a correction must change the approved rule")
        claim = self._decide(subject, rule, actor, read)
        queued = self._enqueue(subject, Trigger.CORRECTION, claim, actor, evidence)
        self._entry(Action.CORRECTED, actor, subject, None, claim, evidence)
        return Approval(
            Outcome.CORRECTED, subject, claim.key, claim.revision, claim.revision, None, queued
        )

    def _decide(self, subject: str, rule: Rule, actor: str, read: int) -> Claim:
        current = self._knowledge.decision_revision(subject)
        if read != current:
            raise ValueError(f"stale decision {subject}: read revision {read}, current {current}")
        tick = self._knowledge.tick()
        claim = Claim(
            self.scope,
            f"decision:{subject}",
            read + 1,
            subject,
            format_rule(rule),
            Kind.APPROVED,
            f"clarification:{actor}",
            tick,
            tick,
        )
        self._knowledge.journal.append(claim, expected=read, authority=(self.scope, subject))
        return claim

    def _feedback(
        self,
        subject: str,
        rule: Rule,
        actor: str,
        evidence: tuple[str, ...],
        question: Clarification | None,
    ) -> Approval:
        """An unauthorized answer is kept as feedback and decides nothing."""
        key = f"feedback:{subject}:{actor}"
        claim = self._knowledge.claim(
            key=key,
            subject=subject,
            value=format_rule(rule),
            kind=Kind.OBSERVED,
            source=f"feedback:{actor}",
        )
        if claim is None:
            claim = next(c for c in self._knowledge.alternatives(subject) if c.key == key)
        decision = self._knowledge.decision_revision(subject)
        self._entry(
            Action.FEEDBACK, actor, subject, question.key if question else None, claim, evidence
        )
        return Approval(Outcome.FEEDBACK, subject, key, claim.revision, decision, question, ())

    # re-verification and history -----------------------------------------
    def _enqueue(
        self,
        subject: str,
        trigger: Trigger,
        claim: Claim,
        actor: str,
        evidence: tuple[str, ...],
    ) -> tuple[Reverification, ...]:
        queued = tuple(
            Reverification(
                assertion=assertion,
                subject=subject,
                trigger=trigger,
                claim=claim.key,
                claim_revision=claim.revision,
                decision_revision=self._knowledge.decision_revision(subject),
                actor=actor,
                evidence=evidence,
                tick=claim.recorded,
            )
            for assertion in self._impact(subject)
        )
        self._queue.extend(queued)
        return queued

    def _entry(
        self,
        action: Action,
        actor: str,
        subject: str,
        question: str | None,
        claim: Claim,
        evidence: tuple[str, ...],
    ) -> None:
        self._log.append(
            Entry(
                tick=claim.recorded,
                action=action,
                actor=actor,
                subject=subject,
                question=question,
                claim=claim.key,
                claim_revision=claim.revision,
                decision_revision=self._knowledge.decision_revision(subject),
                evidence=evidence,
            )
        )

    # pre-replay decision --------------------------------------------------
    def decide(self, plan: Plan, request: Request) -> ReplayDecision:
        """Pure: pause only plans that depend on an open question; refuse stale pins."""
        if not isinstance(plan, Plan) or not isinstance(request, Request):
            raise ValueError("decide needs a Plan and a Request")
        pins = _pin_holds(plan)
        if pins:  # malformed pins: report slot subjects only and never compare them
            return ReplayDecision(
                Gate.REFUSE, plan.procedure.key, plan.digest, _numbers(plan), pins, ()
            )
        subjects = plan_subjects(plan)
        holds: list[Hold] = []
        if request.scope != self.scope or plan.procedure.scope != self.scope:
            holds.append(Hold("", "", 0, HoldReason.SCOPE))
            return ReplayDecision(
                Gate.REFUSE, plan.procedure.key, plan.digest, subjects, tuple(holds), ()
            )
        for subject in subjects:
            question = self.open_for(subject)
            if question is not None:
                holds.append(Hold(subject, question.key, question.revision, _KINDS[question.kind]))
            learned = self._knowledge.open_for(subject)
            if learned is not None:
                holds.append(Hold(subject, learned.key, learned.revision, HoldReason.CONFLICT))
        for pinned in plan.constraints:
            current = constraint(self._knowledge, pinned.subject)
            if current != pinned:
                holds.append(
                    Hold(
                        pinned.subject,
                        f"decision:{pinned.subject}",
                        current.revision,
                        HoldReason.STALE,
                    )
                )
        if any(hold.reason is HoldReason.STALE for hold in holds):
            gate = Gate.REFUSE
        else:
            gate = Gate.PAUSE if holds else Gate.PROCEED
        reverify = tuple(
            dict.fromkeys(item.assertion for item in self._queue if item.subject in subjects)
        )
        return ReplayDecision(
            gate, plan.procedure.key, plan.digest, subjects, tuple(holds), reverify
        )
