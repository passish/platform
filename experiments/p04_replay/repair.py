"""Locator-only repair proposals and the governed promotion gate (#111, ADR 0030).

A proposal is made only for an automation failure whose step action has a label
change observed by rediscovery on the same release. A business failure, a missing
label change or a label change from another release gives no proposal: that is a
candidate regression for review, not a repair. Promotion wraps the #9 ``promote``
contract and adds what that offline contract leaves to #111: evidence must be runs of
the exact candidate on the failed release, on distinct fresh datasets, verified by
the independent evaluator, never used for another promotion, with pinned decisions
still current, and an explicit review naming the candidate and those runs. The
original failure and failed run are kept in every record.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from experiments.p04_discovery.knowledge import Knowledge
from experiments.p04_discovery.learner import LabelChange, Session
from experiments.p04_learning.procedures import Failure, Procedure, Repair, promote, propose
from experiments.p04_replay.plan import Plan, constraint, digest, parse_locator
from experiments.p04_replay.replay import AUTOMATION, Run, Status

__all__ = ["Gate", "Promotion", "Proposal", "Review", "diagnose"]

AUTOMATION_IDENTITY = "replayer"


@dataclass(frozen=True, slots=True)
class Proposal:
    plan: Plan
    run: Run
    change: LabelChange
    repair: Repair

    @property
    def candidate(self) -> Plan:
        return self.plan.with_procedure(self.repair.candidate)


@dataclass(frozen=True, slots=True)
class Review:
    """An explicit human review of one exact candidate and the runs that were shown."""

    reviewer: str
    digest: str
    runs: tuple[str, ...]
    approved: bool


@dataclass(frozen=True, slots=True)
class Promotion:
    procedure: Procedure
    failure: Failure
    failed_run: Run
    runs: tuple[Run, ...]
    review: Review


def diagnose(plan: Plan, run: Run, session: Session) -> Proposal | str:
    """Return a locator-only proposal, or the reason none may be made."""
    if run.digest != plan.digest:
        return "run is not evidence for this procedure revision"
    if run.status is not Status.INCONCLUSIVE or not run.reason.startswith(AUTOMATION):
        return f"{run.status} is not an automation failure; review as a possible regression"
    if run.failed_step is None:
        return "run has no failed step"
    step = plan.procedure.steps[run.failed_step]
    control, label = parse_locator(step.locator)
    changes = [
        change
        for change in session.label_changes
        if change.action == step.action and change.before == label and change.release == run.release
    ]
    if not changes:
        return f"no label change observed for {step.action} on {run.release}"
    change = changes[-1]
    failure = Failure(plan.procedure, run.failed_step, run.reason)
    repair = propose(failure, f"{control}:{change.after}")
    return Proposal(plan, run, change, repair)


@dataclass(slots=True)
class Gate:
    """Promotion gate for one session; remembers which runs were already consumed."""

    knowledge: Knowledge
    consumed: set[str] = field(default_factory=set)
    promotions: list[Promotion] = field(default_factory=list)

    def promote(
        self,
        proposal: Proposal,
        *,
        current: Procedure,
        runs: tuple[Run, ...],
        verified: Mapping[str, bool],
        review: Review | None,
    ) -> Promotion:
        """Promote the candidate or raise ``ValueError`` naming the first violated rule."""
        candidate = proposal.repair.candidate
        expected = digest(candidate)
        if review is None or review.approved is not True:
            raise ValueError("candidate has no approving review")
        reviewer = review.reviewer.strip() if isinstance(review.reviewer, str) else ""
        if not reviewer or reviewer.casefold() == AUTOMATION_IDENTITY:
            raise ValueError("review must come from a named human reviewer")
        if review.digest != expected:
            raise ValueError("review names a different candidate revision")
        ids = [run.id for run in runs]
        if any(not isinstance(i, str) or not i.strip() for i in ids):
            raise ValueError("every run needs a nonblank id")
        if len(set(ids)) != len(ids):
            raise ValueError("run ids must be distinct")
        if proposal.run.id in ids:
            raise ValueError("the original failed run is not reproduction evidence")
        if len(set(review.runs)) != len(review.runs):
            raise ValueError("review lists a run more than once")
        if tuple(sorted(review.runs)) != tuple(sorted(ids)):
            raise ValueError("review does not cover exactly the submitted runs")
        pins = {(c.subject, c.revision) for c in proposal.candidate.constraints}
        for pinned in proposal.candidate.constraints:
            if constraint(self.knowledge, pinned.subject) != pinned:
                raise ValueError(f"candidate decision pin for {pinned.subject} is stale")
        for run in runs:
            if set(run.decisions) != pins or len(run.decisions) != len(pins):
                raise ValueError(f"{run.id} decision pins differ from the candidate's")
        for run in runs:
            if run.digest != expected:
                raise ValueError(f"{run.id} is evidence for another revision")
            if run.id in self.consumed:
                raise ValueError(f"{run.id} was already used for a promotion")
            if run.release != proposal.run.release:
                raise ValueError(f"{run.id} ran on {run.release}, not {proposal.run.release}")
            if not run.cleaned:
                raise ValueError(f"{run.id} was not cleaned up")
            if run.dataset == proposal.run.dataset:
                raise ValueError(f"{run.id} reuses the failed run's dataset")
            for subject, revision in run.decisions:
                if constraint(self.knowledge, subject).revision != revision:
                    raise ValueError(f"{run.id} used a stale decision for {subject}")
        outcomes = tuple(
            run.status is Status.PASSED and verified.get(run.id) is True for run in runs
        )
        promoted = promote(
            proposal.repair,
            current=current,
            replays=tuple(run.dataset for run in runs),
            outcomes=outcomes,
            reviewed=True,
        )
        self.consumed.update(run.id for run in runs)
        record = Promotion(promoted, proposal.repair.failure, proposal.run, runs, review)
        self.promotions.append(record)
        return record
