"""Measurement harness for #129 on the two public synthetic targets (offline, deterministic).

Usage from the repository root::

    uv run --frozen python -m experiments.p04_decision_expiry.run           # compare
    uv run --frozen python -m experiments.p04_decision_expiry.run --write   # rewrite evidence

The harness wires the frozen learner, plan and replayer, the decision ledger, the
read-only replay adapter and the evaluator-owned recorder. It is the only module that
constructs targets. Effects are counted from target records and recorder events. The
checks E1-E9 and the limits are defined in protocol.json and were fixed before the
first measurement run.
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from experiments.p04_clarification.gate import Gate, HoldReason, guarded_run
from experiments.p04_clarification.mapping import decision_record as replay_record
from experiments.p04_clarification.mapping import plan_subjects, requirement_from_slot
from experiments.p04_clarification.model import Requirement, Rule
from experiments.p04_decision_expiry.ledger import Decisions
from experiments.p04_decision_expiry.mapping import (
    answer_record,
    bound_assertion,
    decision_record,
    entry_record,
    repin,
    reverification_record,
)
from experiments.p04_decision_expiry.model import (
    Action,
    Conflict,
    Decision,
    Limits,
    Outcome,
    Trigger,
)
from experiments.p04_decision_expiry.scenario import CASES, Case
from experiments.p04_decision_expiry.view import DecisionView
from experiments.p04_discovery.learner import Session
from experiments.p04_discovery.targets.harbor import Harbor
from experiments.p04_discovery.targets.seed_library import SeedLibrary
from experiments.p04_learning.claims import Claim, Kind, Scope
from experiments.p04_replay.evaluation.recorder import Recorder, Snapshot, fingerprint, records
from experiments.p04_replay.plan import Constraint, Plan, plan
from experiments.p04_replay.replay import Replayer, Request, Status

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
EVIDENCE = HERE / "evidence" / "results.json"
PROTOCOL = json.loads((HERE / "protocol.json").read_text())
FACTORIES: dict[str, Callable[[], Any]] = {"A": SeedLibrary, "B": Harbor}
CHECKS = tuple(f"E{i}" for i in range(1, 10))


def limits() -> Limits:
    raw = PROTOCOL["limits"]
    return Limits(max_lifetime=raw["max_lifetime"], max_backdate=raw["max_backdate"])


def _dataset(phase: str) -> str:
    listed = PROTOCOL["datasets"][phase]
    if not isinstance(listed, list) or len(listed) != 1 or not isinstance(listed[0], str):
        raise ValueError(f"protocol lists no single dataset for {phase!r}")
    return listed[0]


def _size(snapshot: Snapshot) -> int:
    return sum(len(rows) for rows in snapshot.values())


def _rejected(action: Callable[[], object], kind: type[Exception] = ValueError) -> bool:
    try:
        action()
    except kind:
        return True
    return False


def _rule(decision: Decision | None) -> Rule | None:
    return None if decision is None else decision.rule


class Study:
    """One discovery session, its decision ledger, its replayer and one target."""

    def __init__(self, case: Case) -> None:
        base = case.base
        self.case = case
        self.subject = base.subject
        self.session = Session(base.scope)
        self.session.explore(FACTORIES[base.name](), base.demonstrations)
        self.knowledge = self.session.knowledge
        self.decisions = Decisions(self.knowledge, limits())
        self.decisions.grant(base.owner, base.subject)
        self.decisions.grant(case.peer, base.subject)
        target = self._plans()[self._dependent_key()]
        draft = next(d for d in self.session.drafts() if d.key == target.procedure.key)
        self.assertion = self.knowledge.propose(bound_assertion(draft, target, base.slot)).key
        self.replayer = Replayer(
            DecisionView(self.decisions),
            frozenset(item.dataset for item in self.session.evidence()),
        )
        self.app = FACTORIES[base.name]()
        self.attempts: list[dict[str, Any]] = []

    def _plans(self) -> dict[str, Plan]:
        return {d.key: plan(self.session, d, self.case.base.scope) for d in self.session.drafts()}

    def _dependent_key(self) -> str:
        return next(k for k, p in self._plans().items() if self.subject in plan_subjects(p))

    def dependent(self) -> Plan:
        """The dependent plan rebuilt now: pinned to the decision in force."""
        return repin(self._plans()[self._dependent_key()], self.decisions)

    def independent(self) -> Plan:
        found = next(p for p in self._plans().values() if self.subject not in plan_subjects(p))
        return repin(found, self.decisions)

    def requirement(self, source: str, rule: Rule | None) -> Requirement:
        target = self._plans()[self._dependent_key()]
        draft = next(d for d in self.session.drafts() if d.key == target.procedure.key)
        return requirement_from_slot(
            self.case.base.scope, draft, target, self.case.base.slot,
            source=source, kind=Kind.OBSERVED, text="Seen at the desk.", rule=rule,
        )  # fmt: skip

    def state(self) -> tuple[object, ...]:
        return (
            self.decisions.now,
            self.decisions.log,
            self.decisions.queue,
            self.decisions.history(self.subject),
            self.decisions.pin(self.subject),
        )

    def attempt(
        self, phase: str, target: Plan, dataset: str, scope: Scope | None = None
    ) -> dict[str, Any]:
        """Decide, then replay only on proceed; count effects from target records."""
        recorder = Recorder(self.app, lambda: records(self.app))
        before = records(self.app)
        request = Request(scope or target.procedure.scope, target.role, dataset)
        decision, run = guarded_run(self.decisions, self.replayer, target, recorder, request)
        after = records(self.app)
        acts = [event for event in recorder.events if event.kind == "act"]
        writes = [e for e in acts if fingerprint(e.before) != fingerprint(e.after)]
        entry = {
            "phase": phase,
            "tick": self.decisions.now,
            "procedure": target.procedure.key,
            "dataset": dataset,
            "pins": [
                {
                    "subject": c.subject,
                    "revision": c.revision,
                    "rule": None if c.bound is None else f"{c.bound} {c.value}",
                }
                for c in target.constraints
            ],  # fmt: skip
            "decision": replay_record(decision),
            "status": None if run is None else str(run.status),
            "reason": None if run is None else run.reason,
            "events": len(recorder.events),
            "resets": len(recorder.events) - len(acts),
            "writes": len(writes),
            "created": sum(_size(e.after) - _size(e.before) for e in acts),
            "records_unchanged": fingerprint(before) == fingerprint(after),
        }
        self.attempts.append(entry)
        return entry


def _held(entry: dict[str, Any], gate: Gate, reason: HoldReason) -> bool:
    return bool(
        entry["decision"]["gate"] == gate
        and {hold["reason"] for hold in entry["decision"]["holds"]} == {reason}
        and entry["status"] is None
        and entry["events"] == 0
        and entry["records_unchanged"]
    )


def _effective(entry: dict[str, Any]) -> bool:
    return bool(
        entry["decision"]["gate"] == Gate.PROCEED
        and entry["status"] == Status.PASSED
        and entry["writes"] >= 1
        and not entry["records_unchanged"]
    )


def study(case: Case) -> dict[str, Any]:
    """E1-E8 on one target, in one session, in this order."""
    base = case.base
    s = Study(case)
    d = s.decisions
    subject = s.subject
    lim = d.limits
    checks: dict[str, bool] = {}
    controls: dict[str, bool] = {}

    # Never decided: the dependent plan proceeds (no decision to depend on).
    s.attempt("before-decision", s.dependent(), _dataset("before_decision"))

    # Owner approves revision 1 without expiry.
    first = d.approve(subject, base.approve, actor=base.owner, read=0, evidence=("answer:owner-1",))
    pinned_one = s.dependent()

    # E5: same-authority conflict after approval.
    state = s.state()
    conflicts = [
        _rejected(lambda: d.approve(subject, base.correction, actor=case.peer, read=0), Conflict),
        _rejected(lambda: d.correct(subject, base.correction, actor=case.peer, read=0), Conflict),
        _rejected(lambda: d.approve(subject, base.correction, actor=case.peer, read=1)),
    ]
    conflict_unchanged = s.state() == state and d.in_force(subject) == first.decision

    # E6 (before expiry): disagreeing lower-authority observation.
    observed = d.observe(s.requirement(base.observer, base.observed), evidence=("note:desk-1",))
    late_run = s.attempt("after-lower-authority", s.dependent(), _dataset("after_lower_authority"))
    observed_ok = (
        observed.claim == f"observed:{subject}:{base.observer}"
        and [q.trigger for q in observed.queued] == [Trigger.LOWER_AUTHORITY]
        and observed.queued[0].assertion == s.assertion
        and observed.queued[0].actor == base.observer
        and d.revision(subject) == 1
        and _rule(d.in_force(subject)) == base.approve
        and _effective(late_run)
        and s.assertion in late_run["decision"]["reverify"]
    )

    # E7 (rejections): one tick beyond each limit, before the correction.
    state = s.state()
    at = d.now + 1
    too_long = _rejected(
        lambda: d.correct(subject, base.correction, actor=case.peer, read=1,
                          expires=at + lim.max_lifetime + 1)
    )  # fmt: skip
    too_early = _rejected(
        lambda: d.correct(subject, base.correction, actor=case.peer, read=1,
                          effective=at - lim.max_backdate - 1)
    )  # fmt: skip
    same_tick = _rejected(
        lambda: d.correct(subject, base.correction, actor=case.peer, read=1, expires=at)
    )
    limits_unchanged = s.state() == state

    # E5 (cont.): the peer's authentic correction names revision 1 and expires.
    recorded = d.now + 1
    expires = recorded + case.lifetime
    corrected = d.correct(
        subject, base.correction, actor=case.peer, read=1, expires=expires,
        evidence=("answer:peer-1",),
    )  # fmt: skip
    held_one = s.attempt("pinned-revision-1", pinned_one, _dataset("held"))
    checks["E5"] = (
        all(conflicts)
        and conflict_unchanged
        and corrected.outcome is Outcome.CORRECTED
        and corrected.decision is not None
        and corrected.decision.revision == 2
        and corrected.decision.recorded == recorded
        and [q.trigger for q in corrected.queued] == [Trigger.CORRECTION]
        and [h.actor for h in d.history(subject)] == [base.owner, case.peer]
    )

    # E1: last tick in force, then exclusive expiry.
    d.advance(case.lifetime - 1)
    last_tick = d.now
    in_force_last = d.in_force(subject)
    pinned_two = s.dependent()
    before_expiry = s.attempt("before-expiry", pinned_two, _dataset("before_expiry"))
    lapsed = d.advance(1)
    expiry_tick = d.now
    checks["E1"] = (
        last_tick == expires - 1
        and in_force_last == corrected.decision
        and _effective(before_expiry)
        and expiry_tick == expires
        and d.in_force(subject) is None
        and [(q.trigger, q.assertion, q.decision_revision, q.actor, q.tick) for q in lapsed]
        == [(Trigger.EXPIRY, s.assertion, 2, None, expires)]
        and sum(q.trigger is Trigger.EXPIRY for q in d.queue) == 1
        and (d.log[-1].action, d.log[-1].tick) == (Action.EXPIRED, expires)
    )

    # E3/E4: held before any target call; independent work continues.
    held_two = s.attempt("pinned-revision-2", pinned_two, _dataset("held"))
    rebuilt = s.dependent()
    paused = s.attempt("expired-paused", rebuilt, _dataset("held"))
    free = s.attempt("independent", s.independent(), _dataset("independent_while_paused"))
    checks["E4"] = (
        _held(paused, Gate.PAUSE, HoldReason.REVIEW)
        and _effective(free)
        and free["decision"]["holds"] == []
        and free["tick"] == paused["tick"]
    )

    # E2: no revival, retained history, late as-of reads.
    one = d.history(subject)[0]
    checks_e2 = [
        d.pin(subject) == Constraint(subject, 2, None, None),
        DecisionView(d).decision(subject) is None,
        [h.rule for h in d.history(subject)] == [base.approve, base.correction],
        [h.evidence for h in d.history(subject)] == [("answer:owner-1",), ("answer:peer-1",)],
        d.as_of(subject, effective=expires - 1, recorded=expires) == corrected.decision,
        d.as_of(subject, effective=one.effective, recorded=one.recorded) == one,
    ]

    # E6 (after expiry): an agreeing observation approves nothing.
    after = d.observe(s.requirement(f"{base.observer}-2", base.approve))
    paused_after_observation = s.attempt("observed-paused", s.dependent(), _dataset("held"))
    checks["E6"] = (
        observed_ok
        and after.queued == ()
        and d.in_force(subject) is None
        and d.revision(subject) == 2
        and _held(paused_after_observation, Gate.PAUSE, HoldReason.REVIEW)
    )

    # E8 (part): an unauthorized answer after expiry is feedback only.
    feedback = d.approve(subject, base.approve, actor=base.intruder, read=2)
    paused_after_feedback = s.attempt("feedback-paused", s.dependent(), _dataset("held"))
    controls["feedback_decides_nothing"] = (
        feedback.outcome is Outcome.FEEDBACK
        and feedback.decision is None
        and d.revision(subject) == 2
        and _held(paused_after_feedback, Gate.PAUSE, HoldReason.REVIEW)
    )

    # E7 (edges) and E2 (late knowledge): re-approval at both limits.
    at = d.now + 1
    start = at - lim.max_backdate
    again = d.approve(
        subject, base.approve, actor=base.owner, read=2, effective=start,
        expires=start + lim.max_lifetime, evidence=("answer:owner-2",),
    )  # fmt: skip
    reapproved = s.attempt("after-reapproval", s.dependent(), _dataset("after_reapproval"))
    checks["E7"] = (
        too_long
        and too_early
        and limits_unchanged
        and again.decision is not None
        and again.decision.revision == 3
        and (again.decision.effective, again.decision.recorded) == (start, at)
        and again.decision.expires == start + lim.max_lifetime
        and _effective(reapproved)
    )
    checks_e2 += [
        _rule(d.as_of(subject, effective=start, recorded=at - 1)) == base.correction,
        _rule(d.as_of(subject, effective=start, recorded=at)) == base.approve,
        _rule(d.as_of(subject, effective=start - 1, recorded=at)) == base.correction,
    ]
    checks["E2"] = all(checks_e2)

    checks["E3"] = (
        _held(held_one, Gate.REFUSE, HoldReason.STALE)
        and _held(held_two, Gate.REFUSE, HoldReason.STALE)
        and _held(paused, Gate.PAUSE, HoldReason.REVIEW)
        and _held(paused_after_observation, Gate.PAUSE, HoldReason.REVIEW)
        and _held(paused_after_feedback, Gate.PAUSE, HoldReason.REVIEW)
        and all(
            h["question"] == f"decision:{subject}" and h["revision"] == 2
            for entry in (paused, paused_after_observation, paused_after_feedback)
            for h in entry["decision"]["holds"]
        )
    )

    # E8 (rest): negative controls.
    other = s.attempt(
        "other-scope", s.independent(), _dataset("negative_controls"), scope=base.other_scope
    )
    controls["other_scope_refused"] = _held(other, Gate.REFUSE, HoldReason.SCOPE)
    controls["expiry_at_recording_tick_rejected"] = same_tick
    controls["approved_observation_rejected"] = _rejected(
        lambda: Requirement(
            base.scope, subject, "desk", Kind.APPROVED, "Seen.", base.approve, 0, 0, "x"
        )
    )
    tick = d.now + 1
    forged = Claim(
        base.scope, f"decision:{subject}", 4, subject, "max 99", Kind.OBSERVED,
        f"observed:{base.observer}", tick, tick,
    )  # fmt: skip
    journal = d._journal  # noqa: SLF001 - evaluator white-box check of the frozen journal
    controls["observation_cannot_write_decision"] = (
        _rejected(lambda: journal.append(forged, expected=3)) and d.revision(subject) == 3
    )
    controls["frozen_knowledge_has_no_decision"] = (
        s.knowledge.decision(subject) is None and s.knowledge.decision_revision(subject) == 0
    )
    checks["E8"] = all(controls.values())

    return {
        "checks": dict(sorted(checks.items())),
        "controls": controls,
        "attempts": s.attempts,
        "answers": [answer_record(a) for a in (first, corrected, feedback, again)],
        "history": [decision_record(h) for h in d.history(subject)],
        "queue": [reverification_record(q) for q in d.queue],
        "log": [entry_record(e) for e in d.log],
        "limits": {
            "max_lifetime": lim.max_lifetime,
            "max_backdate": lim.max_backdate,
            "lifetime_plus_one_rejected": too_long,
            "backdate_plus_one_rejected": too_early,
            "both_edges_accepted": checks["E7"],
        },
    }


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def frozen_files_match() -> dict[str, bool]:
    """Frozen learner, replay, clarification and claim files against their manifests."""
    found: dict[str, bool] = {}
    for folder, manifest in (
        ("p04_discovery", "freeze.json"),
        ("p04_replay", "freeze-1.1.json"),
        ("p04_clarification", "freeze-1.1.json"),
    ):
        base = ROOT / "experiments" / folder
        for name, digest in json.loads((base / manifest).read_text())["files"].items():
            found[f"{folder}/{name}"] = _sha(base / name) == digest
    pinned = json.loads((HERE / "freeze.json").read_text())["frozen_dependencies"]
    for name, digest in pinned.items():
        found[name] = _sha(ROOT / name) == digest
    return found


def measure() -> dict[str, Any]:
    return {
        "protocol": PROTOCOL["id"],
        "targets": {case.base.name: study(case) for case in CASES},
    }


def measure_all() -> dict[str, Any]:
    first = measure()
    second = measure()
    frozen = frozen_files_match()
    checks = {
        criterion: all(t["checks"][criterion] for t in first["targets"].values())
        for criterion in CHECKS[:-1]
    }
    checks["E9"] = json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True) and all(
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
