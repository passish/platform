"""Measurement harness for #111 on the two synthetic targets (offline, deterministic).

Usage from the repository root::

    uv run --frozen python -m experiments.p04_replay.run           # compare with evidence
    uv run --frozen python -m experiments.p04_replay.run --write   # rewrite evidence

The harness wires discovery, replay, the gate and the independent evaluator. It is the
only module that constructs targets. Acceptance checks R1-R9 are defined in
protocol.json and were fixed before the first measurement run.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

from experiments.p04_discovery.knowledge import Bound
from experiments.p04_discovery.learner import Session
from experiments.p04_discovery.port import Application
from experiments.p04_discovery.targets.harbor import Harbor
from experiments.p04_discovery.targets.seed_library import SeedLibrary
from experiments.p04_learning.claims import Scope
from experiments.p04_learning.procedures import Procedure
from experiments.p04_replay.evaluation.faults import DoubleDelivery
from experiments.p04_replay.evaluation.recorder import Event, Recorder, Snapshot, records
from experiments.p04_replay.evaluation.verifier import Verification, distinct, verify
from experiments.p04_replay.maturity import Stage, measure
from experiments.p04_replay.plan import Plan, SlotKind, parse_locator, plan
from experiments.p04_replay.repair import Gate, Proposal, Review, diagnose
from experiments.p04_replay.replay import Policy, Replayer, Request, Run, Status
from experiments.p04_replay.scenario import HARBOR, MULTI_RELABEL, MULTI_RELABEL_RELEASE, SEED
from experiments.p04_replay.scenario import Target as Spec

HERE = Path(__file__).resolve().parent
EVIDENCE = HERE / "evidence" / "results.json"
PROTOCOL = "p04-replay-1"
Factory = Callable[..., Any]
FACTORIES: dict[str, Factory] = {"A": SeedLibrary, "B": Harbor}


class Study:
    """One discovery session with an approved decision, a replayer and a gate."""

    def __init__(self, spec: Spec, label: str) -> None:
        self.spec, self.label = spec, label
        self.factory = FACTORIES[spec.name]
        self.session = Session(spec.scope)
        self.session.explore(self.factory(), spec.demonstrations)
        knowledge = self.session.knowledge
        knowledge.grant(spec.owner, spec.subject)
        question = knowledge.open_for(spec.subject)
        if question is None:
            raise RuntimeError(f"{spec.name}: expected an open question for {spec.subject}")
        knowledge.answer(question.key, self.explanation(spec.approve), actor=spec.owner, read=0)
        seen = frozenset(item.dataset for item in self.session.evidence())
        self.replayer = Replayer(knowledge, seen)
        self.gate = Gate(knowledge)
        self.plans = [plan(self.session, d, spec.scope) for d in self.session.drafts()]
        self.verdicts: dict[str, str] = {}
        self.verifications: dict[str, Verification] = {}
        self.events: dict[str, tuple[tuple[Event, ...], dict[str, Snapshot]]] = {}
        self.log: list[dict[str, object]] = []

    def explanation(self, claim: str) -> str:
        return next(
            h.key for h in self.session.knowledge.hypotheses(self.spec.subject) if h.claim == claim
        )

    def run(
        self,
        phase: str,
        p: Plan,
        app: Application,
        dataset: str,
        *,
        role: str | None = None,
        scope: Scope | None = None,
        policy: Policy = Policy.DEMONSTRATED,
        overrides: tuple[tuple[str, str], ...] = (),
        cleanup: bool = True,
        wrap: Callable[[Application], Application] | None = None,
    ) -> tuple[Run, Verification]:
        recorder = Recorder(wrap(app) if wrap else app, lambda: records(app))
        references = recorder.references()
        mark = recorder.mark()
        request = Request(scope or self.spec.scope, role or p.role, dataset, policy, overrides)
        run = self.replayer.run(p, recorder, request)
        if cleanup:
            run = self.replayer.cleanup(recorder, run)
        events = recorder.since(mark)
        verification = verify(run.record(), events, references)
        self.verdicts[run.id] = verification.verdict
        self.verifications[run.id] = verification
        self.events[run.id] = (events, references)
        self.log.append(
            {
                "study": self.label,
                "phase": phase,
                "procedure": run.key,
                "revision": run.revision,
                "dataset": dataset,
                "policy": str(policy),
                "role": request.role,
                "release": run.release,
                "status": str(run.status),
                "reason": run.reason,
                "failed_step": run.failed_step,
                "bindings": dict(run.bindings),
                "verdict": verification.verdict,
                "checks": dict(verification.checks),
                "problems": list(verification.problems),
            }
        )
        return run, verification

    def maturity(self, p: Plan, release: str, stage: Stage = Stage.DRAFT) -> dict[str, str]:
        found = measure(self.session, p, self.replayer.runs, self.verdicts, release, stage)
        return asdict(found)


def _row_slot(p: Plan) -> str:
    return next(s.name for s in p.slots if s.kind is SlotKind.ROW)


def _violation(p: Plan) -> tuple[tuple[str, str], ...]:
    for pinned in p.constraints:
        if pinned.value is not None:
            slot = next(s for s in p.slots if s.field == pinned.subject)
            outside = pinned.value + (1 if pinned.bound is Bound.MAX else -1)
            return ((slot.name, str(outside)),)
    return ()


def _refused(action: Callable[[], object]) -> str:
    try:
        action()
    except ValueError as error:
        return f"refused: {error}"
    return "accepted"


def study_target(spec: Spec) -> dict[str, Any]:
    checks: dict[str, bool] = {}
    maturity: dict[str, dict[str, dict[str, str]]] = {}
    governance: dict[str, str] = {}
    proposals: dict[str, object] = {}

    # R1 baseline fresh reproduction ------------------------------------------
    main = Study(spec, f"{spec.name}-main")
    base_release = main.factory().reset(dataset="empty", role=main.plans[0].role).release
    r1 = True
    for p in main.plans:
        one, v1 = main.run("baseline", p, main.factory(), "fresh-101")
        two, v2 = main.run("baseline", p, main.factory(), "fresh-202", policy=Policy.BOUNDARY)
        rows = {s.name: s.demonstrated for s in p.slots if s.kind is SlotKind.ROW}
        moved = all(
            dict(r.bindings)[name] != label for r in (one, two) for name, label in rows.items()
        )
        r1 &= (
            one.status is Status.PASSED
            and two.status is Status.PASSED
            and v1.passed
            and v2.passed
            and distinct((v1, v2))
            and moved
        )
        maturity.setdefault(p.procedure.key, {})["baseline"] = main.maturity(p, base_release)
    checks["R1"] = r1

    # R2 changed labels: failure, rediscovery, locator-only repair, promotion ----
    relabelled = main.factory(release=spec.relabel_release, labels=dict(spec.relabel))
    failed: list[tuple[Plan, Run]] = []
    r2 = True
    for p in main.plans:
        run, verification = main.run("relabel-original", p, relabelled, "fresh-303")
        if run.status is not Status.PASSED:
            r2 &= run.status is Status.INCONCLUSIVE and verification.verdict == "automation"
            r2 &= isinstance(diagnose(p, run, main.session), str)
            failed.append((p, run))
            maturity[p.procedure.key]["broken"] = main.maturity(p, spec.relabel_release)
    r2 &= len(failed) == len(spec.relabel)
    main.session.explore(relabelled)
    for index, (p, run) in enumerate(failed):
        proposal = diagnose(p, run, main.session)
        if not isinstance(proposal, Proposal):
            r2 = False
            proposals[p.procedure.key] = proposal
            continue
        candidate = proposal.candidate
        changed = [
            i
            for i, (a, b) in enumerate(
                zip(p.procedure.steps, candidate.procedure.steps, strict=True)
            )
            if a != b
        ]
        r2 &= changed == [run.failed_step]
        one, v1 = main.run("candidate", candidate, relabelled, "fresh-404")
        two, v2 = main.run("candidate", candidate, relabelled, "fresh-505", policy=Policy.BOUNDARY)
        maturity[p.procedure.key]["candidate"] = main.maturity(
            candidate, spec.relabel_release, Stage.CANDIDATE
        )
        verified = {one.id: v1.passed, two.id: v2.passed}
        review = Review(f"reviewer-{spec.name.lower()}", candidate.digest, (one.id, two.id), True)
        current = p.procedure

        def attempt(
            runs: tuple[Run, ...] = (one, two),
            marks: dict[str, bool] = verified,
            seen: Review | None = review,
            proposal: Proposal = proposal,
            current: Procedure = current,
        ) -> Callable[[], object]:
            return lambda: main.gate.promote(
                proposal,
                current=current,
                runs=runs,
                verified=marks,
                review=seen,
            )

        if index == 0:
            baseline_runs = tuple(
                r for r in main.replayer.runs if r.digest == p.digest and r.status is Status.PASSED
            )
            governance.update(
                {
                    "unreviewed": _refused(attempt(seen=None)),
                    "review of another revision": _refused(
                        attempt(seen=Review(review.reviewer, p.digest, review.runs, True))
                    ),
                    "single reproduction": _refused(
                        attempt(
                            runs=(one,),
                            seen=Review(review.reviewer, review.digest, (one.id,), True),
                        )
                    ),
                    "pre-repair evidence": _refused(
                        attempt(
                            runs=baseline_runs[:2],
                            seen=Review(
                                review.reviewer,
                                review.digest,
                                tuple(r.id for r in baseline_runs[:2]),
                                True,
                            ),
                        )
                    ),
                    "unverified run": _refused(attempt(marks={one.id: True, two.id: False})),
                }
            )
        promotion = main.gate.promote(
            proposal, current=current, runs=(one, two), verified=verified, review=review
        )
        r2 &= promotion.failure.procedure == p.procedure and promotion.failed_run == run
        if index == 0:
            governance["evidence reuse"] = _refused(attempt())
            governance["stale current revision"] = _refused(
                attempt(
                    current=promotion.procedure,
                    runs=(),
                    seen=Review(review.reviewer, review.digest, (), True),
                )
            )
        promoted = proposal.plan.with_procedure(promotion.procedure)
        maturity[p.procedure.key]["promoted"] = main.maturity(
            promoted, spec.relabel_release, Stage.PROMOTED
        )
        proposals[p.procedure.key] = {
            "failed_step": run.failed_step,
            "label": [proposal.change.before, proposal.change.after],
            "revision": [p.procedure.revision, promotion.procedure.revision],
            "runs": [one.id, two.id],
            "verdicts": [v1.verdict, v2.verdict],
            "review": review.reviewer,
            "failure_kept": promotion.failure.reason,
        }
    checks["R2"] = r2
    r4 = governance and all(value.startswith("refused") for value in governance.values())

    # R3 genuine regression ----------------------------------------------------
    regress = Study(spec, f"{spec.name}-regression")
    broken = regress.factory(release=spec.regression_release, **dict(spec.regression))
    outcomes = [(p, *regress.run("regression", p, broken, "fresh-606")) for p in regress.plans]
    regress.session.explore(broken)
    affected = [(p, r, v) for p, r, v in outcomes if r.status is not Status.PASSED]
    r3 = bool(affected)
    for p, run, verification in affected:
        r3 &= run.status is Status.FAILED and verification.verdict == "regression"
        reason = diagnose(p, run, regress.session)
        r3 &= isinstance(reason, str)
        proposals[f"{p.procedure.key}@regression"] = reason
        maturity[p.procedure.key]["regression"] = regress.maturity(p, spec.regression_release)
    r3 &= regress.session.label_changes == []
    checks["R3"] = r3

    # R4 stale decision ----------------------------------------------------------
    stale = Study(spec, f"{spec.name}-stale")
    knowledge = stale.session.knowledge
    question = knowledge.question(f"question:{spec.subject}")
    knowledge.answer(question.key, stale.explanation(spec.correction), actor=spec.owner, read=1)
    numbered = next(p for p in stale.plans if p.constraints)
    late, late_v = stale.run("stale-decision", numbered, stale.factory(), "fresh-808")
    governance["stale decision"] = f"{late.status}: {late.reason}"
    r4 = bool(r4) and late.status is Status.REFUSED and late_v.verdict == "refused"
    checks["R4"] = r4

    # R5 admission refusals ------------------------------------------------------
    admit = Study(spec, f"{spec.name}-admission")
    first = admit.plans[0]
    admit.run("admission", first, admit.factory(), "fresh-707")
    other_role = next(r for r in admit.factory().profile().roles if r != first.role)
    elsewhere = Scope(spec.scope.tenant + "-other", spec.scope.product)
    cases: tuple[tuple[str, Plan, str, str | None, Scope | None, tuple[tuple[str, str], ...]], ...]
    cases = (
        ("listed dataset", first, "empty", None, None, ()),
        ("demonstration dataset", first, first.demonstration_dataset, None, None, ()),
        ("reused dataset", first, "fresh-707", None, None, ()),
        ("wrong role", first, "fresh-708", other_role, None, ()),
        ("wrong scope", first, "fresh-708", None, elsewhere, ()),
        ("constraint violation", numbered, "fresh-708", None, None, _violation(numbered)),
    )
    admission: dict[str, str] = {}
    r5 = True
    for name, target, dataset, role, scope, overrides in cases:
        run, verification = admit.run(
            "admission", target, admit.factory(), dataset,
            role=role, scope=scope, overrides=overrides,
        )  # fmt: skip
        admission[name] = f"{run.status}/{verification.verdict}: {run.reason}"
        r5 &= run.status is Status.REFUSED and verification.verdict == "refused"
    checks["R5"] = r5

    # R6 evaluator negative controls ----------------------------------------------
    control = Study(spec, f"{spec.name}-controls")
    first = control.plans[0]
    _, submit = parse_locator(first.procedure.steps[-1].locator)
    _, double = control.run(
        "control", first, control.factory(), "fresh-901",
        wrap=lambda app: DoubleDelivery(app, submit),
    )  # fmt: skip
    _, kept_v = control.run("control", first, control.factory(), "fresh-902", cleanup=False)
    good, good_v = control.run("control", first, control.factory(), "fresh-903")
    events, references = control.events[good.id]
    tampered = replace(
        good, steps=(replace(good.steps[0], locator="row:Not Shown"), *good.steps[1:])
    )
    tampered_v = verify(tampered.record(), events, references)
    literal = next(s for s in first.slots if s.kind is SlotKind.ROW)
    lit, lit_v = control.run(
        "control", first, control.factory(), "fresh-904",
        overrides=((_row_slot(first), literal.demonstrated),),
    )  # fmt: skip
    controls = {
        "double delivery": f"{double.verdict} single_write={double.checks.get('single_write')}",
        "cleanup skipped": f"{kept_v.verdict} cleanup={kept_v.checks.get('cleanup')}",
        "tampered record": f"{tampered_v.verdict} consistent={tampered_v.checks.get('consistent')}",
        "demonstrated row label on fresh data": f"{lit.status}/{lit_v.verdict}",
    }
    checks["R6"] = (
        good_v.passed
        and double.verdict == "disputed"
        and double.checks.get("single_write") is False
        and kept_v.checks.get("cleanup") is False
        and tampered_v.verdict == "disputed"
        and lit.status is Status.INCONCLUSIVE
        and lit_v.verdict == "automation"
    )

    # R7 maturity dimensions reported separately --------------------------------
    dimensions = (
        "discovery", "understanding", "reproducibility", "automation", "verification", "freshness",
    )  # fmt: skip
    checks["R7"] = all(
        set(snapshot) == set(dimensions)
        for phases in maturity.values()
        for snapshot in phases.values()
    ) and all({"baseline"} <= set(phases) for phases in maturity.values())

    studies = (main, regress, stale, admit, control)
    return {
        "checks": checks,
        "governance": governance,
        "admission": admission,
        "controls": controls,
        "proposals": proposals,
        "maturity": maturity,
        "runs": [entry for s in studies for entry in s.log],
    }


def study_multi_relabel() -> dict[str, Any]:
    """R8: two relabelled steps in one procedure under the single-locator contract."""
    study = Study(HARBOR, "B-multi")
    p = study.plans[0]
    app = Harbor(release=MULTI_RELABEL_RELEASE, labels=dict(MULTI_RELABEL))
    original, _ = study.run("multi-original", p, app, "fresh-313")
    study.session.explore(app)
    first = diagnose(p, original, study.session)
    if not isinstance(first, Proposal):
        return {"outcome": f"no first proposal: {first}", "expected": False}
    a, va = study.run("multi-candidate", first.candidate, app, "fresh-414")
    b, vb = study.run("multi-candidate", first.candidate, app, "fresh-515")
    review = Review("reviewer-b", first.candidate.digest, (a.id, b.id), True)
    first_promotion = _refused(
        lambda: study.gate.promote(
            first,
            current=p.procedure,
            runs=(a, b),
            verified={a.id: va.passed, b.id: vb.passed},
            review=review,
        )  # fmt: skip
    )
    second = diagnose(first.candidate, a, study.session)
    if not isinstance(second, Proposal):
        return {"outcome": f"no second proposal: {second}", "expected": False}
    c, vc = study.run("multi-second", second.candidate, app, "fresh-616")
    d, vd = study.run("multi-second", second.candidate, app, "fresh-717")
    second_review = Review("reviewer-b", second.candidate.digest, (c.id, d.id), True)
    second_promotion = _refused(
        lambda: study.gate.promote(
            second,
            current=p.procedure,
            runs=(c, d),
            verified={c.id: vc.passed, d.id: vd.passed},
            review=second_review,
        )  # fmt: skip
    )
    expected = (
        a.status is Status.INCONCLUSIVE
        and a.failed_step == 2
        and first_promotion.startswith("refused")
        and vc.passed
        and vd.passed
        and second_promotion.startswith("refused")
    )
    return {
        "first_failure": [original.failed_step, original.reason],
        "candidate_failure": [a.failed_step, a.reason],
        "first_promotion": first_promotion,
        "second_candidate": [str(c.status), str(d.status), vc.verdict, vd.verdict],
        "second_promotion": second_promotion,
        "expected": expected,
        "runs": study.log,
    }


def measure_all() -> dict[str, Any]:
    targets = {spec.name: study_target(spec) for spec in (SEED, HARBOR)}
    multi = study_multi_relabel()
    checks: dict[str, bool] = {}
    for name in ("R1", "R2", "R3", "R4", "R5", "R6", "R7"):
        checks[name] = all(bool(t["checks"][name]) for t in targets.values())
    checks["R8"] = bool(multi["expected"])
    return {"protocol": PROTOCOL, "checks": checks, "targets": targets, "multi_relabel": multi}


def main(argv: list[str]) -> int:
    first = measure_all()
    second = measure_all()
    checks = dict(first.pop("checks"))
    second.pop("checks")
    checks["R9"] = first == second
    result = {"checks": checks, **first}
    text = json.dumps(result, indent=1, sort_keys=True) + "\n"
    if "--write" in argv:
        EVIDENCE.parent.mkdir(exist_ok=True)
        EVIDENCE.write_text(text)
    print(json.dumps(checks, indent=1, sort_keys=True))
    if "--write" not in argv and EVIDENCE.exists() and EVIDENCE.read_text() != text:
        print("results differ from the committed evidence", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
