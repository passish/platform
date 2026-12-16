"""Measurement harness for #121 on the two public synthetic targets (offline).

Usage from the repository root::

    uv run --frozen python -m experiments.p04_resilient_replay.run           # compare
    uv run --frozen python -m experiments.p04_resilient_replay.run --write   # record

Checks RR1-RR9 are defined in protocol.json and were frozen, with this harness, in
freeze.json before the first measurement. This is the only module that constructs
targets. It never promotes and uses no private input.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from experiments.p04_discovery.learner import Session
from experiments.p04_discovery.port import Application
from experiments.p04_discovery.targets.harbor import Harbor
from experiments.p04_discovery.targets.seed_library import SeedLibrary
from experiments.p04_learning.claims import Scope
from experiments.p04_replay.evaluation.recorder import Event, Recorder, Snapshot
from experiments.p04_replay.evaluation.verifier import Verification, verify
from experiments.p04_replay.plan import Plan, parse_locator, plan
from experiments.p04_replay.repair import diagnose
from experiments.p04_replay.replay import Replayer, Request, Status
from experiments.p04_resilient_replay.attempt import (
    AUTOMATION,
    Attempt,
    Cleanup,
    Completion,
    Delivery,
    InterventionKind,
    Outcome,
    Phase,
    autonomous,
)
from experiments.p04_resilient_replay.evaluation.expectations import (
    EXPECTATIONS,
    harbor_reservation,
)
from experiments.p04_resilient_replay.evaluation.faults import Interrupting
from experiments.p04_resilient_replay.evaluation.fixtures import (
    Provisioned,
    RecordInspector,
    reader,
)
from experiments.p04_resilient_replay.hook import Decision, Hook, Verdict
from experiments.p04_resilient_replay.isolation import (
    Candidate,
    EvaluatorVerdict,
    Finding,
    classify,
    isolate,
    reproduce,
)
from experiments.p04_resilient_replay.mapping import parse_resilience, record
from experiments.p04_resilient_replay.resilient import ResilientReplayer
from experiments.p04_resilient_replay.scenario import CASES, Case

HERE = Path(__file__).resolve().parent
EVIDENCE = HERE / "evidence" / "results.json"
PROTOCOL = "p04-resilient-replay-1"
__all__ = ["EVIDENCE", "main", "measure", "measure_all"]
FACTORIES: dict[str, Callable[..., Application]] = {"A": SeedLibrary, "B": Harbor}
PROVISIONS: dict[str, Callable[[Application], None]] = {"B": harbor_reservation}
REVIEWER = "office-reviewer"
DATASETS = {"masked": ("fresh-401", "fresh-402"), "label-only": ("fresh-501", "fresh-502")}


def _changed(events: tuple[Event, ...]) -> bool:
    """Evaluator view: did target records change before cleanup?"""
    resets = [e for e in events if e.kind == "reset"]
    acts = [e for e in events if e.kind == "act"]
    if not resets or not acts:
        return False
    return resets[0].after != acts[-1].after


class Study:
    """One discovery session with an approved decision and the resilient layer."""

    def __init__(self, case: Case, label: str) -> None:
        spec = case.spec
        self.case, self.label = case, label
        self.factory = FACTORIES[spec.name]
        self.session = Session(spec.scope)
        self.session.explore(self.factory(), (*spec.demonstrations, *case.extra))
        knowledge = self.session.knowledge
        knowledge.grant(spec.owner, spec.subject)
        question = knowledge.open_for(spec.subject)
        if question is None:
            raise RuntimeError(f"{spec.name}: expected an open question for {spec.subject}")
        chosen = next(h.key for h in knowledge.hypotheses(spec.subject) if h.claim == spec.approve)
        knowledge.answer(question.key, chosen, actor=spec.owner, read=0)
        self.seen = frozenset(item.dataset for item in self.session.evidence())
        self.replayer = Replayer(knowledge, self.seen)
        self.layer = ResilientReplayer(self.replayer)
        self.plans = {
            p.procedure.steps[-1].action: p
            for p in (plan(self.session, d, spec.scope) for d in self.session.drafts())
        }
        self.log: list[dict[str, Any]] = []
        self.records: list[tuple[str, Attempt]] = []

    def submit(self) -> Plan:
        return next(
            p
            for p in self.plans.values()
            if parse_locator(p.procedure.steps[-1].locator)[1] == self.case.submit
        )

    def target(self, **options: object) -> Application:
        return self.factory(**options)

    def attempt(
        self,
        phase: str,
        p: Plan,
        dataset: str,
        *,
        target: Application | None = None,
        wrap: Callable[[Application], Application] | None = None,
        provision: bool = False,
        hook: Hook | None = None,
        requirements: bool = False,
        scope: Scope | None = None,
    ) -> tuple[Attempt, Verification, dict[str, Any]]:
        raw = target if target is not None else self.target()
        base: Application = Provisioned(raw, PROVISIONS[self.case.spec.name]) if provision else raw
        recorder = Recorder(base, reader(raw))
        references = recorder.references()
        mark = recorder.mark()
        inspector = RecordInspector(base, reader(raw))
        app = wrap(recorder) if wrap else recorder
        goal = p.procedure.steps[-1].action
        attempt = self.layer.run(
            p,
            app,
            Request(scope or self.case.spec.scope, p.role, dataset),
            hook=hook,
            requirements=self.case.needs(goal) if requirements else (),
            inspector=inspector,
        )
        events = recorder.since(mark)
        verification = verify(attempt.run.record(), events, references, EXPECTATIONS)
        entry = {
            "study": self.label,
            "phase": phase,
            "procedure": p.procedure.key,
            "goal": goal,
            "dataset": dataset,
            "role": p.role,
            "release": attempt.run.release,
            "attempt": attempt.id,
            "run": attempt.run.id,
            "outcome": str(attempt.outcome),
            "status": str(attempt.run.status),
            "stop_reason": attempt.stop_reason,
            "actors": list(attempt.actors),
            "delivery": str(attempt.delivery),
            "cleanup": str(attempt.cleanup),
            "completion": str(attempt.completion),
            "interventions": [[i.actor, i.step, str(i.kind)] for i in attempt.interventions],
            "unmet": list(attempt.unmet),
            "journal": [[d.sequence, d.step, str(d.phase), d.actor] for d in attempt.dispatches],
            "inspected": list(inspector.inspected),
            "evaluator": {
                "verdict": verification.verdict,
                "checks": dict(verification.checks),
                "records_changed": _changed(events),
                "acts": sum(e.kind == "act" for e in events),
            },
        }
        self.log.append(entry)
        self.records.append((phase, attempt))
        return attempt, verification, entry


def _interrupted(attempt: Attempt, last: int) -> bool:
    lost = [d for d in attempt.dispatches if d.phase is Phase.LOST]
    intents = [d for d in attempt.dispatches if d.phase is Phase.INTENT and d.step == last]
    return (
        attempt.outcome is Outcome.INTERRUPTED
        and "ConnectionError" in attempt.stop_reason
        and attempt.actor == AUTOMATION
        and attempt.delivery is Delivery.UNCONFIRMED
        and attempt.cleanup is Cleanup.CLEANED
        and [d.step for d in lost] == [last]
        and len(intents) == 1
        and attempt.dispatches.index(intents[0]) < attempt.dispatches.index(lost[0])
    )


def _main_study(case: Case) -> tuple[Study, dict[str, bool]]:
    study = Study(case, "main")
    p = study.submit()
    last = len(p.procedure.steps) - 1
    checks: dict[str, bool] = {}

    def interrupt(delivered: bool) -> Callable[[Application], Application]:
        return lambda app: Interrupting(app, case.submit, delivered=delivered)

    before, _, e_before = study.attempt("interrupt-before", p, "fresh-301", wrap=interrupt(False))
    after, _, e_after = study.attempt("interrupt-after", p, "fresh-302", wrap=interrupt(True))
    checks["RR1"] = (
        _interrupted(before, last)
        and _interrupted(after, last)
        and e_before["evaluator"]["records_changed"] is False
        and e_after["evaluator"]["records_changed"] is True
    )
    reuse, _, _ = study.attempt("reuse-after-interruption", p, "fresh-301")
    checks["RR2"] = (
        all(
            a.run in study.replayer.runs
            and a.run.status is Status.INCONCLUSIVE
            and a.run.reason.startswith("interrupted: ")
            and isinstance(diagnose(p, a.run, study.session), str)
            for a in (before, after)
        )
        and reuse.outcome is Outcome.REFUSED
        and "already used" in reuse.stop_reason
    )

    key, scope = p.procedure.key, case.spec.scope
    pause = Hook(
        scope,
        key,
        frozenset({last}),
        lambda _: Decision(Verdict.PAUSE, AUTOMATION, "final submission held"),
    )
    approve = Hook(
        scope,
        key,
        frozenset({last}),
        lambda _: Decision(
            Verdict.ALLOW, REVIEWER, "reviewed the bound values", InterventionKind.APPROVED
        ),
    )
    paused, _, _ = study.attempt("pause", p, "fresh-303", hook=pause)
    assisted, v_assisted, _ = study.attempt("assisted", p, "fresh-304", hook=approve)
    plain, v_plain, _ = study.attempt("autonomous", p, "fresh-305")
    checks["RR3"] = (
        paused.outcome is Outcome.PAUSED
        and not any(d.step == last for d in paused.dispatches)
        and assisted.completion is Completion.ASSISTED
        and [(i.actor, i.step) for i in assisted.interventions] == [(REVIEWER, last)]
        and v_assisted.verdict == "verified"
        and plain.completion is Completion.AUTONOMOUS
        and v_plain.verdict == "verified"
        and autonomous(study.layer.attempts) == (plain.run,)
    )

    other = Scope(f"{scope.tenant}-other", scope.product)
    others = [q for q in study.plans.values() if q.procedure.key != key]
    hooks = [Hook(other, key, frozenset({last}), approve.decide)]
    hooks += [Hook(scope, q.procedure.key, frozenset({last}), approve.decide) for q in others]
    refused = [
        study.attempt(f"foreign-hook-{n}", p, f"fresh-{306 + n}", hook=h)
        for n, h in enumerate(hooks)
    ]
    checks["RR4"] = len(refused) == 2 and all(
        a.outcome is Outcome.REFUSED and e["evaluator"]["acts"] == 0 for a, _, e in refused
    )

    preconditions = True
    for n, (goal, q) in enumerate(sorted(study.plans.items())):
        attempt, verification, entry = study.attempt(
            "precondition", q, f"fresh-{310 + n}", requirements=True
        )
        if goal == case.provision:
            preconditions &= attempt.outcome is Outcome.PRECONDITION_UNMET and (
                entry["evaluator"]["acts"] == 0 and attempt.delivery is Delivery.NONE
            )
            target = study.target()
            seeded, v_seeded, e_seeded = study.attempt(
                "provisioned",
                q,
                f"fresh-{320 + n}",
                target=target,
                provision=True,
                requirements=True,
            )
            preconditions &= seeded.outcome is Outcome.PASSED and v_seeded.verdict == "verified"
            preconditions &= e_seeded["inspected"] == [f"fresh-{320 + n}"]
            preconditions &= _independent(target, f"fresh-{320 + n}", study)
        else:
            preconditions &= (
                attempt.outcome is Outcome.PASSED and verification.verdict == "verified"
            )
        listed = sorted(set(study.seen) | set(study.target().profile().datasets))
        for dataset in listed:
            stale, _, e_stale = study.attempt(
                "discovery-data", q, dataset, provision=bool(case.provision), requirements=True
            )
            preconditions &= stale.outcome is Outcome.REFUSED
            preconditions &= "not fresh" in stale.stop_reason and e_stale["inspected"] == []
    checks["RR5"] = bool(preconditions) and (
        not case.provision or any(e["phase"] == "provisioned" for e in study.log)
    )
    return study, checks


def _independent(target: Application, dataset: str, study: Study) -> bool:
    """Provisioned starting records come from the fresh dataset, never discovery data."""
    probe = Provisioned(target, PROVISIONS[study.case.spec.name])
    probe.reset(dataset=dataset, role=study.target().profile().roles[0])
    fresh = reader(target)()
    discovery: list[Snapshot] = []
    for listed in target.profile().datasets:
        target.reset(dataset=listed, role=target.profile().roles[0])
        discovery.append(reader(target)())
    seeded = list(fresh["reservations"])
    berths = {b["code"] for b in fresh["berths"]}
    vessels = {v["name"] for v in fresh["vessels"]}
    return bool(seeded) and all(
        r["berth"] in berths
        and r["vessel"] in vessels
        and all(r not in snap["reservations"] for snap in discovery)
        for r in seeded
    )


def _isolation(case: Case, label: str, options: dict[str, object]) -> tuple[Study, dict[str, Any]]:
    study = Study(case, label)
    release = options["release"]
    study.session.explore(study.target(**options))
    p = study.plans[case.regressed]
    first, second = DATASETS[label]
    original, _, _ = study.attempt(f"{label}-original", p, first, target=study.target(**options))
    found = isolate(p, original.run, study.session)
    proposal = diagnose(p, original.run, study.session)
    result: dict[str, Any] = {
        "release": release,
        "original": original.run.id,
        "original_status": str(original.run.status),
        "original_reason": original.run.reason,
        "diagnose": proposal if isinstance(proposal, str) else "proposal",
        "isolate": found if isinstance(found, str) else "candidate",
    }
    if not isinstance(found, Candidate):
        return study, result
    target = study.target(**options)
    recorder = Recorder(target, reader(target))
    references = recorder.references()
    isolated, run = reproduce(
        found, study.replayer, recorder, Request(case.spec.scope, p.role, second)
    )
    verdict = verify(run.record(), recorder.events, references, EXPECTATIONS).verdict
    finding = classify(found, run, EvaluatorVerdict(verdict))
    result.update(
        {
            "locator": found.locator,
            "candidate_revision": found.repair.candidate.revision,
            "assertions_unchanged": [(s.action, s.assertion) for s in found.plan.procedure.steps]
            == [(s.action, s.assertion) for s in p.procedure.steps],
            "failure_kept": found.original == original.run
            and found.failure.reason == original.run.reason
            and original.run in study.replayer.runs,
            "candidate_in_main_ledger": any(
                r.digest == found.plan.digest for r in study.replayer.runs
            ),
            "isolated_runs": len(isolated.runs),
            "run": {
                "status": str(run.status),
                "reason": run.reason,
                "failed_step": run.failed_step,
                "dataset": run.dataset,
                "cleaned": run.cleaned,
            },
            "verdict": verdict,
            "finding": str(finding),
        }
    )
    return study, result


def _isolated(result: dict[str, Any], finding: Finding, proposal: bool) -> bool:
    return (
        result.get("finding") == str(finding)
        and result["original_status"] == "inconclusive"
        and result["assertions_unchanged"] is True
        and result["failure_kept"] is True
        and result["candidate_in_main_ledger"] is False
        and (result["diagnose"] == "proposal") is proposal
    )


def _interop(studies: list[Study]) -> bool:
    for study in studies:
        for phase, attempt in study.records:
            entry = next(e for e in study.log if e["attempt"] == attempt.id)
            disputed = entry["evaluator"]["verdict"] == "disputed"
            if disputed is not (phase == "interrupt-after"):
                return False
            body = json.loads(json.dumps(record(attempt)))
            parsed = parse_resilience(body.pop("resilience"))
            if body != json.loads(json.dumps(attempt.run.record())):
                return False
            if (parsed.attempt, parsed.outcome, parsed.completion, parsed.interventions) != (
                attempt.id,
                attempt.outcome,
                attempt.completion,
                attempt.interventions,
            ):
                return False
    return True


def measure(case: Case) -> dict[str, Any]:
    main, checks = _main_study(case)
    masked_options = {
        "release": case.masked_release,
        "labels": dict(case.relabel),
        **dict(case.masked),
    }
    label_options = {"release": case.label_only_release, "labels": dict(case.relabel)}
    masked_study, masked = _isolation(case, "masked", masked_options)
    label_study, label_only = _isolation(case, "label-only", label_options)
    checks["RR6"] = _isolated(masked, Finding.REGRESSION, proposal=False) and (
        masked["verdict"] == "regression" and masked["run"]["status"] == "failed"
    )
    checks["RR7"] = _isolated(label_only, Finding.LABEL_ONLY, proposal=True) and (
        label_only["verdict"] == "verified"
    )
    checks["RR8"] = _interop([main, masked_study, label_study])
    return {
        "attempts": [*main.log, *masked_study.log, *label_study.log],
        "isolation": {"masked": masked, "label_only": label_only},
        "checks": checks,
    }


def measure_all() -> dict[str, Any]:
    targets = {case.spec.name: measure(case) for case in CASES}
    names = sorted({name for t in targets.values() for name in t["checks"]})
    checks = {name: all(t["checks"][name] for t in targets.values()) for name in names}
    return {"protocol": PROTOCOL, "targets": targets, "checks": checks}


def main(argv: list[str]) -> int:
    first = measure_all()
    second = measure_all()
    deterministic = json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)
    first["checks"]["RR9"] = deterministic
    for name, ok in sorted(first["checks"].items()):
        print(f"{name}: {'passed' if ok else 'failed'}")
    text = json.dumps(first, indent=2, sort_keys=True) + "\n"
    if "--write" in argv:
        EVIDENCE.parent.mkdir(exist_ok=True)
        EVIDENCE.write_text(text)
        return 0
    if not EVIDENCE.exists() or EVIDENCE.read_text() != text:
        print("results differ from the recorded evidence")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
