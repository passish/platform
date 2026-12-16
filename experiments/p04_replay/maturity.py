"""Six independent maturity dimensions for one replayable procedure (O023, O027).

Discovery and understanding come from the learner's own report for the procedure's
final action and role. Reproducibility, automation, verification and freshness come
from replay runs and the independent evaluator's verdicts. No summary level is derived.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from enum import StrEnum

from experiments.p04_discovery.learner import Maturity, Session
from experiments.p04_replay.plan import Plan
from experiments.p04_replay.replay import Run, Status

__all__ = ["Stage", "Verdict", "measure"]


class Verdict(StrEnum):
    """Evaluator verdicts the measurement understands; any other value counts as disputed."""

    VERIFIED = "verified"
    REGRESSION = "regression"
    AUTOMATION = "automation"
    REFUSED = "refused"
    DISPUTED = "disputed"


class Stage(StrEnum):
    DRAFT = "draft"
    CANDIDATE = "candidate"
    PROMOTED = "promoted"


def measure(
    session: Session,
    plan: Plan,
    runs: Iterable[Run],
    verdicts: Mapping[str, str],
    release: str,
    stage: Stage = Stage.DRAFT,
) -> Maturity:
    learned = session.maturity(plan.procedure.steps[-1].action, plan.role)
    mine = [r for r in runs if r.digest == plan.digest and r.status is not Status.REFUSED]
    current = [r for r in mine if r.release == release]
    good = [r for r in mine if verdicts.get(r.id) == Verdict.VERIFIED]
    fresh = {r.dataset for r in good if r.release == release}
    if not fresh:
        reproducibility = "none"
    elif len(fresh) == 1:
        reproducibility = "single fresh dataset"
    else:
        reproducibility = f"reproduced on {len(fresh)} fresh datasets"
    latest = current[-1] if current else None
    if stage is not Stage.DRAFT:
        automation = str(stage)
    elif latest is None:
        automation = "draft"
    elif latest.status is Status.INCONCLUSIVE:
        automation = "broken"
    else:
        automation = "replayable"
    if latest is None:
        verification = "unverified"
    else:
        verdict = verdicts.get(latest.id)
        verification = {
            Verdict.VERIFIED: "verified",
            Verdict.REGRESSION: "failed (regression confirmed)",
            Verdict.AUTOMATION: "unverified (automation)",
        }.get(Verdict(verdict) if verdict in set(Verdict) else Verdict.DISPUTED, "disputed")
    if fresh:
        freshness = "fresh"
    elif good:
        freshness = "stale"
    else:
        freshness = "none"
    return Maturity(
        learned.discovery,
        learned.understanding,
        reproducibility,
        automation,
        verification,
        freshness,
    )
