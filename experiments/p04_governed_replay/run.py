"""Measurement harness for #134 on the two public synthetic targets (offline, deterministic).

Usage from the repository root::

    uv run --frozen python -m experiments.p04_governed_replay.run           # compare
    uv run --frozen python -m experiments.p04_governed_replay.run --write   # rewrite evidence

The harness is the only module that constructs targets. It wires the frozen learner,
planner, replayer and repair gate, the governed history, its read-only replay view,
the evaluator-owned recorder and a counting port double; for repair review and
promotion it adds the unchanged integrated pipeline and gate. Effects are counted
from target records, recorder events and port calls. Checks G1-G13 and the limits are
defined in protocol.json and were fixed before the first measurement run.
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from experiments.p04_clarification.gate import Gate, guarded_run
from experiments.p04_clarification.ledger import Clarifications
from experiments.p04_clarification.mapping import plan_subjects, requirement_from_slot
from experiments.p04_clarification.model import Requirement, Rule
from experiments.p04_decision_expiry.ledger import Decisions
from experiments.p04_decision_expiry.model import Conflict, Decision, Limits
from experiments.p04_discovery.knowledge import Knowledge
from experiments.p04_discovery.learner import Session
from experiments.p04_discovery.port import Application, Locator, Observation, Profile
from experiments.p04_governed_replay.history import GovernedDecisions
from experiments.p04_governed_replay.interface import Reason, to_replay_decision
from experiments.p04_governed_replay.mapping import (
    answer_record,
    clearance_record,
    decision_record,
    entry_record,
    question_record,
    repin,
    reverification_record,
)
from experiments.p04_governed_replay.model import (
    Action,
    Outcome,
    QuestionKind,
    QuestionStatus,
    Trigger,
)
from experiments.p04_governed_replay.scenario import CASES, Case
from experiments.p04_governed_replay.view import HistoryView
from experiments.p04_integration.attempts import AttemptBook
from experiments.p04_integration.gate import IntegratedGate, approve_admitted
from experiments.p04_integration.pipeline import Executed, Held, Pipeline
from experiments.p04_learning.claims import Claim, Kind, Scope
from experiments.p04_promotion.authority import Grants
from experiments.p04_promotion.evidence import Ledger, Verdict
from experiments.p04_promotion.gate import Approval, VerifiedGate, approve
from experiments.p04_replay.evaluation.recorder import Recorder, Snapshot, fingerprint, records
from experiments.p04_replay.plan import Plan, constraint, plan
from experiments.p04_replay.repair import Gate as RepairGate
from experiments.p04_replay.repair import Proposal, diagnose
from experiments.p04_replay.replay import Replayer, Request, Run, Status
from experiments.p04_replay.run import FACTORIES
from experiments.p04_resilient_replay.attempt import Outcome as AttemptOutcome
from experiments.p04_resilient_replay.resilient import ResilientReplayer

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
EVIDENCE = HERE / "evidence" / "results.json"
PROTOCOL = json.loads((HERE / "protocol.json").read_text())
CHECKS = tuple(f"G{i}" for i in range(1, 14))
REVIEWER = "reviewer-governed"
FROZEN_MANIFESTS = (
    ("p04_discovery", "freeze.json"),
    ("p04_replay", "freeze-1.1.json"),
    ("p04_clarification", "freeze-1.1.json"),
    ("p04_decision_expiry", "freeze-1.1.json"),
    ("p04_promotion", "freeze-1.1.json"),
    ("p04_resilient_replay", "freeze.json"),
)


def limits() -> Limits:
    raw = PROTOCOL["limits"]
    return Limits(max_lifetime=raw["max_lifetime"], max_backdate=raw["max_backdate"])


def _datasets(phase: str, count: int = 1) -> tuple[str, ...]:
    listed = PROTOCOL["datasets"][phase]
    if (
        not isinstance(listed, list)
        or len(listed) != count
        or not all(isinstance(d, str) for d in listed)
    ):
        raise ValueError(f"protocol lists no {count} datasets for {phase!r}")
    return tuple(str(d) for d in listed)


def _dataset(phase: str) -> str:
    return _datasets(phase)[0]


def _size(snapshot: Snapshot) -> int:
    return sum(len(rows) for rows in snapshot.values())


def _rejected(action: Callable[[], object], kind: type[Exception] = ValueError) -> bool:
    try:
        action()
    except kind:
        return True
    return False


def _refusal(action: Callable[[], object]) -> str | None:
    """The ``ValueError`` message of a refusal, or ``None`` when the action succeeded."""
    try:
        action()
    except ValueError as error:
        return str(error)
    return None


def _rule(decision: Decision | None) -> Rule | None:
    return None if decision is None else decision.rule


class Counting:
    """Port double around a target: counts profile, reset and act calls."""

    def __init__(self, app: Application) -> None:
        self.app = app
        self.calls: list[str] = []

    def profile(self) -> Profile:
        self.calls.append("profile")
        return self.app.profile()

    def reset(self, *, dataset: str, role: str) -> Observation:
        self.calls.append("reset")
        return self.app.reset(dataset=dataset, role=role)

    def act(self, locator: Locator, inputs: Mapping[str, str]) -> Observation:
        self.calls.append("act")
        return self.app.act(locator, inputs)


def _explore(case: Case) -> tuple[Session, GovernedDecisions]:
    base, release = case.expiry.base, case.release
    session = Session(base.scope)
    session.explore(FACTORIES[release.name](), base.demonstrations)
    history = GovernedDecisions(session.knowledge, limits())
    history.grant(base.owner, base.subject)
    history.grant(case.expiry.peer, base.subject)
    return session, history


def _requirement(
    case: Case, session: Session, source: str, kind: Kind, text: str, rule: Rule | None
) -> Requirement:
    base = case.expiry.base
    target = _dependent(case, session)
    draft = next(d for d in session.drafts() if d.key == target.procedure.key)
    return requirement_from_slot(
        base.scope, draft, target, base.slot, source=source, kind=kind, text=text, rule=rule
    )


def _plans(case: Case, session: Session) -> dict[str, Plan]:
    scope = case.expiry.base.scope
    return {d.key: plan(session, d, scope) for d in session.drafts()}


def _dependent(case: Case, session: Session) -> Plan:
    subject = case.expiry.base.subject
    return next(p for p in _plans(case, session).values() if subject in plan_subjects(p))


def _independent(case: Case, session: Session) -> Plan:
    subject = case.expiry.base.subject
    return next(p for p in _plans(case, session).values() if subject not in plan_subjects(p))


class Study:
    """One discovery session, its governed history, the frozen replayer and one target."""

    def __init__(self, case: Case) -> None:
        self.case = case
        self.base = case.expiry.base
        self.subject = self.base.subject
        self.session, self.history = _explore(case)
        self.knowledge = self.session.knowledge
        self.replayer = Replayer(
            HistoryView(self.history),
            frozenset(item.dataset for item in self.session.evidence()),
        )
        self.app = FACTORIES[case.release.name]()
        self.attempts: list[dict[str, Any]] = []

    def dependent(self) -> Plan:
        return repin(_dependent(self.case, self.session), self.history)

    def independent(self) -> Plan:
        return repin(_independent(self.case, self.session), self.history)

    def statement(self, source: str, kind: Kind, rule: Rule | None, text: str) -> Requirement:
        return _requirement(self.case, self.session, source, kind, text, rule)

    def state(self) -> tuple[object, ...]:
        h = self.history
        return (
            h.now, h.log, h.queue, h.history(self.subject), h.questions(self.subject),
            h.pin(self.subject),
        )  # fmt: skip

    def attempt(
        self, phase: str, target: Plan, dataset: str, scope: Scope | None = None
    ) -> dict[str, Any]:
        """Clear, then replay only on proceed; count effects from the target side."""
        counting = Counting(self.app)
        recorder = Recorder(counting, lambda: records(self.app))
        before = records(self.app)
        request = Request(scope or target.procedure.scope, target.role, dataset)
        clearance = self.history.clear(target, request)
        decision, run = guarded_run(self.history, self.replayer, target, recorder, request)
        after = records(self.app)
        acts = [event for event in recorder.events if event.kind == "act"]
        writes = [e for e in acts if fingerprint(e.before) != fingerprint(e.after)]
        view = constraint(HistoryView(self.history), self.subject)
        entry = {
            "phase": phase,
            "tick": self.history.now,
            "procedure": target.procedure.key,
            "dataset": dataset,
            "pins": [
                {
                    "subject": c.subject,
                    "revision": c.revision,
                    "rule": None if c.bound is None else f"{c.bound} {c.value}",
                }
                for c in target.constraints
            ],
            "clearance": clearance_record(clearance),
            "mapped": to_replay_decision(clearance) == decision,
            "view_consistent": view == self.history.pin(self.subject),
            "status": None if run is None else str(run.status),
            "reason": None if run is None else run.reason,
            "calls": len(counting.calls),
            "resets": counting.calls.count("reset"),
            "events": len(recorder.events),
            "writes": len(writes),
            "created": sum(_size(e.after) - _size(e.before) for e in acts),
            "records_unchanged": fingerprint(before) == fingerprint(after),
        }
        self.attempts.append(entry)
        return entry


def _held(entry: dict[str, Any], gate: Gate, reasons: set[Reason]) -> bool:
    return bool(
        entry["clearance"]["gate"] == gate
        and {hold["reason"] for hold in entry["clearance"]["holds"]} == reasons
        and entry["status"] is None
        and entry["calls"] == 0
        and entry["events"] == 0
        and entry["records_unchanged"]
        and entry["mapped"]
    )


def _effective(entry: dict[str, Any]) -> bool:
    return bool(
        entry["clearance"]["gate"] == Gate.PROCEED
        and entry["status"] == Status.PASSED
        and entry["writes"] >= 1
        and not entry["records_unchanged"]
        and entry["mapped"]
    )


def replay_study(case: Case) -> dict[str, Any]:
    """G1-G10 on one target, in one session, in this order."""
    base, peer = case.expiry.base, case.expiry.peer
    s = Study(case)
    h = s.history
    subject = s.subject
    lim = h.limits
    checks: dict[str, bool] = {}
    controls: dict[str, bool] = {}
    gaps: dict[str, str] = {}

    # Before any statement the subject has no question and no decision.
    s.attempt("before-statement", s.dependent(), _dataset("before_statement"))

    # G1: a vague statement opens a scoped ambiguous question.
    vague = h.submit(
        s.statement(base.source, Kind.INFERRED, None, base.vague), evidence=("guide:vague",)
    )
    ambiguous = s.attempt("ambiguous-paused", s.dependent(), _dataset("held"))
    free_ambiguous = s.attempt(
        "independent-ambiguous", s.independent(), _dataset("independent_while_ambiguous")
    )
    other = s.attempt(
        "other-scope", s.independent(), _dataset("negative_controls"), scope=base.other_scope
    )
    expiry_alone = Decisions(s.knowledge, limits())
    request_now = Request(base.scope, s.dependent().role, _dataset("held"))
    gaps["decision_expiry_alone_while_ambiguous"] = str(
        expiry_alone.decide(s.dependent(), request_now).gate
    )
    checks["G1"] = (
        vague.question is not None
        and (vague.question.revision, vague.question.kind) == (1, QuestionKind.AMBIGUOUS)
        and h.revision(subject) == 0
        and _held(ambiguous, Gate.PAUSE, {Reason.AMBIGUOUS})
        and _effective(free_ambiguous)
        and free_ambiguous["tick"] == ambiguous["tick"]
        and _held(other, Gate.REFUSE, {Reason.SCOPE})
    )

    # G2: review, stale answers, feedback and the owner's approval.
    pinned_zero = s.dependent()
    review = h.submit(
        s.statement(base.source, Kind.INFERRED, base.review_rule, base.vague),
        evidence=("guide:restated",),
    )
    state = s.state()
    stale = [
        _rejected(lambda: h.approve(subject, base.approve, actor=base.owner, read=0, seen=1)),
        _rejected(
            lambda: h.approve(subject, base.approve, actor=base.owner, read=1, seen=2), Conflict
        ),
    ]
    stale_unchanged = s.state() == state
    feedback = h.approve(subject, base.approve, actor=base.intruder, read=0, seen=2)
    after_feedback = s.attempt("feedback-paused", s.dependent(), _dataset("held"))
    first = h.approve(
        subject, base.approve, actor=base.owner, read=0, seen=2, evidence=("answer:owner-1",)
    )
    held_zero = s.attempt("pinned-revision-0", pinned_zero, _dataset("held"))
    approved = s.attempt("after-approval", s.dependent(), _dataset("after_approval"))
    checks["G2"] = (
        review.question is not None
        and (review.question.revision, review.question.kind) == (2, QuestionKind.REVIEW)
        and all(stale)
        and stale_unchanged
        and feedback.outcome is Outcome.FEEDBACK
        and feedback.claim == f"feedback:{subject}:{base.intruder}"
        and _held(after_feedback, Gate.PAUSE, {Reason.REVIEW})
        and first.outcome is Outcome.APPROVED
        and first.decision is not None
        and first.decision.revision == 1
        and first.question is not None
        and first.question.status is QuestionStatus.RESOLVED
        and [q.trigger for q in first.queued] == [Trigger.DECISION]
        and _held(held_zero, Gate.REFUSE, {Reason.STALE})
        and _effective(approved)
    )

    # G3: an equal-authority disagreement after approval.
    pinned_one = s.dependent()
    state = s.state()
    concurrent = _rejected(lambda: h.correct(subject, case.disputed, actor=peer, read=0), Conflict)
    concurrent_unchanged = s.state() == state
    disputed = h.dispute(subject, case.disputed, actor=peer, read=1, evidence=("answer:peer-0",))
    view = HistoryView(h)
    paused_dispute = s.attempt("dispute-paused", pinned_one, _dataset("held"))
    free_dispute = s.attempt(
        "independent-disputed", s.independent(), _dataset("independent_while_disputed")
    )
    checks["G3"] = (
        concurrent
        and concurrent_unchanged
        and disputed.outcome is Outcome.DISPUTED
        and disputed.claim == f"dispute:{subject}:{peer}"
        and disputed.question is not None
        and disputed.question.kind is QuestionKind.DISPUTE
        and [q.trigger for q in disputed.queued] == [Trigger.DISPUTE]
        and (h.log[-1].action, h.log[-1].actor, h.log[-1].evidence)
        == (Action.DISPUTED, peer, ("answer:peer-0",))
        and h.revision(subject) == 1
        and _rule(h.in_force(subject)) == base.approve
        and constraint(view, subject) == h.pin(subject) == pinned_one.constraints[0]
        and _held(paused_dispute, Gate.PAUSE, {Reason.DISPUTE})
        and _effective(free_dispute)
        and free_dispute["tick"] == paused_dispute["tick"]
    )

    # G4: confirmation keeps valid pins valid; a lower-authority change is retained.
    confirmed = h.approve(
        subject,
        base.approve,
        actor=base.owner,
        read=1,
        seen=disputed.question.revision if disputed.question else 0,
        evidence=("answer:owner-confirm",),
    )
    after_confirm = s.attempt("after-confirmation", pinned_one, _dataset("after_confirmation"))
    observed = h.submit(
        s.statement(base.observer, Kind.OBSERVED, base.observed, "Seen at the desk."),
        evidence=("note:desk-1",),
    )
    after_observed = s.attempt(
        "after-lower-authority", s.dependent(), _dataset("after_lower_authority")
    )
    checks["G4"] = (
        confirmed.outcome is Outcome.CONFIRMED
        and h.revision(subject) == 1
        and confirmed.question is not None
        and confirmed.question.status is QuestionStatus.RESOLVED
        and _effective(after_confirm)
        and observed.claim == f"observed:{subject}:{base.observer}"
        and [q.trigger for q in observed.queued] == [Trigger.LOWER_AUTHORITY]
        and observed.queued[0].actor == base.observer
        and observed.question is None
        and _rule(h.in_force(subject)) == base.approve
        and _effective(after_observed)
        and f"assertion:{subject}" in after_observed["clearance"]["reverify"]
    )

    # G8 (rejections): one tick beyond each limit, before the correction.
    state = s.state()
    at = h.now + 1
    too_long = _rejected(
        lambda: h.correct(
            subject, base.correction, actor=peer, read=1, expires=at + lim.max_lifetime + 1
        )
    )
    too_early = _rejected(
        lambda: h.correct(
            subject, base.correction, actor=peer, read=1, effective=at - lim.max_backdate - 1
        )
    )
    limits_unchanged = s.state() == state

    # G5: the peer's correction with an exclusive expiry.
    recorded = h.now + 1
    expires = recorded + case.expiry.lifetime
    corrected = h.correct(
        subject,
        base.correction,
        actor=peer,
        read=1,
        expires=expires,
        evidence=("answer:peer-1",),
    )
    held_one = s.attempt("pinned-revision-1", pinned_one, _dataset("held"))
    clarify = Clarifications(Knowledge(base.scope))  # G10 gap: #120 given the same answers
    clarify.grant(base.owner, subject)
    clarify.grant(peer, subject)
    asked = clarify.submit(s.statement(base.source, Kind.INFERRED, base.review_rule, base.vague))
    if asked.question is not None:
        clarify.approve(asked.question.key, base.approve, actor=base.owner, read=0, seen=1)
    clarify.correct(subject, base.correction, actor=peer, read=1)
    h.advance(case.expiry.lifetime - 1)
    last_tick = h.now
    in_force_last = h.in_force(subject)
    pinned_two = s.dependent()
    before_expiry = s.attempt("before-expiry", pinned_two, _dataset("before_expiry"))
    lapsed = h.advance(1)
    reopened = h.open_question(subject)
    held_two = s.attempt("pinned-revision-2", pinned_two, _dataset("held"))
    paused = s.attempt("expired-paused", s.dependent(), _dataset("held"))
    free = s.attempt("independent-expired", s.independent(), _dataset("independent_at_expiry"))
    gaps["clarification_alone_at_expiry"] = str(
        clarify.decide(pinned_two, Request(base.scope, pinned_two.role, _dataset("held"))).gate
    )
    one = h.history(subject)[0]
    checks["G5"] = (
        corrected.decision is not None
        and (corrected.decision.revision, corrected.decision.recorded) == (2, recorded)
        and _held(held_one, Gate.REFUSE, {Reason.STALE})
        and last_tick == expires - 1
        and in_force_last == corrected.decision
        and _effective(before_expiry)
        and h.now == expires
        and h.in_force(subject) is None
        and [(q.trigger, q.decision_revision, q.actor, q.tick) for q in lapsed]
        == [(Trigger.EXPIRY, 2, None, expires)]
        and sum(q.trigger is Trigger.EXPIRY for q in h.queue) == 1
        and any(e.action is Action.EXPIRED and e.tick == expires for e in h.log)
        and reopened is not None
        and reopened.kind is QuestionKind.EXPIRED
        and h.pin(subject).revision == 2
        and h.pin(subject).bound is None
        and HistoryView(h).decision(subject) is None
        and [d.actor for d in h.history(subject)] == [base.owner, peer]
        and [d.evidence for d in h.history(subject)] == [("answer:owner-1",), ("answer:peer-1",)]
        and h.as_of(subject, effective=expires - 1, recorded=expires) == corrected.decision
        and h.as_of(subject, effective=one.effective, recorded=one.recorded) == one
    )
    checks["G7"] = (
        _effective(free)
        and free["tick"] == paused["tick"]
        and _effective(free_ambiguous)
        and _effective(free_dispute)
    )

    # G8: late statements and answers, then the corrected re-approval.
    agreeing = h.submit(
        s.statement(f"{base.observer}-2", Kind.OBSERVED, base.agreeing, "Seen again.")
    )
    paused_observed = s.attempt("observed-paused", s.dependent(), _dataset("held"))
    revised = h.open_question(subject)
    late_feedback = h.approve(
        subject,
        base.approve,
        actor=base.intruder,
        read=2,
        seen=revised.revision if revised else 1,
    )
    paused_feedback = s.attempt("late-feedback-paused", s.dependent(), _dataset("held"))
    question = h.open_question(subject)
    at = h.now + 1
    start = at - lim.max_backdate
    again = h.approve(
        subject,
        base.approve,
        actor=base.owner,
        read=2,
        seen=question.revision if question else 0,
        effective=start,
        expires=start + lim.max_lifetime,
        evidence=("answer:owner-2",),
    )
    reapproved = s.attempt("after-reapproval", s.dependent(), _dataset("after_reapproval"))
    checks["G8"] = (
        agreeing.question is not None
        and agreeing.question.kind is QuestionKind.REVIEW
        and agreeing.queued == ()
        and _held(paused_observed, Gate.PAUSE, {Reason.REVIEW, Reason.EXPIRED})
        and late_feedback.outcome is Outcome.FEEDBACK
        and _held(paused_feedback, Gate.PAUSE, {Reason.REVIEW, Reason.EXPIRED})
        and too_long
        and too_early
        and limits_unchanged
        and again.outcome is Outcome.APPROVED
        and again.decision is not None
        and again.decision.revision == 3
        and again.decision.rule != base.correction
        and (again.decision.effective, again.decision.recorded) == (start, at)
        and again.decision.expires == start + lim.max_lifetime
        and h.open_question(subject) is None
        and _effective(reapproved)
        and _rule(h.as_of(subject, effective=start, recorded=at - 1)) == base.correction
        and _rule(h.as_of(subject, effective=start, recorded=at)) == base.approve
        and _rule(h.as_of(subject, effective=start - 1, recorded=at)) == base.correction
    )

    # G9: negative controls.
    controls["approve_without_question_rejected"] = _rejected(
        lambda: h.approve(subject, base.correction, actor=base.owner, read=3, seen=1)
    )
    controls["dispute_with_rule_in_force_rejected"] = _rejected(
        lambda: h.dispute(subject, base.approve, actor=peer, read=3)
    )
    controls["approved_observation_rejected"] = _rejected(
        lambda: Requirement(
            base.scope, subject, "desk", Kind.APPROVED, "Seen.", base.approve, 0, 0, "x"
        )
    )
    tick = h.now + 1
    forged = Claim(
        base.scope, f"decision:{subject}", 4, subject, "max 99", Kind.OBSERVED,
        f"observed:{base.observer}", tick, tick,
    )  # fmt: skip
    journal = h._journal  # noqa: SLF001 - evaluator white-box check of the frozen journal
    controls["observation_cannot_write_decision"] = (
        _rejected(lambda: journal.append(forged, expected=3)) and h.revision(subject) == 3
    )
    controls["frozen_knowledge_has_no_decision"] = (
        s.knowledge.decision(subject) is None and s.knowledge.decision_revision(subject) == 0
    )
    s.knowledge.journal.append(  # a second history, written last
        Claim(
            base.scope, f"decision:{subject}", 1, subject, "max 99", Kind.APPROVED,
            "second-history", 10**6, 10**6,
        ),
        expected=0,
        authority=(base.scope, subject),
    )  # fmt: skip
    diverged = s.attempt("diverged", s.dependent(), _dataset("held"))
    controls["second_history_refused"] = _held(diverged, Gate.REFUSE, {Reason.DIVERGED})
    checks["G9"] = all(controls.values())

    held = [a for a in s.attempts if a["clearance"]["gate"] != Gate.PROCEED]
    checks["G6"] = (
        len(held) == 11
        and all(a["calls"] == 0 and a["events"] == 0 and a["records_unchanged"] for a in held)
        and all(a["mapped"] and a["view_consistent"] for a in s.attempts)
        and _held(held_two, Gate.REFUSE, {Reason.STALE, Reason.EXPIRED})
        and _held(paused, Gate.PAUSE, {Reason.EXPIRED})
    )
    checks["G10"] = gaps == {
        "decision_expiry_alone_while_ambiguous": Gate.PROCEED,
        "clarification_alone_at_expiry": Gate.PROCEED,
    }

    return {
        "checks": dict(sorted(checks.items())),
        "controls": controls,
        "gaps": gaps,
        "attempts": s.attempts,
        "answers": [
            answer_record(a)
            for a in (feedback, first, disputed, confirmed, corrected, late_feedback, again)
        ],
        "questions": [question_record(q) for q in h.questions(subject)],
        "history": [decision_record(d) for d in h.history(subject)],
        "queue": [reverification_record(q) for q in h.queue],
        "log": [entry_record(e) for e in h.log],
        "limits": {
            "max_lifetime": lim.max_lifetime,
            "max_backdate": lim.max_backdate,
            "lifetime_plus_one_rejected": too_long,
            "backdate_plus_one_rejected": too_early,
        },
    }


class Release:
    """One session composed with the integrated pipeline and gate on the relabel release."""

    def __init__(self, case: Case) -> None:
        self.case = case
        self.base = case.expiry.base
        self.spec = case.release
        self.factory: Callable[..., Application] = FACTORIES[self.spec.name]
        self.session, self.history = _explore(case)
        view = HistoryView(self.history)
        self.replayer = Replayer(view, frozenset(i.dataset for i in self.session.evidence()))
        self.ledger, self.book, self.grants = Ledger(), AttemptBook(), Grants()
        self.frozen = RepairGate(view)
        self.verified = VerifiedGate(self.frozen, self.ledger, self.grants)
        self.gate = IntegratedGate(self.verified, self.book, self.history)
        layer = ResilientReplayer(self.replayer)
        self.pipeline = Pipeline(self.history, layer, self.ledger, self.book)

    def relabelled(self) -> Application:
        return self.factory(release=self.spec.relabel_release, labels=dict(self.spec.relabel))

    def approve_first(self, expires: int | None) -> None:
        base = self.base
        asked = self.history.submit(
            _requirement(self.case, self.session, base.source, Kind.INFERRED, base.vague,
                         base.review_rule)
        )  # fmt: skip
        seen = asked.question.revision if asked.question else 0
        self.history.approve(
            base.subject, base.approve, actor=base.owner, read=0, seen=seen, expires=expires
        )

    def execute(self, p: Plan, app: Application, dataset: str) -> Held | Executed:
        counting = app if isinstance(app, Counting) else None
        target = counting.app if counting else app
        request = Request(self.spec.scope, p.role, dataset)
        return self.pipeline.execute(p, app, request, read=lambda: records(target))

    def proposal(self) -> Proposal:
        """Original failures through the pipeline, then diagnose the dependent one."""
        failed = []
        for draft in self.session.drafts():
            p = repin(plan(self.session, draft, self.spec.scope), self.history)
            result = self.execute(p, self.relabelled(), _dataset("original_failure"))
            if (
                isinstance(result, Executed)
                and result.attempt.outcome is AttemptOutcome.INCONCLUSIVE
            ):
                failed.append((p, result.attempt.run))
        self.session.explore(self.relabelled())
        found = [diagnose(p, run, self.session) for p, run in failed]
        return next(
            f for f in found
            if isinstance(f, Proposal) and self.base.subject in plan_subjects(f.candidate)
        )  # fmt: skip

    def reproduce(self, proposal: Proposal) -> tuple[Run, ...]:
        runs = []
        for dataset in _datasets("reproductions", 2):
            result = self.execute(proposal.candidate, self.relabelled(), dataset)
            if not isinstance(result, Executed):
                raise AssertionError(f"reproduction held: {result}")
            runs.append(result.attempt.run)
        return tuple(runs)

    def frozen_approval(self, proposal: Proposal, runs: tuple[Run, ...]) -> Approval:
        self.grants.grant(self.spec.scope, proposal.candidate.procedure.key, REVIEWER)
        return approve(REVIEWER, proposal, proposal.plan.procedure, runs, self.ledger, self.grants)

    def admitted(self, proposal: Proposal, runs: tuple[Run, ...]) -> Approval:
        return approve_admitted(
            REVIEWER, proposal, proposal.plan.procedure, runs, book=self.book,
            ledger=self.ledger, grants=self.grants, clarifications=self.history,
        )  # fmt: skip

    def promote(self, proposal: Proposal, runs: tuple[Run, ...], approval: Approval) -> object:
        return self.gate.promote(
            proposal, current=proposal.plan.procedure, runs=runs, approval=approval
        )

    def state(self) -> tuple[object, ...]:
        return (
            self.ledger.seals(), len(self.book), frozenset(self.frozen.consumed),
            len(self.frozen.promotions), len(self.verified.promotions),
            len(self.gate.promotions), len(self.replayer.runs), self.history.now,
            self.history.log,
        )  # fmt: skip

    def alone(self, proposal: Proposal, runs: tuple[Run, ...], approval: Approval) -> bool:
        """Would #119 alone, reading the same replay view, promote? No state change."""
        throwaway = VerifiedGate(RepairGate(HistoryView(self.history)), self.ledger, self.grants)
        try:
            throwaway.promote(
                proposal, current=proposal.plan.procedure, runs=runs, approval=approval
            )
        except ValueError:
            return False
        return True

    def held(self, proposal: Proposal) -> dict[str, Any]:
        counting = Counting(self.relabelled())
        before = self.state()
        result = self.execute(proposal.candidate, counting, _dataset("promotion_held"))
        return {
            "held": isinstance(result, Held),
            "gate": str(result.decision.gate),
            "holds": [str(h.reason) for h in result.decision.holds],
            "calls": len(counting.calls),
            "unchanged": self.state() == before,
        }

    def refusals(
        self, proposal: Proposal, runs: tuple[Run, ...], approval: Approval
    ) -> dict[str, Any]:
        before = self.state()
        review = _refusal(lambda: self.admitted(proposal, runs))
        promotion = _refusal(lambda: self.promote(proposal, runs, approval))
        return {
            "review": review,
            "promotion": promotion,
            "unchanged": self.state() == before,
            "consumed": sorted(self.frozen.consumed),
            "alone_would_promote": self.alone(proposal, runs, approval),
        }


def dispute_promotion(case: Case) -> dict[str, Any]:
    base, peer = case.expiry.base, case.expiry.peer
    r = Release(case)
    r.approve_first(expires=None)
    proposal = r.proposal()
    runs = r.reproduce(proposal)
    frozen_approval = r.frozen_approval(proposal, runs)
    disputed = r.history.dispute(base.subject, case.disputed, actor=peer, read=1)
    held = r.held(proposal)
    refused = r.refusals(proposal, runs, frozen_approval)
    seen = disputed.question.revision if disputed.question else 0
    r.history.approve(base.subject, base.approve, actor=base.owner, read=1, seen=seen)
    approval = r.admitted(proposal, runs)
    promoted = r.promote(proposal, runs, approval)
    again = _refusal(lambda: r.promote(proposal, runs, approval))
    revision = proposal.plan.procedure.revision
    records = [r.book.get(run.id) for run in runs]
    result = {
        "held": held,
        "refused": refused,
        "promoted": len(r.gate.promotions) == 1 and promoted is r.gate.promotions[0],
        "revision": r.gate.promotions[0].promotion.promotion.procedure.revision,
        "original_kept": r.gate.promotions[0].failure == proposal.repair.failure,
        "reproductions": [
            {"outcome": str(x.outcome), "completion": str(x.completion), "verdict": str(x.verdict)}
            for x in records
        ],
        "again": again,
    }
    result["passed"] = bool(
        held
        == {"held": True, "gate": "pause", "holds": ["conflict"], "calls": 0, "unchanged": True}
        and refused["review"] is not None
        and "#120 now gives pause" in refused["review"]
        and refused["promotion"] is not None
        and "#120 now gives pause" in refused["promotion"]
        and refused["unchanged"]
        and refused["consumed"] == []
        and refused["alone_would_promote"]
        and result["promoted"]
        and result["revision"] == revision + 1
        and result["original_kept"]
        and all(x.verdict is Verdict.VERIFIED for x in records)
        and again is not None
        and "already used" in again
    )
    return result


def expiry_promotion(case: Case) -> dict[str, Any]:
    base = case.expiry.base
    r = Release(case)
    expires = r.history.now + 1 + case.expiry.lifetime
    r.approve_first(expires=expires)
    proposal = r.proposal()
    runs = r.reproduce(proposal)
    frozen_approval = r.frozen_approval(proposal, runs)
    r.history.advance(expires - r.history.now)
    held = r.held(proposal)
    refused = r.refusals(proposal, runs, frozen_approval)
    question = r.history.open_question(base.subject)
    r.history.approve(
        base.subject, base.correction, actor=base.owner, read=1,
        seen=question.revision if question else 0,
    )  # fmt: skip
    rebuilt = repin(proposal.candidate, r.history)
    replay = r.execute(rebuilt, r.relabelled(), _dataset("promotion_after_reapproval"))
    after = r.refusals(proposal, runs, frozen_approval)
    result = {
        "held": held,
        "refused": refused,
        "rebuilt": {
            "executed": isinstance(replay, Executed),
            "status": str(replay.attempt.run.status) if isinstance(replay, Executed) else None,
            "verdict": str(replay.evidence.verdict) if isinstance(replay, Executed) else None,
            "pins": [[s, v] for s, v in replay.attempt.run.decisions]
            if isinstance(replay, Executed)
            else [],
        },
        "after": after,
    }
    result["passed"] = bool(
        held["held"]
        and held["gate"] == "refuse"
        and set(held["holds"]) == {"review", "stale"}
        and held["calls"] == 0
        and held["unchanged"]
        and refused["review"] is not None
        and "#120 now gives refuse" in refused["review"]
        and refused["promotion"] is not None
        and "#120 now gives refuse" in refused["promotion"]
        and refused["unchanged"]
        and refused["consumed"] == []
        and r.history.revision(base.subject) == 2
        and result["rebuilt"]["executed"]
        and result["rebuilt"]["status"] == Status.PASSED
        and result["rebuilt"]["verdict"] == Verdict.VERIFIED
        and result["rebuilt"]["pins"] == [[base.subject, 2]]
        and after["review"] is not None
        and "#120 now gives refuse" in after["review"]
        and after["unchanged"]
        and after["consumed"] == []
    )
    return result


def study(case: Case) -> dict[str, Any]:
    result = replay_study(case)
    dispute = dispute_promotion(case)
    expiry = expiry_promotion(case)
    result["promotion"] = {"dispute": dispute, "expiry": expiry}
    result["checks"]["G11"] = dispute["passed"]
    result["checks"]["G12"] = expiry["passed"]
    result["checks"] = dict(sorted(result["checks"].items(), key=lambda kv: int(kv[0][1:])))
    return result


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def frozen_files_match() -> dict[str, bool]:
    """Every file pinned by the latest manifest of each composed experiment."""
    found: dict[str, bool] = {}
    for folder, manifest in FROZEN_MANIFESTS:
        base = ROOT / "experiments" / folder
        for name, digest in json.loads((base / manifest).read_text())["files"].items():
            found[f"{folder}/{name}"] = _sha(base / name) == digest
    pinned = json.loads((ROOT / "experiments/p04_decision_expiry/freeze.json").read_text())
    for name, digest in pinned["frozen_dependencies"].items():
        found[name] = _sha(ROOT / name) == digest
    return found


def measure() -> dict[str, Any]:
    return {"protocol": PROTOCOL["id"], "targets": {case.name: study(case) for case in CASES}}


def measure_all() -> dict[str, Any]:
    first = measure()
    second = measure()
    frozen = frozen_files_match()
    checks = {
        criterion: all(t["checks"][criterion] for t in first["targets"].values())
        for criterion in CHECKS[:-1]
    }
    checks["G13"] = json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True) and all(
        frozen.values()
    )
    return {**first, "frozen": frozen, "checks": checks}


def main(argv: list[str]) -> int:
    result = json.loads(json.dumps(measure_all()))
    if "--write" in argv:
        EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
        EVIDENCE.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
        print(f"wrote {EVIDENCE.relative_to(ROOT)}")
    else:
        recorded = json.loads(EVIDENCE.read_text())
        if recorded != result:
            print("measurement differs from recorded evidence")
            return 1
    print(json.dumps(result["checks"], sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
