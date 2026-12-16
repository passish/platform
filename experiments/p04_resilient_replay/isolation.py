"""Isolated reproduction after a relabel, to expose regressions it masks (#121).

When a control is relabelled and its behaviour also changes, rediscovery records a
new action rather than a label change, so #111 ``diagnose`` proposes nothing and the
regression is never exercised. ``isolate`` finds the single control label that
became visible on the failed step's page in the failed release, and builds a
candidate with the #9 ``propose`` contract: only that locator changes, assertions,
order and scope stay as they were. ``reproduce`` runs the candidate with a separate
#111 replayer, so nothing enters the main ledger or a promotion gate. ``classify``
turns the candidate run and the independent evaluator's verdict into a finding.
Nothing here promotes. This module has no target vocabulary.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from experiments.p04_discovery.learner import Session, template
from experiments.p04_discovery.port import Application, Control, Observation
from experiments.p04_learning.procedures import Failure, Repair, propose
from experiments.p04_replay.plan import Plan, parse_locator
from experiments.p04_replay.replay import AUTOMATION, Replayer, Request, Run, Status

__all__ = ["Candidate", "EvaluatorVerdict", "Finding", "classify", "isolate", "reproduce"]


class Finding(StrEnum):
    REGRESSION = "regression"
    LABEL_ONLY = "label_only"
    UNRESOLVED = "unresolved"


class EvaluatorVerdict(StrEnum):
    """The #111 evaluator's verdict strings, parsed explicitly at this boundary."""

    VERIFIED = "verified"
    REGRESSION = "regression"
    AUTOMATION = "automation"
    REFUSED = "refused"
    DISPUTED = "disputed"


@dataclass(frozen=True, slots=True)
class Candidate:
    """A locator-only candidate; the original failed run and failure are kept."""

    original: Run
    failure: Failure
    repair: Repair
    plan: Plan

    @property
    def locator(self) -> str:
        return self.repair.candidate.steps[self.failure.index].locator


def _labels(pages: Iterable[Observation], control: Control) -> set[str]:
    return {e.label for page in pages for e in page.elements if e.control is control}


def _pages(session: Session, release: str, source: str) -> list[Observation]:
    return [
        item.after
        for item in session.evidence()
        if item.after.release == release and template(item.after.route) == source
    ]


def isolate(plan: Plan, run: Run, session: Session) -> Candidate | str:
    """A candidate that replaces only the failed locator, or why none can be made."""
    if run.digest != plan.digest:
        return "run is not evidence for this procedure revision"
    if run.status is not Status.INCONCLUSIVE or not run.reason.startswith(AUTOMATION):
        return f"{run.status} is not an automation failure"
    if run.failed_step is None:
        return "run has no failed step"
    step = plan.procedure.steps[run.failed_step]
    control, label = parse_locator(step.locator)
    source = step.action.removeprefix("action:").split("|", 1)[0]
    now = _labels(_pages(session, run.release, source), control)
    before = _labels(_pages(session, plan.release, source), control)
    if not now:
        return f"no rediscovery of {source} on {run.release}"
    if label in now:
        return f"{control}:{label} is still visible on {run.release}"
    added = sorted(now - before)
    if len(added) != 1:
        return f"{len(added)} new {control} labels on {source}; isolation needs exactly one"
    failure = Failure(plan.procedure, run.failed_step, run.reason)
    repair = propose(failure, f"{control}:{added[0]}")
    kept = [(s.action, s.assertion) for s in plan.procedure.steps]
    if [(s.action, s.assertion) for s in repair.candidate.steps] != kept:
        raise AssertionError("a locator-only candidate changed an action or assertion")
    return Candidate(run, failure, repair, plan.with_procedure(repair.candidate))


def reproduce(
    candidate: Candidate, replayer: Replayer, app: Application, request: Request
) -> tuple[Replayer, Run]:
    """Run the candidate once with a separate replayer; the main ledger is untouched.

    The separate replayer inherits the main replayer's knowledge and every dataset the
    main replayer has seen or used, so freshness is not weakened.
    """
    used = {r.dataset for r in replayer.runs if r.status is not Status.REFUSED}
    isolated = Replayer(replayer.knowledge, replayer.seen | used)
    run = isolated.run(candidate.plan, app, request)
    if run.status is not Status.REFUSED:
        run = isolated.cleanup(app, run)
    return isolated, run


def classify(candidate: Candidate, run: Run, verdict: EvaluatorVerdict) -> Finding:
    """Regression only when the unchanged assertion fails and the evaluator agrees."""
    if (
        run.status is Status.FAILED
        and verdict is EvaluatorVerdict.REGRESSION
        and run.failed_step is not None
        and run.failed_step >= candidate.failure.index
    ):
        return Finding.REGRESSION
    if run.status is Status.PASSED and verdict is EvaluatorVerdict.VERIFIED:
        return Finding.LABEL_ONLY
    return Finding.UNRESOLVED
