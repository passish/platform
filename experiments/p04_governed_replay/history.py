"""One authoritative decision history with questions and exclusive expiry (application).

``GovernedDecisions`` owns, for one knowledge scope, every statement, answer, dispute,
decision and question in its own instance of the unchanged ADR 0030 journal, on one
integer clock. The frozen ``Knowledge`` supplies scope, authority grants, assertions
and learner conflict questions only; a decision found there is a second history, and
``clear`` refuses dependent plans until it is removed.

Rules, combined from #120 and #129:

- A statement (``inferred`` or ``observed``) on a subject with no decision in force
  opens or revises ``question:<subject>``: ``ambiguous`` when any source is vague,
  ``conflict`` for differing rules and ``review`` for one rule. With a decision in
  force it is retained under its own key and, if it disagrees, queues re-verification.
- Only an actor granted the subject decides. Any other answer is kept as feedback.
- ``approve`` answers the open question; it names the question revision (``seen``) and
  the decision revision (``read``) it was based on. ``correct`` changes the decision in
  force when no question is open. ``dispute`` lets an equal-authority actor disagree
  with the decision in force without overriding it: the disagreement is kept under its
  own key and opens a ``dispute`` question that pauses dependent plans. An authorized
  answer either confirms the decision (no new revision, so valid pins stay valid) or
  writes a new revision.
- A decision is in force for ``effective <= t < expires``. When the latest revision
  lapses, no older revision revives, dependent assertions are queued, the log gets an
  ``expired`` entry and the subject's question opens (kind ``expired`` until someone
  speaks). Every check runs before any mutation, including the clock.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from experiments.p04_clarification.gate import Gate, ReplayDecision
from experiments.p04_clarification.mapping import format_rule, plan_subjects
from experiments.p04_clarification.model import Requirement, Rule, check_requirement, check_rule
from experiments.p04_decision_expiry.model import Conflict, Decision, Limits
from experiments.p04_discovery.knowledge import Assertion, AssertionKind, Bound, Knowledge
from experiments.p04_governed_replay.interface import (
    REFUSING,
    Clearance,
    Hold,
    Reason,
    to_replay_decision,
)
from experiments.p04_governed_replay.model import (
    Action,
    Answer,
    Entry,
    Outcome,
    Question,
    QuestionKind,
    QuestionStatus,
    Retained,
    Reverification,
    Trigger,
)
from experiments.p04_learning.claims import Claim, Journal, Kind, Scope
from experiments.p04_replay.plan import Constraint, Plan, SlotKind
from experiments.p04_replay.replay import Request

__all__ = ["GovernedDecisions"]

_KINDS: dict[QuestionKind, Reason] = {
    QuestionKind.AMBIGUOUS: Reason.AMBIGUOUS,
    QuestionKind.REVIEW: Reason.REVIEW,
    QuestionKind.CONFLICT: Reason.CONFLICT,
    QuestionKind.DISPUTE: Reason.DISPUTE,
    QuestionKind.EXPIRED: Reason.EXPIRED,
}


@dataclass(frozen=True, slots=True)
class _Source:
    name: str
    claim: str
    rule: Rule | None


def _text(name: str, value: object) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a nonblank string")


def _integer(name: str, value: object, *, minimum: int) -> int:
    """Ticks and revisions are strict integers: ``True`` and ``1.0`` are rejected."""
    if type(value) is not int or value < minimum:
        raise ValueError(f"{name} must be an integer of at least {minimum}")
    return value


def _evidence(evidence: object) -> None:
    if not isinstance(evidence, tuple) or not all(
        isinstance(item, str) and item.strip() for item in evidence
    ):
        raise ValueError("evidence must be a tuple of nonblank strings")


def _decision_key(subject: str) -> str:
    return f"decision:{subject}"


def _question_key(subject: str) -> str:
    return f"question:{subject}"


def _numbers(plan: Plan) -> tuple[str, ...]:
    """Subjects of numeric slots: exactly the subjects the frozen planner pins."""
    return tuple(sorted({s.field for s in plan.slots if s.kind is SlotKind.NUMBER}))


def _widen(value: object) -> object:
    """Read a declared field as ``object`` so its runtime value is checked, not trusted."""
    return value


def _pin_problem(pin: object) -> bool:
    if not isinstance(pin, Constraint):
        return True
    subject, revision = _widen(pin.subject), _widen(pin.revision)
    bound, value = _widen(pin.bound), _widen(pin.value)
    if not isinstance(subject, str) or not subject:
        return True
    if type(revision) is not int or revision < 0:
        return True
    if bound is None and value is None:
        return False
    return not isinstance(bound, Bound) or type(value) is not int


def _pin_holds(plan: Plan) -> tuple[Hold, ...]:
    """Pins must be well typed and name each numeric slot subject exactly once."""
    constraints = _widen(plan.constraints)
    if not isinstance(constraints, tuple):
        return (Hold("", "", 0, Reason.PIN),)
    broken = [Hold("", "", 0, Reason.PIN) for pin in constraints if _pin_problem(pin)]
    if broken:
        return tuple(broken)
    pinned = [pin.subject for pin in plan.constraints]
    expected = set(_numbers(plan))
    return tuple(
        Hold(subject, _decision_key(subject), pinned.count(subject), Reason.PIN)
        for subject in sorted(set(pinned) | expected)
        if pinned.count(subject) != 1 or subject not in expected
    )


def _kind(sources: tuple[_Source, ...], *, in_force: bool) -> QuestionKind:
    if in_force:
        return QuestionKind.DISPUTE  # only equal-authority disputes join while in force
    if any(source.rule is None for source in sources):
        return QuestionKind.AMBIGUOUS
    rules = {source.rule for source in sources}
    if len(rules) > 1:
        return QuestionKind.CONFLICT
    return QuestionKind.REVIEW if rules else QuestionKind.EXPIRED


class GovernedDecisions:
    """Questions, decisions, expiry, re-verification and audit for one scope."""

    __slots__ = (
        "_claims",
        "_decisions",
        "_journal",
        "_knowledge",
        "_log",
        "_now",
        "_questions",
        "_queue",
        "_sources",
        "limits",
    )

    def __init__(self, knowledge: Knowledge, limits: Limits | None = None) -> None:
        if not isinstance(knowledge, Knowledge):
            raise ValueError("knowledge must be a Knowledge")
        if limits is not None and not isinstance(limits, Limits):
            raise ValueError("limits must be Limits")
        self._knowledge = knowledge
        self.limits = limits or Limits()
        self._journal = Journal()
        self._now = 0
        self._decisions: dict[str, list[Decision]] = {}
        self._claims: dict[str, Claim] = {}
        self._questions: dict[str, list[Question]] = {}
        self._sources: dict[str, tuple[_Source, ...]] = {}
        self._queue: list[Reverification] = []
        self._log: list[Entry] = []

    @property
    def scope(self) -> Scope:
        return self._knowledge.scope

    @property
    def now(self) -> int:
        return self._now

    def grant(self, actor: str, subject: str) -> None:
        """Grant decision authority for a subject (or ``*``) in the frozen knowledge."""
        self._knowledge.grant(actor, subject)

    # decision queries ------------------------------------------------------
    def as_of(self, subject: str, *, effective: int, recorded: int) -> Decision | None:
        """The decision in force at ``effective`` as known at ``recorded``, if any."""
        _text("subject", subject)
        view = self._journal.view(
            self.scope,
            subject,
            effective=_integer("effective", effective, minimum=0),
            recorded=_integer("recorded", recorded, minimum=0),
        )
        for claim in view:
            if claim.key == _decision_key(subject):
                return self._decisions[subject][claim.revision - 1]
        return None

    def in_force(self, subject: str) -> Decision | None:
        return self.as_of(subject, effective=self._now, recorded=self._now)

    def revision(self, subject: str) -> int:
        """Latest recorded decision revision, expired or not; 0 when none."""
        return len(self._decisions.get(subject, ()))

    def history(self, subject: str) -> tuple[Decision, ...]:
        """Every recorded revision, superseded and expired ones included."""
        return tuple(self._decisions.get(subject, ()))

    def pin(self, subject: str) -> Constraint:
        """The constraint a plan must carry now: the revision read and the rule in force."""
        decided = self.in_force(subject)
        if decided is None:
            return Constraint(subject, self.revision(subject), None, None)
        return Constraint(subject, decided.revision, decided.rule.bound, decided.rule.value)

    # question and claim queries --------------------------------------------
    def question(self, subject: str) -> Question | None:
        """The latest revision of the subject's question, open or resolved."""
        history = self._questions.get(subject, [])
        return history[-1] if history else None

    def open_question(self, subject: str) -> Question | None:
        latest = self.question(subject)
        return latest if latest and latest.status is QuestionStatus.OPEN else None

    def questions(self, subject: str) -> tuple[Question, ...]:
        return tuple(self._questions.get(subject, ()))

    def statement(self, key: str) -> Claim:
        """The latest retained non-approved claim under ``key``."""
        return self._claims[key]

    @property
    def queue(self) -> tuple[Reverification, ...]:
        return tuple(self._queue)

    @property
    def log(self) -> tuple[Entry, ...]:
        return tuple(self._log)

    def _impact(self, subject: str) -> tuple[str, ...]:
        return tuple(a.key for a in self._knowledge.assertions() if subject in a.subjects)

    # time ------------------------------------------------------------------
    def advance(self, ticks: int) -> tuple[Reverification, ...]:
        """Let ``ticks`` pass; return the re-verifications queued by lapses crossed."""
        _integer("ticks", ticks, minimum=1)
        before = len(self._queue)
        self._move(self._now + ticks)
        return tuple(self._queue[before:])

    def _lapsing(self, to: int) -> list[Decision]:
        latest = (history[-1] for history in self._decisions.values())
        return sorted(
            (d for d in latest if d.expires is not None and self._now < d.expires <= to),
            key=lambda d: (d.expires, d.subject),
        )

    def _settled(self, subject: str, at: int) -> None:
        """A write on ``subject`` at ``at`` must not also cross that subject's expiry."""
        for decision in self._lapsing(at):
            if decision.subject == subject:
                raise ValueError(
                    f"{_decision_key(subject)} lapses at tick {decision.expires}; "
                    "advance the clock before writing"
                )

    def _move(self, to: int) -> None:
        for decision in self._lapsing(to):
            subject, tick = decision.subject, decision.expires
            assert tick is not None
            key = _decision_key(subject)
            self._enqueue(subject, Trigger.EXPIRY, key, decision.revision, None, (), tick)
            question = self._ask(subject, self._sources.get(subject, ()), tick, in_force=False)
            self._entry(Action.EXPIRED, None, subject, question, key, decision.revision, (), tick)
        self._now = to

    # lower-authority statements -------------------------------------------
    def submit(self, requirement: Requirement, *, evidence: tuple[str, ...] = ()) -> Retained:
        """Retain an inferred or observed statement under ``<kind>:<subject>:<source>``.

        With no decision in force it opens or revises the subject's question. With a
        decision in force it decides nothing and queues re-verification on
        disagreement. It never writes the decision key.
        """
        check_requirement(requirement)
        _evidence(evidence)
        if requirement.scope != self.scope:
            raise ValueError("requirement scope differs from the knowledge scope")
        subject = requirement.subject
        at = self._now + 1
        self._settled(subject, at)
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
        previous = self._claims.get(key)
        if previous is not None and previous.value == value:
            return Retained(
                subject, key, previous.revision, self.revision(subject),
                self.open_question(subject), (),
            )  # fmt: skip
        decided = self.as_of(subject, effective=at, recorded=self._now)
        source = f"{requirement.kind}:{requirement.source}"
        claim = self._retain(key, subject, value, requirement.kind, source, at)
        if all(a.key != assertion.key for a in self._knowledge.assertions()):
            self._knowledge.propose(assertion)
        learned = self._knowledge.open_for(subject)
        queued: tuple[Reverification, ...] = ()
        question: Question | None = self.open_question(subject)
        if decided is not None:
            if requirement.rule != decided.rule:
                queued = self._enqueue(
                    subject, Trigger.LOWER_AUTHORITY, key, claim.revision,
                    requirement.source, evidence, at,
                )  # fmt: skip
            self._entry(Action.RETAINED, requirement.source, subject, question, key,
                        claim.revision, evidence, at)  # fmt: skip
        elif learned is not None:  # the frozen learner holds this subject's question
            self._entry(Action.RETAINED, requirement.source, subject, None, key,
                        claim.revision, evidence, at)  # fmt: skip
        else:
            sources = (
                *(s for s in self._sources.get(subject, ()) if s.name != requirement.source),
                _Source(requirement.source, key, requirement.rule),
            )
            action = Action.OPENED if question is None else Action.REVISED
            question = self._ask(subject, sources, at, in_force=False)
            self._entry(action, requirement.source, subject, question, key, claim.revision,
                        evidence, at)  # fmt: skip
        return Retained(subject, key, claim.revision, self.revision(subject), question, queued)

    # authorized answers ----------------------------------------------------
    def approve(
        self,
        subject: str,
        rule: Rule,
        *,
        actor: str,
        read: int,
        seen: int,
        effective: int | None = None,
        expires: int | None = None,
        evidence: tuple[str, ...] = (),
    ) -> Answer:
        """Answer the subject's open question at revision ``seen``.

        With no decision in force this writes revision ``read + 1``. On a ``dispute``
        question, the same rule, expiry and start confirm the decision in force without
        a new revision; anything else writes a new revision.
        """
        at, start = self._validate(subject, rule, actor, read, effective, expires, evidence)
        _integer("seen", seen, minimum=1)
        if not self._knowledge.authorized(actor, subject):
            return self._feedback(subject, rule, actor, evidence, at)
        question = self.open_question(subject)
        if question is None:
            raise ValueError(f"no open question for {subject}; use correct()")
        if seen != question.revision:
            raise ValueError(
                f"stale question {question.key}: read revision {seen}, current {question.revision}"
            )
        self._current(subject, read)
        decided = self.as_of(subject, effective=at, recorded=self._now)
        if decided is not None and (decided.rule, decided.expires, decided.effective) == (
            rule, expires, start if effective is not None else decided.effective,
        ):  # fmt: skip
            self._move(at)
            resolved = self._resolve(subject, at)
            key = _decision_key(subject)
            self._entry(Action.CONFIRMED, actor, subject, resolved, key, decided.revision,
                        evidence, at)  # fmt: skip
            return Answer(Outcome.CONFIRMED, subject, key, decided.revision, decided, resolved, ())
        correction = decided is not None
        decision, queued = self._write(subject, rule, actor, read, start, expires, evidence, at,
                                       correction=correction)  # fmt: skip
        resolved = self._resolve(subject, at)
        action = Action.CORRECTED if correction else Action.APPROVED
        self._entry(action, actor, subject, resolved, _decision_key(subject), decision.revision,
                    evidence, at)  # fmt: skip
        outcome = Outcome.CORRECTED if correction else Outcome.APPROVED
        return Answer(outcome, subject, _decision_key(subject), decision.revision, decision,
                      resolved, queued)  # fmt: skip

    def correct(
        self,
        subject: str,
        rule: Rule,
        *,
        actor: str,
        read: int,
        effective: int | None = None,
        expires: int | None = None,
        evidence: tuple[str, ...] = (),
    ) -> Answer:
        """Replace the decision in force while no question is open."""
        at, start = self._validate(subject, rule, actor, read, effective, expires, evidence)
        if not self._knowledge.authorized(actor, subject):
            return self._feedback(subject, rule, actor, evidence, at)
        question = self.open_question(subject)
        if question is not None:
            raise ValueError(f"{question.key} is open; answer it with approve()")
        self._current(subject, read)
        decided = self.as_of(subject, effective=at, recorded=self._now)
        if decided is None:
            raise ValueError(f"no decision in force for {subject}")
        if (decided.rule, decided.expires) == (rule, expires):
            raise ValueError("a correction must change the rule or the expiry")
        decision, queued = self._write(subject, rule, actor, read, start, expires, evidence, at,
                                       correction=True)  # fmt: skip
        self._entry(Action.CORRECTED, actor, subject, None, _decision_key(subject),
                    decision.revision, evidence, at)  # fmt: skip
        return Answer(Outcome.CORRECTED, subject, _decision_key(subject), decision.revision,
                      decision, None, queued)  # fmt: skip

    def dispute(
        self,
        subject: str,
        rule: Rule,
        *,
        actor: str,
        read: int,
        evidence: tuple[str, ...] = (),
    ) -> Answer:
        """An equal-authority disagreement with the decision in force.

        It overrides nothing. It is kept under ``dispute:<subject>:<actor>``, queues
        re-verification and opens a ``dispute`` question until an authorized answer.
        """
        at, _ = self._validate(subject, rule, actor, read, None, None, evidence)
        if not self._knowledge.authorized(actor, subject):
            return self._feedback(subject, rule, actor, evidence, at)
        self._current(subject, read)
        decided = self.as_of(subject, effective=at, recorded=self._now)
        if decided is None:
            raise ValueError(f"no decision in force for {subject}; answer its question")
        if decided.actor == actor:
            raise ValueError("the deciding actor corrects instead of disputing")
        if decided.rule == rule:
            raise ValueError("a dispute must name a different rule")
        key = f"dispute:{subject}:{actor}"
        claim = self._retain(key, subject, format_rule(rule), Kind.OBSERVED,
                             f"dispute:{actor}", at)  # fmt: skip
        sources = (
            *(s for s in self._sources.get(subject, ()) if s.name != actor),
            _Source(actor, key, rule),
        )
        action = Action.DISPUTED
        question = self._ask(subject, sources, at, in_force=True)
        queued = self._enqueue(subject, Trigger.DISPUTE, key, claim.revision, actor, evidence, at)
        self._entry(action, actor, subject, question, key, claim.revision, evidence, at)
        return Answer(Outcome.DISPUTED, subject, key, claim.revision, None, question, queued)

    # internals -------------------------------------------------------------
    def _validate(
        self,
        subject: str,
        rule: Rule,
        actor: str,
        read: int,
        effective: int | None,
        expires: int | None,
        evidence: tuple[str, ...],
    ) -> tuple[int, int]:
        """Type, time and limit checks; returns the recording tick and the start."""
        _text("subject", subject)
        check_rule(rule)
        _text("actor", actor)
        _integer("read", read, minimum=0)
        _evidence(evidence)
        at = self._now + 1
        start = at if effective is None else _integer("effective", effective, minimum=0)
        if not at - self.limits.max_backdate <= start <= at:
            raise ValueError(
                f"effective must lie in [{at - self.limits.max_backdate}, {at}], got {start}"
            )
        if expires is not None:
            _integer("expires", expires, minimum=0)
            if expires <= at:
                raise ValueError(f"expires must be after the recording tick {at} (exclusive)")
            if expires - start > self.limits.max_lifetime:
                raise ValueError(f"lifetime {expires - start} exceeds {self.limits.max_lifetime}")
        self._settled(subject, at)
        return at, start

    def _current(self, subject: str, read: int) -> None:
        current = self.revision(subject)
        if read != current:
            raise Conflict(subject, read, current)

    def _write(
        self,
        subject: str,
        rule: Rule,
        actor: str,
        read: int,
        start: int,
        expires: int | None,
        evidence: tuple[str, ...],
        at: int,
        *,
        correction: bool,
    ) -> tuple[Decision, tuple[Reverification, ...]]:
        claim = Claim(
            self.scope, _decision_key(subject), read + 1, subject, format_rule(rule),
            Kind.APPROVED, f"decision:{actor}", start, at, expires,
        )  # fmt: skip
        self._move(at)
        self._journal.append(claim, expected=read, authority=(self.scope, subject))
        decision = Decision(subject, claim.revision, rule, actor, start, at, expires, evidence)
        self._decisions.setdefault(subject, []).append(decision)
        trigger = Trigger.CORRECTION if correction else Trigger.DECISION
        queued = self._enqueue(subject, trigger, claim.key, claim.revision, actor, evidence, at)
        return decision, queued

    def _feedback(
        self, subject: str, rule: Rule, actor: str, evidence: tuple[str, ...], at: int
    ) -> Answer:
        """An answer without authority is kept as feedback and decides nothing."""
        key = f"feedback:{subject}:{actor}"
        previous = self._claims.get(key)
        question = self.open_question(subject)
        if previous is not None and previous.value == format_rule(rule):
            return Answer(Outcome.FEEDBACK, subject, key, previous.revision, None, question, ())
        claim = self._retain(key, subject, format_rule(rule), Kind.OBSERVED,
                             f"feedback:{actor}", at)  # fmt: skip
        self._entry(Action.FEEDBACK, actor, subject, question, key, claim.revision, evidence, at)
        return Answer(Outcome.FEEDBACK, subject, key, claim.revision, None, question, ())

    def _retain(
        self, key: str, subject: str, value: str, kind: Kind, source: str, at: int
    ) -> Claim:
        previous = self._claims.get(key)
        revision = 0 if previous is None else previous.revision
        claim = Claim(self.scope, key, revision + 1, subject, value, kind, source, at, at)
        self._move(at)
        self._journal.append(claim, expected=revision)
        self._claims[key] = claim
        return claim

    def _ask(
        self, subject: str, sources: tuple[_Source, ...], tick: int, *, in_force: bool
    ) -> Question:
        """Append a question revision for the subject's current sources."""
        self._sources[subject] = sources
        history = self._questions.setdefault(subject, [])
        question = Question(
            key=_question_key(subject),
            revision=len(history) + 1,
            subject=subject,
            kind=_kind(sources, in_force=in_force),
            sources=tuple(s.name for s in sources),
            claims=tuple(s.claim for s in sources),
            proposals=tuple(dict.fromkeys(s.rule for s in sources if s.rule is not None)),
            impact=self._impact(subject),
            status=QuestionStatus.OPEN,
            decision=self.revision(subject),
            tick=tick,
        )
        history.append(question)
        return question

    def _resolve(self, subject: str, tick: int) -> Question:
        current = self._questions[subject][-1]
        resolved = replace(
            current,
            revision=current.revision + 1,
            status=QuestionStatus.RESOLVED,
            impact=self._impact(subject),
            decision=self.revision(subject),
            tick=tick,
        )
        self._questions[subject].append(resolved)
        self._sources[subject] = ()
        return resolved

    def _enqueue(
        self,
        subject: str,
        trigger: Trigger,
        claim: str,
        claim_revision: int,
        actor: str | None,
        evidence: tuple[str, ...],
        tick: int,
    ) -> tuple[Reverification, ...]:
        queued = tuple(
            Reverification(
                assertion,
                subject,
                trigger,
                claim,
                claim_revision,
                self.revision(subject),
                actor,
                evidence,
                tick,
            )  # fmt: skip
            for assertion in self._impact(subject)
        )
        self._queue.extend(queued)
        return queued

    def _entry(
        self,
        action: Action,
        actor: str | None,
        subject: str,
        question: Question | None,
        claim: str,
        claim_revision: int,
        evidence: tuple[str, ...],
        tick: int,
    ) -> None:
        self._log.append(
            Entry(
                tick=tick,
                action=action,
                actor=actor,
                subject=subject,
                question=None if question is None else question.key,
                question_revision=0 if question is None else question.revision,
                claim=claim,
                claim_revision=claim_revision,
                decision_revision=self.revision(subject),
                evidence=evidence,
            )
        )

    # pre-replay ------------------------------------------------------------
    def clear(self, plan: Plan, request: Request) -> Clearance:
        """Pure: every reason a plan cannot run now, read from this one history."""
        if not isinstance(plan, Plan) or not isinstance(request, Request):
            raise ValueError("clear needs a Plan and a Request")
        key, digest, now = plan.procedure.key, plan.digest, self._now
        pins = _pin_holds(plan)
        if pins:  # malformed pins: report slot subjects only and never compare them
            return Clearance(Gate.REFUSE, key, digest, now, _numbers(plan), pins, ())
        subjects = plan_subjects(plan)
        if request.scope != self.scope or plan.procedure.scope != self.scope:
            scope = (Hold("", "", 0, Reason.SCOPE),)
            return Clearance(Gate.REFUSE, key, digest, now, subjects, scope, ())
        holds: list[Hold] = []
        for subject in subjects:
            foreign = self._knowledge.decision_revision(subject)
            if foreign:
                holds.append(Hold(subject, _decision_key(subject), foreign, Reason.DIVERGED))
            learned = self._knowledge.open_for(subject)
            if learned is not None:
                holds.append(Hold(subject, learned.key, learned.revision, Reason.LEARNER))
            question = self.open_question(subject)
            if question is not None:
                holds.append(Hold(subject, question.key, question.revision, _KINDS[question.kind]))
            latest = self.revision(subject)
            if latest and self.in_force(subject) is None:
                holds.append(Hold(subject, _decision_key(subject), latest, Reason.EXPIRED))
        for pinned in plan.constraints:
            current = self.pin(pinned.subject)
            if current != pinned:
                holds.append(
                    Hold(pinned.subject, _decision_key(pinned.subject), current.revision,
                         Reason.STALE)
                )  # fmt: skip
        if any(hold.reason in REFUSING for hold in holds):
            gate = Gate.REFUSE
        else:
            gate = Gate.PAUSE if holds else Gate.PROCEED
        reverify = tuple(
            dict.fromkeys(item.assertion for item in self._queue if item.subject in subjects)
        )
        return Clearance(gate, key, digest, now, subjects, tuple(holds), reverify)

    def decide(self, plan: Plan, request: Request) -> ReplayDecision:
        """The #120 ``PreReplay`` view of ``clear``, through the explicit mapper."""
        return to_replay_decision(self.clear(plan, request))
