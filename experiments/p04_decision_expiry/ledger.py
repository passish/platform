"""Versioned decision interface with exclusive expiry for #129 (application layer).

``Decisions`` records authorized, revision-checked approvals and corrections of one
numeric rule per subject. It writes them as approved claims to its own instance of the
unchanged ADR 0030 journal, with effective, recorded and optional expiry ticks. A
decision is in force for ``effective <= t < expires``. When the latest revision
expires, the journal omits the key, so no superseded revision revives. The clock moves
only through ``advance`` and through writes. Crossing an expiry queues the dependent
assertions for re-verification and adds an audit entry. Every check runs before any
mutation, including the clock.

The frozen ``Knowledge`` supplies scope, authority grants, assertions and learner
conflict questions. Decisions are never written to it: its reads use a fixed far
horizon, at which any expiring decision would already look expired.

``decide`` implements the #120 ``PreReplay`` interface unchanged. It is pure and reads
the decisions in force at the current tick.
"""

from __future__ import annotations

from experiments.p04_clarification.gate import Gate, Hold, HoldReason, ReplayDecision
from experiments.p04_clarification.mapping import format_rule, plan_subjects
from experiments.p04_clarification.model import Requirement, Rule, check_requirement, check_rule
from experiments.p04_decision_expiry.model import (
    Action,
    Answer,
    Conflict,
    Decision,
    Entry,
    Limits,
    Outcome,
    Retained,
    Reverification,
    Trigger,
)
from experiments.p04_discovery.knowledge import Bound, Knowledge
from experiments.p04_learning.claims import Claim, Journal, Kind, Scope
from experiments.p04_replay.plan import Constraint, Plan, SlotKind
from experiments.p04_replay.replay import Request

__all__ = ["Decisions"]


def _text(name: str, value: object) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a nonblank string")


def _tick(name: str, value: object) -> int:
    """Ticks and revisions are strict integers: ``True`` and ``1.0`` are rejected."""
    if type(value) is not int or value < 0:
        raise ValueError(f"{name} must be a non-negative integer")
    return value


def _evidence(evidence: object) -> None:
    if not isinstance(evidence, tuple) or not all(
        isinstance(item, str) and item.strip() for item in evidence
    ):
        raise ValueError("evidence must be a tuple of nonblank strings")


def _key(subject: str) -> str:
    return f"decision:{subject}"


def _numbers(plan: Plan) -> tuple[str, ...]:
    return tuple(sorted({s.field for s in plan.slots if s.kind is SlotKind.NUMBER}))


def _raw(value: object) -> object:
    """Widen a declared field to ``object`` so its runtime value is checked, not trusted."""
    return value


def _malformed(pin: object) -> bool:
    if not isinstance(pin, Constraint):
        return True
    subject, revision = _raw(pin.subject), _raw(pin.revision)
    bound, value = _raw(pin.bound), _raw(pin.value)
    if not isinstance(subject, str) or not subject:
        return True
    if type(revision) is not int or revision < 0:
        return True
    if bound is None and value is None:
        return False
    return not isinstance(bound, Bound) or type(value) is not int


def _pin_holds(plan: Plan) -> tuple[Hold, ...]:
    """Pins must be well typed and cover each numeric slot subject exactly once."""
    constraints = _raw(plan.constraints)
    if not isinstance(constraints, tuple):
        return (Hold("", "", 0, HoldReason.PIN),)
    holds = [Hold("", "", 0, HoldReason.PIN) for pin in constraints if _malformed(pin)]
    if holds:
        return tuple(holds)
    pinned = [pin.subject for pin in plan.constraints]
    expected = set(_numbers(plan))
    for subject in sorted(set(pinned) | expected):
        count = pinned.count(subject)
        if count != 1 or subject not in expected:
            holds.append(Hold(subject, _key(subject), count, HoldReason.PIN))
    return tuple(holds)


class Decisions:
    """Decisions, expiry, re-verification and audit for one knowledge scope."""

    __slots__ = (
        "_claims",
        "_decisions",
        "_journal",
        "_knowledge",
        "_log",
        "_now",
        "_queue",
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
        self._queue: list[Reverification] = []
        self._log: list[Entry] = []

    @property
    def scope(self) -> Scope:
        return self._knowledge.scope

    @property
    def now(self) -> int:
        return self._now

    # authority ------------------------------------------------------------
    def grant(self, actor: str, subject: str) -> None:
        """Grant decision authority for a subject (or ``*``) in the frozen knowledge."""
        self._knowledge.grant(actor, subject)

    # queries --------------------------------------------------------------
    def as_of(self, subject: str, *, effective: int, recorded: int) -> Decision | None:
        """The decision in force at ``effective`` as known at ``recorded``, if any."""
        _text("subject", subject)
        for claim in self._journal.view(
            self.scope, subject, effective=_tick("effective", effective),
            recorded=_tick("recorded", recorded),
        ):  # fmt: skip
            if claim.key == _key(subject):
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
        """The constraint a plan must carry now: revision read and the rule in force."""
        decided = self.in_force(subject)
        if decided is None:
            return Constraint(subject, self.revision(subject), None, None)
        return Constraint(subject, decided.revision, decided.rule.bound, decided.rule.value)

    @property
    def queue(self) -> tuple[Reverification, ...]:
        return tuple(self._queue)

    @property
    def log(self) -> tuple[Entry, ...]:
        return tuple(self._log)

    def _impact(self, subject: str) -> tuple[str, ...]:
        return tuple(a.key for a in self._knowledge.assertions() if subject in a.subjects)

    # time -----------------------------------------------------------------
    def advance(self, ticks: int) -> tuple[Reverification, ...]:
        """Let ``ticks`` pass; return the re-verifications queued by expiries crossed."""
        if type(ticks) is not int or ticks < 1:
            raise ValueError("ticks must be a positive integer")
        before = len(self._queue)
        self._move(self._now + ticks)
        return tuple(self._queue[before:])

    def _move(self, to: int) -> None:
        """Advance the clock; every latest revision with ``now < expires <= to`` lapses."""
        lapsed = sorted(
            (history[-1] for history in self._decisions.values()),
            key=lambda d: (d.expires or 0, d.subject),
        )
        for decision in lapsed:
            if decision.expires is None or not self._now < decision.expires <= to:
                continue
            key = _key(decision.subject)
            self._enqueue(
                decision.subject, Trigger.EXPIRY, key, decision.revision, None, (),
                decision.expires,
            )  # fmt: skip
            self._log.append(
                Entry(
                    decision.expires, Action.EXPIRED, None, decision.subject, key,
                    decision.revision, decision.revision, decision.effective,
                    decision.expires, (),
                )
            )  # fmt: skip
        self._now = to

    # decisions ------------------------------------------------------------
    def approve(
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
        """Approve a rule when none is in force (never decided, or expired)."""
        return self._answer(
            subject, rule, actor, read, effective, expires, evidence, correction=False
        )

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
        """Replace the decision in force; the rule or the expiry must change."""
        return self._answer(
            subject, rule, actor, read, effective, expires, evidence, correction=True
        )

    def _answer(
        self,
        subject: str,
        rule: Rule,
        actor: str,
        read: int,
        effective: int | None,
        expires: int | None,
        evidence: tuple[str, ...],
        *,
        correction: bool,
    ) -> Answer:
        _text("subject", subject)
        check_rule(rule)
        _text("actor", actor)
        _tick("read", read)
        _evidence(evidence)
        at = self._now + 1
        start = at if effective is None else _tick("effective", effective)
        if not at - self.limits.max_backdate <= start <= at:
            raise ValueError(
                f"effective must lie in [{at - self.limits.max_backdate}, {at}], got {start}"
            )
        if expires is not None:
            _tick("expires", expires)
            if expires <= at:
                raise ValueError(f"expires must be after the recording tick {at} (exclusive)")
            if expires - start > self.limits.max_lifetime:
                raise ValueError(f"lifetime {expires - start} exceeds {self.limits.max_lifetime}")
        if not self._knowledge.authorized(actor, subject):
            return self._feedback(subject, rule, actor, evidence, at)
        current = self.revision(subject)
        if read != current:
            raise Conflict(subject, read, current)
        decided = self.as_of(subject, effective=at, recorded=self._now)
        if correction:
            if decided is None:
                raise ValueError(f"no decision in force for {subject}; use approve()")
            if (decided.rule, decided.expires) == (rule, expires):
                raise ValueError("a correction must change the rule or the expiry")
        elif decided is not None:
            raise ValueError(f"a decision is in force for {subject}; use correct()")
        claim = Claim(
            self.scope, _key(subject), read + 1, subject, format_rule(rule), Kind.APPROVED,
            f"decision:{actor}", start, at, expires,
        )  # fmt: skip
        self._move(at)
        self._journal.append(claim, expected=read, authority=(self.scope, subject))
        decision = Decision(subject, claim.revision, rule, actor, start, at, expires, evidence)
        self._decisions.setdefault(subject, []).append(decision)
        trigger = Trigger.CORRECTION if correction else Trigger.DECISION
        queued = self._enqueue(subject, trigger, claim.key, claim.revision, actor, evidence, at)
        action = Action.CORRECTED if correction else Action.APPROVED
        self._entry(action, actor, claim, evidence)
        outcome = Outcome.CORRECTED if correction else Outcome.APPROVED
        return Answer(outcome, subject, claim.key, claim.revision, decision, queued)

    def _feedback(
        self, subject: str, rule: Rule, actor: str, evidence: tuple[str, ...], at: int
    ) -> Answer:
        """An answer without authority is kept as feedback and decides nothing."""
        claim = self._retain(f"feedback:{subject}:{actor}", subject, format_rule(rule),
                             Kind.OBSERVED, f"feedback:{actor}", at)  # fmt: skip
        if claim is not None:
            self._entry(Action.FEEDBACK, actor, claim, evidence)
        else:
            claim = self._claims[f"feedback:{subject}:{actor}"]
        return Answer(Outcome.FEEDBACK, subject, claim.key, claim.revision, None, ())

    # lower-authority statements ------------------------------------------
    def observe(self, requirement: Requirement, *, evidence: tuple[str, ...] = ()) -> Retained:
        """Retain an inferred or observed statement under its own key.

        It never writes the decision key. If it disagrees with the decision in force,
        the dependent assertions are queued for re-verification.
        """
        check_requirement(requirement)
        _evidence(evidence)
        if requirement.scope != self.scope:
            raise ValueError("requirement scope differs from the knowledge scope")
        subject = requirement.subject
        key = f"{requirement.kind}:{subject}:{requirement.source}"
        value = requirement.text if requirement.rule is None else format_rule(requirement.rule)
        claim = self._retain(key, subject, value, requirement.kind,
                             f"{requirement.kind}:{requirement.source}", self._now + 1)  # fmt: skip
        if claim is None:
            same = self._claims[key]
            return Retained(subject, key, same.revision, self.revision(subject), ())
        decided = self.in_force(subject)
        queued: tuple[Reverification, ...] = ()
        if decided is not None and requirement.rule != decided.rule:
            queued = self._enqueue(
                subject, Trigger.LOWER_AUTHORITY, key, claim.revision, requirement.source,
                evidence, claim.recorded,
            )  # fmt: skip
        self._entry(Action.RETAINED, requirement.source, claim, evidence)
        return Retained(subject, key, claim.revision, self.revision(subject), queued)

    def _retain(
        self, key: str, subject: str, value: str, kind: Kind, source: str, at: int
    ) -> Claim | None:
        """Append a non-approved revision when the value changed; ``None`` otherwise."""
        previous = self._claims.get(key)
        if previous is not None and previous.value == value:
            return None
        revision = 0 if previous is None else previous.revision
        claim = Claim(self.scope, key, revision + 1, subject, value, kind, source, at, at)
        self._move(at)
        self._journal.append(claim, expected=revision)
        self._claims[key] = claim
        return claim

    # re-verification and audit -------------------------------------------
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
                assertion=assertion,
                subject=subject,
                trigger=trigger,
                claim=claim,
                claim_revision=claim_revision,
                decision_revision=self.revision(subject),
                actor=actor,
                evidence=evidence,
                tick=tick,
            )
            for assertion in self._impact(subject)
        )
        self._queue.extend(queued)
        return queued

    def _entry(self, action: Action, actor: str, claim: Claim, evidence: tuple[str, ...]) -> None:
        self._log.append(
            Entry(
                tick=claim.recorded,
                action=action,
                actor=actor,
                subject=claim.subject,
                claim=claim.key,
                claim_revision=claim.revision,
                decision_revision=self.revision(claim.subject),
                effective=claim.effective,
                expires=claim.expires,
                evidence=evidence,
            )
        )

    # pre-replay decision --------------------------------------------------
    def decide(self, plan: Plan, request: Request) -> ReplayDecision:
        """Pure: refuse stale or malformed pins, pause on a lapsed decision or open
        learner conflict, and proceed otherwise. Reads the decisions in force now.

        Revision 1.1 checks every plan subject for a lapsed decision, not only the
        numeric pins: a text or choice subject that once had a decision and has none in
        force now pauses the plan. A subject never decided does not block. No numeric
        bound is applied to a text or choice value.
        """
        if not isinstance(plan, Plan) or not isinstance(request, Request):
            raise ValueError("decide needs a Plan and a Request")
        pins = _pin_holds(plan)
        if pins:
            return ReplayDecision(
                Gate.REFUSE, plan.procedure.key, plan.digest, _numbers(plan), pins, ()
            )
        subjects = plan_subjects(plan)
        if request.scope != self.scope or plan.procedure.scope != self.scope:
            hold = Hold("", "", 0, HoldReason.SCOPE)
            return ReplayDecision(
                Gate.REFUSE, plan.procedure.key, plan.digest, subjects, (hold,), ()
            )
        holds: list[Hold] = []
        for subject in subjects:
            learned = self._knowledge.open_for(subject)
            if learned is not None:
                holds.append(Hold(subject, learned.key, learned.revision, HoldReason.CONFLICT))
        for pinned in plan.constraints:
            current = self.pin(pinned.subject)
            if current != pinned:
                reason = HoldReason.STALE
            elif current.bound is None and current.revision > 0:
                reason = HoldReason.REVIEW  # the last decision lapsed; it awaits approval
            else:
                continue
            holds.append(Hold(pinned.subject, _key(pinned.subject), current.revision, reason))
        pinned_subjects = {pinned.subject for pinned in plan.constraints}
        for subject in subjects:  # 1.1: text and choice subjects carry no numeric pin
            if subject in pinned_subjects or self.revision(subject) == 0:
                continue
            if self.in_force(subject) is None:
                holds.append(
                    Hold(subject, _key(subject), self.revision(subject), HoldReason.REVIEW)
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
