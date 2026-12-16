"""Measurement harness for #132 (offline, deterministic, public synthetic targets only).

Usage from the repository root::

    uv run --frozen python -m experiments.p04_refusals.run           # compare with evidence
    uv run --frozen python -m experiments.p04_refusals.run --write   # write evidence

Every study composes the frozen #120, #121 and #119 layers through the frozen
integration ``Pipeline`` and ``IntegratedGate`` and puts ``TypedRepairs`` in front.
The harness builds tampered components from the system's own diagnosis; the typed
entry point never sees which tamper was applied. Expected stages and reasons are read
from ``protocol.json`` only to score the result after each refusal is recorded.

The scenarios take any ``Target`` with a port factory and expectations, so the same
code runs on the generic contract double before freeze and on the two public targets
after it.
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from experiments.p04_clarification.ledger import Clarifications
from experiments.p04_discovery.learner import Session
from experiments.p04_discovery.port import Application
from experiments.p04_integration.attempts import AttemptBook
from experiments.p04_integration.gate import IntegratedGate
from experiments.p04_integration.pipeline import Executed, Pipeline
from experiments.p04_learning.claims import Scope
from experiments.p04_learning.procedures import Failure, Procedure, Repair, Step
from experiments.p04_promotion.authority import Grants
from experiments.p04_promotion.evidence import Ledger
from experiments.p04_promotion.gate import VerifiedGate
from experiments.p04_refusals.catalogue import Catalogue
from experiments.p04_refusals.entry import Admitted, Approved, Promoted, TypedRepairs
from experiments.p04_refusals.mapping import (
    refusal_to_document,
    submission_for,
    submission_to_document,
)
from experiments.p04_refusals.model import (
    PREREG3,
    Limits,
    Reason,
    Refusal,
    StepSpec,
    Submission,
    classify,
)
from experiments.p04_replay.evaluation.expectations import EXPECTATIONS, Expectation
from experiments.p04_replay.evaluation.recorder import records
from experiments.p04_replay.plan import Plan, digest, parse_locator, plan
from experiments.p04_replay.repair import Gate, Proposal, diagnose
from experiments.p04_replay.replay import Replayer, Request, Run
from experiments.p04_replay.scenario import Target
from experiments.p04_resilient_replay.attempt import InterventionKind
from experiments.p04_resilient_replay.hook import Decision, Hook
from experiments.p04_resilient_replay.hook import Verdict as HookVerdict
from experiments.p04_resilient_replay.resilient import ResilientReplayer

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PROTOCOL_FILE = HERE / "protocol.json"
EVIDENCE = HERE / "evidence" / "results.json"
REVIEWER = "reviewer-typed"
HELPER = "desk-helper"
FAILED_ON = "fresh-303"
MANIFESTS = {
    "experiments/p04_replay/freeze-1.1.json": "experiments/p04_replay",
    "experiments/p04_promotion/freeze-1.1.json": "experiments/p04_promotion",
    "experiments/p04_clarification/freeze-1.1.json": "experiments/p04_clarification",
    "experiments/p04_resilient_replay/freeze.json": "experiments/p04_resilient_replay",
}
ROOT_MANIFESTS = ("experiments/p04_acceptance_next/freeze-1.json",)

Factory = Callable[..., Application]
Outcome = Admitted | Approved | Promoted | Refusal


def protocol() -> dict[str, Any]:
    return json.loads(PROTOCOL_FILE.read_text())


@dataclass(frozen=True, slots=True)
class Setup:
    target: Target
    factory: Factory
    expectations: Mapping[str, Expectation] = field(default_factory=lambda: EXPECTATIONS)


class Bench:
    """One discovery session composed through the frozen integration, plus the desk."""

    def __init__(self, setup: Setup, limits: Limits) -> None:
        spec = setup.target
        self.setup, self.spec = setup, spec
        self.session = Session(spec.scope)
        self.session.explore(setup.factory(), spec.demonstrations)
        knowledge = self.session.knowledge
        knowledge.grant(spec.owner, spec.subject)
        question = knowledge.open_for(spec.subject)
        if question is None:
            raise RuntimeError("the frozen learner opened no question")
        chosen = next(h.key for h in knowledge.hypotheses(spec.subject) if h.claim == spec.approve)
        knowledge.answer(question.key, chosen, actor=spec.owner, read=0)
        self.clarifications = Clarifications(knowledge)
        seen = frozenset(item.dataset for item in self.session.evidence())
        self.replayer = Replayer(knowledge, seen)
        self.ledger, self.book, self.grants = Ledger(), AttemptBook(), Grants()
        verified = VerifiedGate(Gate(knowledge), self.ledger, self.grants)
        self.gate = IntegratedGate(verified, self.book, self.clarifications)
        self.pipeline = Pipeline(
            self.clarifications,
            ResilientReplayer(self.replayer),
            self.ledger,
            self.book,
            setup.expectations,
        )
        self.plans = [plan(self.session, d, spec.scope) for d in self.session.drafts()]
        self.catalogue = Catalogue()
        for p in self.plans:
            self.catalogue.register(p)
        self.desk = TypedRepairs(self.gate, self.session, self.catalogue, limits)
        self.observed: dict[str, dict[str, Any]] = {}

    # targets ---------------------------------------------------------------
    def relabelled(self) -> Application:
        return self.setup.factory(release=self.spec.relabel_release, labels=dict(self.spec.relabel))

    def run(self, p: Plan, dataset: str, hook: Hook | None = None) -> Run:
        app = self.relabelled()
        request = Request(self.spec.scope, p.role, dataset)
        result = self.pipeline.execute(p, app, request, read=lambda: records(app), hook=hook)
        if not isinstance(result, Executed):
            raise RuntimeError(f"{p.procedure.key} on {dataset} was held")
        return result.attempt.run

    def failure(self) -> tuple[Plan, Run]:
        """The first plan that fails as an automation failure on the relabel release."""
        for p in self.plans:
            run = self.run(p, FAILED_ON)
            if str(run.status) == "inconclusive":
                return p, run
        raise RuntimeError("no plan failed on the relabel release")

    def diagnosed(self, p: Plan, failed: Run) -> Proposal:
        self.session.explore(self.relabelled())
        proposal = diagnose(p, failed, self.session)
        if not isinstance(proposal, Proposal):
            raise RuntimeError(f"no proposal: {proposal}")
        return proposal

    def hook(self, candidate: Plan, verdict: HookVerdict) -> Hook:
        last = len(candidate.procedure.steps) - 1
        if verdict is HookVerdict.PAUSE:
            decision = Decision(HookVerdict.PAUSE, HELPER, "waiting for the desk")
        else:
            decision = Decision(
                HookVerdict.ALLOW, HELPER, "confirmed the submission", InterventionKind.APPROVED
            )
        return Hook(self.spec.scope, candidate.procedure.key, frozenset({last}), lambda _: decision)

    # observation -------------------------------------------------------------
    def state(self) -> tuple[object, ...]:
        return (*self.desk.state(), len(self.replayer.runs))

    def attempt(self, control: str, action: Callable[[], Outcome], candidate: str = "") -> Outcome:
        """Record one control; a refusal must leave every piece of state unchanged."""
        before = self.state()
        logged = len(self.desk.refusals)
        result = action()
        if isinstance(result, Refusal):
            self.observed[control] = {
                "stage": str(result.stage),
                "reason": str(result.reason),
                "unchanged": self.state() == before,
                "logged": len(self.desk.refusals) == logged + 1
                and self.desk.refusals[-1] is result,
                "bound": self.bound(result, candidate),
                "consistent": _consistent(result),
                "record": refusal_to_document(result),
            }
        else:
            self.observed[control] = {"accepted": type(result).__name__}
        return result

    def bound(self, refusal: Refusal, candidate: str) -> bool:
        """The refusal names the subject, revisions and seals the system holds now."""
        seals = self.ledger.seals()
        scope = Scope(refusal.tenant, refusal.product)
        current = self.catalogue.current(scope, refusal.procedure)
        return (
            current is not None
            and (refusal.current_revision, refusal.current_digest)
            == (current.procedure.revision, current.digest)
            and (not candidate or refusal.candidate == candidate)
            and refusal.failure[1] == seals.get(refusal.failure[0], "")
            and refusal.failure[1] != ""
            and all(seal == seals.get(run, "") for run, seal in refusal.evidence)
        )


def _consistent(refusal: Refusal) -> bool:
    """A reason comes from differences alone; only a delegated refusal carries a note."""
    if refusal.delegated is not None:
        return not refusal.differences and refusal.reason is Reason.UNCLASSIFIED
    return (
        bool(refusal.differences)
        and refusal.reason is classify(refusal.differences)
        and (not refusal.note)
    )


# tampering (harness only; the desk never sees which one was applied) --------------


def _passing(submission: Submission, failed: int) -> list[int]:
    return [i for i in range(len(submission.steps)) if i != failed]


def _with_steps(submission: Submission, steps: list[StepSpec]) -> Submission:
    return replace(submission, steps=tuple(steps))


def altered_assertion(submission: Submission, failed: int) -> Submission:
    index = _passing(submission, failed)[0]
    steps = list(submission.steps)
    steps[index] = replace(steps[index], assertion=steps[index].assertion + "|edited")
    return _with_steps(submission, steps)


def removed_step(submission: Submission, failed: int) -> Submission:
    index = _passing(submission, failed)[0]
    return _with_steps(submission, [s for i, s in enumerate(submission.steps) if i != index])


def reordered_steps(submission: Submission, failed: int) -> Submission:
    passing = _passing(submission, failed)
    steps = list(submission.steps)
    first, second = passing[0], passing[1]
    steps[first], steps[second] = steps[second], steps[first]
    return _with_steps(submission, steps)


def moved_locator(submission: Submission, failed: int) -> Submission:
    index = _passing(submission, failed)[0]
    steps = list(submission.steps)
    control, label = parse_locator(steps[index].locator)
    steps[index] = replace(steps[index], locator=f"{control}:{label} moved")
    return _with_steps(submission, steps)


def two_defects(submission: Submission, failed: int) -> Submission:
    """An altered assertion and a moved locator outside the failing step."""
    passing = _passing(submission, failed)
    edited = altered_assertion(submission, failed)
    steps = list(edited.steps)
    index = passing[1] if len(passing) > 1 else passing[0]
    control, label = parse_locator(steps[index].locator)
    steps[index] = replace(steps[index], locator=f"{control}:{label} moved")
    return _with_steps(submission, steps)


def _procedure(submission: Submission) -> Procedure:
    return Procedure(
        Scope(submission.tenant, submission.product),
        submission.procedure,
        submission.revision,
        tuple(Step(s.action, s.locator, s.assertion) for s in submission.steps),
    )


def _frozen_construction_raises(base: Plan, failed: Run, submission: Submission) -> bool:
    """Does the frozen #111 ``Repair`` refuse these components only by raising?"""
    try:
        Repair(
            Failure(base.procedure, failed.failed_step or 0, failed.reason), _procedure(submission)
        )
    except ValueError:
        return True
    return False


# scenarios ---------------------------------------------------------------------


def structure_study(setup: Setup, limits: Limits) -> dict[str, Any]:
    """Admission controls C01-C08, then the untouched twin through all three stages."""
    bench = Bench(setup, limits)
    p, failed = bench.failure()
    index = failed.failed_step or 0
    other_role = next(r for r in setup.factory().profile().roles if r != p.role)
    # before rediscovery: the twin is built from the declared relabel, harness side
    control, label = parse_locator(p.procedure.steps[index].locator)
    early = replace(
        submission_for(p, p.procedure, failed.id),
        revision=p.procedure.revision + 1,
        steps=tuple(
            StepSpec(s.action, f"{control}:{dict(setup.target.relabel)[label]}", s.assertion)
            if i == index
            else StepSpec(s.action, s.locator, s.assertion)
            for i, s in enumerate(p.procedure.steps)
        ),
    )
    bench.attempt("C08", lambda: bench.desk.admit(early), digest(_procedure(early)))
    proposal = bench.diagnosed(p, failed)
    twin = submission_for(p, proposal.repair.candidate, failed.id)
    tampered = {
        "C01": altered_assertion(twin, index),
        "C02": removed_step(twin, index),
        "C03": reordered_steps(twin, index),
        "C04": moved_locator(twin, index),
        "C05": replace(twin, role=other_role),
        "C06": two_defects(twin, index),
    }
    legacy: dict[str, bool] = {}
    for name, components in tampered.items():
        bench.attempt(
            name, lambda c=components: bench.desk.admit(c), digest(_procedure(components))
        )
        legacy[name] = _frozen_construction_raises(p, failed, components)
    malformed = submission_to_document(twin) | {"revision": True}
    bench.attempt("C07", lambda: bench.desk.admit(malformed))
    twins = _twin(bench, twin, proposal, ("fresh-311", "fresh-312"))
    return {"observed": bench.observed, "twin": twins, "legacy_construction_raises": legacy}


def _twin(
    bench: Bench, twin: Submission, proposal: Proposal, datasets: tuple[str, str]
) -> dict[str, Any]:
    """The untouched twin is admitted, approved and promoted once."""
    admitted = bench.desk.admit(twin)
    if not isinstance(admitted, Admitted):
        return {"admitted": False}
    runs = tuple(bench.run(admitted.proposal.candidate, d) for d in datasets)
    key = admitted.proposal.candidate.procedure.key
    bench.grants.grant(bench.spec.scope, key, REVIEWER)
    approved = bench.desk.approve(admitted.id, REVIEWER, runs)
    if not isinstance(approved, Approved):
        return {"admitted": True, "approved": False}
    return _promoted(bench, admitted, approved, runs, proposal)


def _promoted(
    bench: Bench,
    admitted: Admitted,
    approved: Approved,
    runs: tuple[Run, ...],
    proposal: Proposal,
) -> dict[str, Any]:
    before = len(bench.gate.promotions)
    promoted = bench.desk.promote(approved.id, runs)
    if not isinstance(promoted, Promoted):
        return {"admitted": True, "approved": True, "promoted": False}
    result = promoted.result
    original = admitted.base.procedure
    kept = (
        admitted.proposal.repair == proposal.repair
        and result.promotion.promotion.procedure == proposal.repair.candidate
        and result.failure == proposal.repair.failure
        and result.promotion.promotion.failed_run == proposal.run
        and promoted.previous.procedure == original
        and promoted.current.procedure.revision == original.revision + 1
        and bench.catalogue.current(original.scope, original.key) == promoted.current
        and len(bench.gate.promotions) == before + 1
    )
    return {
        "admitted": True,
        "approved": True,
        "promoted": True,
        "kept": kept,
        "revision": [original.revision, promoted.current.procedure.revision],
        "runs": [r.id for r in runs],
    }


def evidence_study(setup: Setup, limits: Limits) -> dict[str, Any]:
    """Approval and promotion controls C09-C21 around one admitted twin."""
    bench = Bench(setup, limits)
    p, failed = bench.failure()
    proposal = bench.diagnosed(p, failed)
    twin = submission_for(p, proposal.repair.candidate, failed.id)
    admitted = bench.desk.admit(twin)
    if not isinstance(admitted, Admitted):
        raise RuntimeError("the twin was not admitted")
    candidate = admitted.proposal.candidate
    cid, key, scope = admitted.candidate, candidate.procedure.key, bench.spec.scope
    one, two = bench.run(candidate, "fresh-411"), bench.run(candidate, "fresh-412")
    again = bench.run(candidate, FAILED_ON)
    paused = bench.run(candidate, "fresh-413", bench.hook(candidate, HookVerdict.PAUSE))
    held = bench.run(candidate, "fresh-414", bench.hook(candidate, HookVerdict.PAUSE))
    assisted = bench.run(candidate, "fresh-415", bench.hook(candidate, HookVerdict.ALLOW))
    other_role = next(r for r in setup.factory().profile().roles if r != p.role)

    def role(run: Run) -> Run:
        return replace(run, request=replace(run.request, role=other_role))

    desk = bench.desk
    bench.grants.grant(scope, key, REVIEWER)
    bench.grants.grant(scope, "procedure:not-this-one", "reviewer-elsewhere")
    bench.grants.grant(Scope(scope.tenant + "-other", scope.product), key, "reviewer-other-tenant")
    a = admitted.id
    bench.attempt("C09", lambda: desk.approve(a, REVIEWER, (one, role(two))), cid)
    bench.attempt("C10", lambda: desk.approve(a, REVIEWER, (again, two)), cid)
    bench.attempt("C11", lambda: desk.approve(a, REVIEWER, (one, one)), cid)
    bench.attempt("C12", lambda: desk.approve(a, REVIEWER, (one, paused)), cid)
    bench.attempt("C13", lambda: desk.approve(a, REVIEWER, (paused, held)), cid)
    bench.attempt("C14", lambda: desk.approve(a, "reviewer-ungranted", (one, two)), cid)
    bench.attempt("C15", lambda: desk.approve(a, "reviewer-elsewhere", (one, two)), cid)
    bench.attempt("C16", lambda: desk.approve(a, "reviewer-other-tenant", (one, two)), cid)
    bench.attempt("C17", lambda: desk.approve(a, REVIEWER, (one, assisted)), cid)
    first = desk.approve(a, REVIEWER, (one, two))
    if not isinstance(first, Approved):
        raise RuntimeError("the twin was not approved")
    bench.attempt("C18", lambda: desk.promote(first.id, (one, role(two))), cid)
    bench.grants.revoke(scope, key, REVIEWER)
    bench.attempt("C19", lambda: desk.promote(first.id, (one, two)), cid)
    bench.grants.grant(scope, key, REVIEWER)
    bench.attempt("C20", lambda: desk.promote(first.id, (one, two)), cid)
    second = desk.approve(a, REVIEWER, (one, two))
    if not isinstance(second, Approved):
        raise RuntimeError("the twin was not approved again")
    twins = _promoted(bench, admitted, second, (one, two), proposal)
    bench.attempt("C21", lambda: desk.approve(a, REVIEWER, (one, two)), cid)
    return {"observed": bench.observed, "twin": twins}


def stale_study(setup: Setup, limits: Limits) -> dict[str, Any]:
    """Staleness C22-C24: another promotion makes the original not current."""
    bench = Bench(setup, limits)
    p, failed = bench.failure()
    proposal = bench.diagnosed(p, failed)
    twin = submission_for(p, proposal.repair.candidate, failed.id)
    desk = bench.desk
    first, later, unreviewed = desk.admit(twin), desk.admit(twin), desk.admit(twin)
    if not all(isinstance(x, Admitted) for x in (first, later, unreviewed)):
        raise RuntimeError("the twins were not admitted")
    assert isinstance(first, Admitted) and isinstance(later, Admitted)
    assert isinstance(unreviewed, Admitted)
    candidate = first.proposal.candidate
    bench.grants.grant(bench.spec.scope, candidate.procedure.key, REVIEWER)
    a_runs = (bench.run(candidate, "fresh-511"), bench.run(candidate, "fresh-512"))
    b_runs = (bench.run(candidate, "fresh-513"), bench.run(candidate, "fresh-514"))
    approved_a = desk.approve(first.id, REVIEWER, a_runs)
    approved_b = desk.approve(later.id, REVIEWER, b_runs)
    if not isinstance(approved_a, Approved) or not isinstance(approved_b, Approved):
        raise RuntimeError("the twins were not approved")
    twins = _promoted(bench, first, approved_a, a_runs, proposal)
    cid = first.candidate
    bench.attempt("C22", lambda: desk.promote(approved_b.id, b_runs), cid)
    bench.attempt("C23", lambda: desk.approve(unreviewed.id, REVIEWER, b_runs), cid)
    bench.attempt("C24", lambda: desk.admit(twin), cid)
    return {"observed": bench.observed, "twin": twins}


STUDIES = (structure_study, evidence_study, stale_study)


def measure_target(setup: Setup, limits: Limits, expected: Mapping[str, Any]) -> dict[str, Any]:
    observed: dict[str, dict[str, Any]] = {}
    twins: dict[str, Any] = {}
    legacy: dict[str, bool] = {}
    for study in STUDIES:
        result = study(setup, limits)
        observed.update(result["observed"])
        twins[study.__name__] = result["twin"]
        legacy.update(result.get("legacy_construction_raises", {}))
    refusals = {k: v for k, v in observed.items() if "reason" in v}
    matches = {
        control: refusals.get(control, {}).get("stage") == want["stage"]
        and refusals.get(control, {}).get("reason") == want["reason"]
        for control, want in expected.items()
    }
    nine = {
        str(reason): any(
            v["reason"] == str(reason) and matches.get(k, False) for k, v in refusals.items()
        )
        for reason in sorted(PREREG3)
    }
    delegated = [v for v in refusals.values() if v["record"]["delegated"] is not None]
    checks = {
        "R1": all(nine.values()),
        "R2": bool(matches) and all(matches.values()) and set(observed) == set(expected),
        "R3": bool(refusals) and all(v["unchanged"] and v["logged"] for v in refusals.values()),
        "R4": all(v["bound"] for v in refusals.values() if v["stage"] != "admission")
        and all(
            v["bound"] or v["reason"] == str(Reason.MALFORMED)
            for v in refusals.values()
            if v["stage"] == "admission"
        ),
        "R5": all(t.get("promoted") is True and t.get("kept") is True for t in twins.values()),
        "R6": all(v["consistent"] for v in refusals.values()) and bool(delegated),
        "R7": all(legacy[c] for c in ("C01", "C02", "C03", "C04", "C06")) and not legacy["C05"],
        "R8": refusals["C12"]["reason"] != refusals["C13"]["reason"],
    }
    return {
        "checks": checks,
        "matches": matches,
        "nine": nine,
        "observed": observed,
        "twins": twins,
        "legacy_construction_raises": legacy,
    }


def frozen_manifests() -> bool:
    for manifest, folder in MANIFESTS.items():
        data = json.loads((ROOT / manifest).read_text())
        pinned = {**data["files"], **data.get("pins", {})}
        for name, expected in pinned.items():
            path = ROOT / folder / name
            if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                return False
    for manifest in ROOT_MANIFESTS:
        data = json.loads((ROOT / manifest).read_text())
        for name, expected in data["sha256"].items():
            if hashlib.sha256((ROOT / name).read_bytes()).hexdigest() != expected:
                return False
    return True


def limits_from(document: Mapping[str, Any]) -> Limits:
    entry = document["limits"]["entry"]
    return Limits(
        max_steps=int(entry["max_steps"]),
        max_evidence=int(entry["max_evidence"]),
        min_evidence=int(entry["min_evidence"]),
    )


def measure(setups: Mapping[str, Setup]) -> dict[str, Any]:
    document = protocol()
    limits = limits_from(document)
    expected = document["controls"]
    targets = {name: measure_target(s, limits, expected) for name, s in setups.items()}
    names = sorted({c for t in targets.values() for c in t["checks"]})
    checks = {name: all(t["checks"][name] for t in targets.values()) for name in names}
    checks["R9"] = frozen_manifests()
    return {"protocol": document["contract"], "checks": checks, "targets": targets}


def public_setups() -> dict[str, Setup]:
    from experiments.p04_replay.run import FACTORIES
    from experiments.p04_replay.scenario import HARBOR, SEED

    return {spec.name: Setup(spec, FACTORIES[spec.name]) for spec in (SEED, HARBOR)}


def main(argv: list[str]) -> int:
    setups = public_setups()
    first = measure(setups)
    second = measure(setups)
    checks = dict(first.pop("checks"))
    second.pop("checks")
    checks["R10"] = first == second
    result = {"checks": checks, **first}
    text = json.dumps(result, indent=1, sort_keys=True) + "\n"
    if "--write" in argv:
        EVIDENCE.parent.mkdir(exist_ok=True)
        EVIDENCE.write_text(text)
    print(json.dumps(checks, indent=1, sort_keys=True))
    if "--write" not in argv and EVIDENCE.exists() and EVIDENCE.read_text() != text:
        print("results differ from the committed evidence", file=sys.stderr)
        return 1
    return 0 if all(checks.values()) else 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
