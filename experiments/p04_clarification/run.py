"""Measurement harness for #120 on the two synthetic targets (offline, deterministic).

Usage from the repository root::

    uv run --frozen python -m experiments.p04_clarification.run           # compare
    uv run --frozen python -m experiments.p04_clarification.run --write   # rewrite evidence

The harness wires the frozen learner, the frozen plan and replayer, the clarification
ledger and the evaluator-owned recorder. It is the only module that constructs targets.
Effects are counted from target records and recorder events. Acceptance checks C1-C8
are defined in protocol.json and were fixed before the first measurement run.
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from experiments.p04_clarification.gate import Gate, HoldReason, guarded_run
from experiments.p04_clarification.ledger import Clarifications
from experiments.p04_clarification.mapping import (
    clarification_record,
    decision_record,
    entry_record,
    plan_subjects,
    requirement_from_slot,
    reverification_record,
)
from experiments.p04_clarification.model import (
    Outcome,
    QuestionKind,
    QuestionStatus,
    Requirement,
    Rule,
    Trigger,
)
from experiments.p04_clarification.scenario import HARBOR, SEED, Case
from experiments.p04_discovery.learner import Demonstration, Session
from experiments.p04_discovery.targets.harbor import Harbor
from experiments.p04_discovery.targets.seed_library import SeedLibrary
from experiments.p04_learning.claims import Claim, Kind, Scope
from experiments.p04_replay.evaluation.recorder import Recorder, Snapshot, fingerprint, records
from experiments.p04_replay.plan import Plan, plan
from experiments.p04_replay.replay import Replayer, Request, Status

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
EVIDENCE = HERE / "evidence" / "results.json"
PROTOCOL = "p04-clarification-1"
FACTORIES: dict[str, Callable[[], Any]] = {"A": SeedLibrary, "B": Harbor}
DATASETS = json.loads((HERE / "protocol.json").read_text())["datasets"]


def _dataset(phase: str) -> str:
    listed = DATASETS[phase]
    if not isinstance(listed, list) or len(listed) != 1 or not isinstance(listed[0], str):
        raise ValueError(f"protocol lists no single dataset for {phase!r}")
    return listed[0]


def _size(snapshot: Snapshot) -> int:
    return sum(len(rows) for rows in snapshot.values())


def _rejected(action: Callable[[], object]) -> bool:
    try:
        action()
    except ValueError:
        return True
    return False


class Study:
    """One discovery session, its ledger, its replayer and one target instance."""

    def __init__(self, case: Case, demonstrations: tuple[Demonstration, ...]) -> None:
        self.case = case
        self.session = Session(case.scope)
        self.session.explore(FACTORIES[case.name](), demonstrations)
        self.knowledge = self.session.knowledge
        self.ledger = Clarifications(self.knowledge)
        self.ledger.grant(case.owner, case.subject)
        self.replayer = Replayer(
            self.knowledge, frozenset(item.dataset for item in self.session.evidence())
        )
        self.app = FACTORIES[case.name]()
        self.attempts: list[dict[str, Any]] = []

    def plans(self) -> dict[str, Plan]:
        return {d.key: plan(self.session, d, self.case.scope) for d in self.session.drafts()}

    def dependent(self) -> Plan:
        return next(p for p in self.plans().values() if self.case.subject in plan_subjects(p))

    def independent(self) -> Plan:
        return next(p for p in self.plans().values() if self.case.subject not in plan_subjects(p))

    def requirement(self, source: str, kind: Kind, text: str, rule: Rule | None) -> Requirement:
        target = self.dependent()
        draft = next(d for d in self.session.drafts() if d.key == target.procedure.key)
        return requirement_from_slot(
            self.case.scope, draft, target, self.case.slot,
            source=source, kind=kind, text=text, rule=rule,
        )  # fmt: skip

    def state(self) -> tuple[object, ...]:
        return (
            self.ledger.log,
            self.ledger.queue,
            self.ledger.questions(),
            self.knowledge.alternatives(self.case.subject),
        )

    def attempt(
        self, phase: str, target: Plan, dataset: str, scope: Scope | None = None
    ) -> dict[str, Any]:
        """Decide, then replay only on proceed; count effects from target records."""
        recorder = Recorder(self.app, lambda: records(self.app))
        before = records(self.app)
        request = Request(scope or target.procedure.scope, target.role, dataset)
        decision, run = guarded_run(self.ledger, self.replayer, target, recorder, request)
        after = records(self.app)
        acts = [event for event in recorder.events if event.kind == "act"]
        writes = [e for e in acts if fingerprint(e.before) != fingerprint(e.after)]
        created = sum(_size(e.after) - _size(e.before) for e in acts)
        entry = {
            "phase": phase,
            "procedure": target.procedure.key,
            "dataset": dataset,
            "decision": decision_record(decision),
            "status": None if run is None else str(run.status),
            "reason": None if run is None else run.reason,
            "events": len(recorder.events),
            "resets": len(recorder.events) - len(acts),
            "writes": len(writes),
            "created": created,
            "records_unchanged": fingerprint(before) == fingerprint(after),
        }
        self.attempts.append(entry)
        return entry


def _untouched(entry: dict[str, Any], gate: Gate) -> bool:
    return bool(
        entry["decision"]["gate"] == gate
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


def _reasons(entry: dict[str, Any]) -> set[str]:
    return {hold["reason"] for hold in entry["decision"]["holds"]}


def study_vague(case: Case) -> dict[str, Any]:
    """C1, C2, C4, C5, C6 and part of C7 on one target."""
    checks: dict[str, bool] = {}
    s = Study(case, case.demonstrations)
    assertion = f"assertion:{case.subject}"
    key = f"clarification:{case.subject}"

    # C1: vague single-source statement opens an ambiguous question.
    vague = s.requirement(case.source, Kind.INFERRED, case.vague, None)
    submitted = s.ledger.submit(vague, evidence=(f"statement:{case.source}",))
    question = submitted.question
    pinned = s.dependent().constraints
    checks["C1"] = (
        question is not None
        and question.kind is QuestionKind.AMBIGUOUS
        and question.sources == (case.source,)
        and question.claims == (submitted.claim,)
        and assertion in question.impact
        and s.knowledge.decision(case.subject) is None
        and s.knowledge.open_for(case.subject) is None
        and all(c.bound is None and c.revision == 0 for c in pinned)
    )

    # C2: scoped pause; independent work proceeds with a real effect.
    before_answer = s.dependent()
    paused = s.attempt("paused", before_answer, _dataset("after_approval"))
    free = s.attempt("independent", s.independent(), _dataset("independent_while_paused"))
    checks["C2"] = (
        _untouched(paused, Gate.PAUSE)
        and _reasons(paused) == {HoldReason.AMBIGUOUS}
        and _effective(free)
        and free["decision"]["holds"] == []
    )

    # C7 (part): duplicate submission, other scope.
    state = s.state()
    again = s.ledger.submit(vague, evidence=(f"statement:{case.source}",))
    duplicate = again.question == question and s.state() == state
    other = s.attempt(
        "other-scope", s.independent(), _dataset("negative_controls"), scope=case.other_scope
    )
    scope_refused = _untouched(other, Gate.REFUSE) and _reasons(other) == {HoldReason.SCOPE}

    # C4: stale answers rejected; authorized answer; stale plan refused; rebuilt passes.
    state = s.state()
    stale = [
        _rejected(lambda: s.ledger.approve(key, case.approve, actor=case.owner, read=0, seen=0)),
        _rejected(lambda: s.ledger.approve(key, case.approve, actor=case.owner, read=1, seen=1)),
    ]
    unchanged = s.state() == state
    approved = s.ledger.approve(
        key, case.approve, actor=case.owner, read=0, seen=1, evidence=("answer:owner-1",)
    )
    stale_plan = s.attempt("stale-after-approval", before_answer, _dataset("after_approval"))
    approved_run = s.attempt("after-approval", s.dependent(), _dataset("after_approval"))
    decision_queue = [q for q in s.ledger.queue if q.trigger is Trigger.DECISION]
    checks["C4"] = (
        all(stale)
        and unchanged
        and approved.outcome is Outcome.APPROVED
        and approved.decision_revision == 1
        and approved.question is not None
        and approved.question.status is QuestionStatus.RESOLVED
        and approved.question.decision == case.approve
        and len(decision_queue) == 1
        and decision_queue[0].assertion == assertion
        and decision_queue[0].actor == case.owner
        and decision_queue[0].evidence == ("answer:owner-1",)
        and decision_queue[0].tick > 0
        and _untouched(stale_plan, Gate.REFUSE)
        and _reasons(stale_plan) == {HoldReason.STALE}
        and _effective(approved_run)
    )

    # C5: correction revision checks.
    pinned_one = s.dependent()
    state = s.state()
    wrong = _rejected(
        lambda: s.ledger.correct(case.subject, case.correction, actor=case.owner, read=0)
    )
    same = _rejected(lambda: s.ledger.correct(case.subject, case.approve, actor=case.owner, read=1))
    unchanged = s.state() == state
    corrected = s.ledger.correct(
        case.subject, case.correction, actor=case.owner, read=1, evidence=("answer:owner-2",)
    )
    stale_one = s.attempt("stale-after-correction", pinned_one, _dataset("after_correction"))
    corrected_run = s.attempt("after-correction", s.dependent(), _dataset("after_correction"))
    checks["C5"] = (
        wrong
        and unchanged
        and corrected.outcome is Outcome.CORRECTED
        and corrected.decision_revision == 2
        and [q.trigger for q in corrected.queued] == [Trigger.CORRECTION]
        and corrected.queued[0].assertion == assertion
        and _untouched(stale_one, Gate.REFUSE)
        and _effective(corrected_run)
    )

    # C6: lower-authority observation retained, queues, decision stays in force.
    observed = s.ledger.submit(
        s.requirement(case.observer, Kind.OBSERVED, "Seen at the desk.", case.observed),
        evidence=(f"note:{case.observer}",),
    )
    late_run = s.attempt("after-lower-authority", s.dependent(), _dataset("after_lower_authority"))
    agreeing = s.ledger.submit(
        s.requirement(f"{case.observer}-2", Kind.OBSERVED, "Seen again.", case.agreeing)
    )
    keys = {c.key for c in s.knowledge.alternatives(case.subject)}
    checks["C6"] = (
        observed.question is None
        and observed.claim == f"observed:{case.subject}:{case.observer}"
        and observed.claim in keys
        and s.knowledge.decision_revision(case.subject) == 2
        and s.knowledge.decision(case.subject) == (case.correction.bound, case.correction.value)
        and [q.trigger for q in observed.queued] == [Trigger.LOWER_AUTHORITY]
        and observed.queued[0].actor == case.observer
        and _effective(late_run)
        and assertion in late_run["decision"]["reverify"]
        and agreeing.question is None
        and agreeing.queued == ()
    )

    # C7 (part): resolved question, forged decision write.
    resolved = _rejected(
        lambda: s.ledger.approve(key, case.approve, actor=case.owner, read=2, seen=2)
    )
    tick = s.knowledge.tick()
    forged = Claim(
        case.scope, f"decision:{case.subject}", 3, case.subject, "max 99",
        Kind.OBSERVED, f"observed:{case.observer}", tick, tick,
    )  # fmt: skip
    forged_rejected = _rejected(lambda: s.knowledge.journal.append(forged, expected=2))
    controls = {
        "duplicate_submission": duplicate,
        "other_scope_refused": scope_refused,
        "resolved_question_rejected": resolved,
        "same_rule_correction_rejected": same,
        "observation_cannot_write_decision": forged_rejected
        and s.knowledge.decision_revision(case.subject) == 2,
    }
    return {
        "checks": checks,
        "controls": controls,
        "attempts": s.attempts,
        "questions": [clarification_record(q) for q in s.ledger.history(key)],
        "queue": [reverification_record(q) for q in s.ledger.queue],
        "log": [entry_record(e) for e in s.ledger.log],
        "claims": sorted(c.key for c in s.knowledge.alternatives(case.subject)),
    }


def study_review(case: Case) -> dict[str, Any]:
    """C3: an uncontested rule waits for explicit authorized approval."""
    s = Study(case, case.demonstrations)
    key = f"clarification:{case.subject}"
    submitted = s.ledger.submit(
        s.requirement(case.source, Kind.INFERRED, "A stated rule.", case.review_rule)
    )
    paused = s.attempt("review-paused", s.dependent(), _dataset("review_after_approval"))
    feedback = s.ledger.approve(key, case.review_rule, actor=case.intruder, read=0, seen=1)
    free = s.attempt("review-independent", s.independent(), _dataset("independent_while_paused"))
    still = s.attempt("review-still-paused", s.dependent(), _dataset("review_after_approval"))
    approved = s.ledger.approve(key, case.review_rule, actor=case.owner, read=0, seen=1)
    run = s.attempt("review-approved", s.dependent(), _dataset("review_after_approval"))
    question = submitted.question
    check = (
        question is not None
        and question.kind is QuestionKind.REVIEW
        and question.proposals == (case.review_rule,)
        and _untouched(paused, Gate.PAUSE)
        and _reasons(paused) == {HoldReason.REVIEW}
        and feedback.outcome is Outcome.FEEDBACK
        and feedback.decision_revision == 0
        and _effective(free)
        and _untouched(still, Gate.PAUSE)
        and approved.outcome is Outcome.APPROVED
        and approved.decision_revision == 1
        and _effective(run)
    )
    return {
        "check": check,
        "attempts": s.attempts,
        "questions": [clarification_record(q) for q in s.ledger.history(key)],
        "log": [entry_record(e) for e in s.ledger.log],
    }


def study_conflict(case: Case) -> dict[str, Any]:
    """C7 (part): a frozen learner conflict question pauses its dependent plan."""
    s = Study(case, case.conflict.demonstrations)
    learned = s.knowledge.open_for(case.subject)
    paused = s.attempt("conflict-paused", s.dependent(), _dataset("conflict_after_answer"))
    extra = s.ledger.submit(s.requirement("late-guide", Kind.INFERRED, case.vague, None))
    explanation = next(
        h.key for h in s.knowledge.hypotheses(case.subject) if h.claim == case.conflict.approve
    )
    assert learned is not None
    s.knowledge.answer(learned.key, explanation, actor=case.owner, read=0)
    run = s.attempt("conflict-answered", s.dependent(), _dataset("conflict_after_answer"))
    check = (
        _untouched(paused, Gate.PAUSE)
        and _reasons(paused) == {HoldReason.CONFLICT}
        and extra.question is None
        and s.ledger.questions() == ()
        and _effective(run)
    )
    return {"check": check, "attempts": s.attempts}


def study_target(case: Case) -> dict[str, Any]:
    vague = study_vague(case)
    review = study_review(case)
    conflict = study_conflict(case)
    checks = dict(vague.pop("checks"))
    checks["C3"] = review.pop("check")
    checks["C7"] = all(vague["controls"].values()) and conflict.pop("check")
    return {
        "checks": dict(sorted(checks.items())),
        "vague": vague,
        "review": review,
        "conflict": conflict,
    }


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def frozen_files_match() -> dict[str, bool]:
    """Frozen learner, replay and claim files against their pinned manifests."""
    discovery = ROOT / "experiments" / "p04_discovery"
    replay = ROOT / "experiments" / "p04_replay"
    found: dict[str, bool] = {}
    for name, digest in json.loads((discovery / "freeze.json").read_text())["files"].items():
        found[f"p04_discovery/{name}"] = _sha(discovery / name) == digest
    for name, digest in json.loads((replay / "freeze-1.1.json").read_text())["files"].items():
        found[f"p04_replay/{name}"] = _sha(replay / name) == digest
    pinned = json.loads((HERE / "freeze.json").read_text())["frozen_dependencies"]
    for name, digest in pinned.items():
        found[name] = _sha(ROOT / name) == digest
    return found


def measure() -> dict[str, Any]:
    targets = {case.name: study_target(case) for case in (SEED, HARBOR)}
    return {
        "protocol": PROTOCOL,
        "targets": targets,
    }


def measure_all() -> dict[str, Any]:
    first = measure()
    second = measure()
    frozen = frozen_files_match()
    checks = {
        criterion: all(t["checks"][criterion] for t in first["targets"].values())
        for criterion in ("C1", "C2", "C3", "C4", "C5", "C6", "C7")
    }
    checks["C8"] = json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True) and all(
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
