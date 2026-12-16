"""Approval and promotion that admit only verified autonomous reproductions.

``IntegratedGate`` runs before the #119 ``VerifiedGate`` and only reads state. For the
original failed run and for every submitted reproduction it looks up the evaluator's
``AttemptRecord`` by run id, never trusting a caller-supplied record, and requires:

- the submitted run is structurally identical to the recorded run (``fingerprint``);
- the record's seal is the current #119 ledger seal for that run;
- the original failure passes ``original_failure`` and each reproduction passes
  ``admit``: passed, autonomous, confirmed delivery, cleaned, evaluator-verified,
  journal equal to the recorder;
- each reproduction is a distinct attempt that #120 let proceed for the exact
  candidate digest, and #120 still lets the candidate proceed now.

Only then is ``VerifiedGate.promote`` called, which keeps every #119 and #111 check.
A refusal raises ``ValueError`` and changes nothing. ``approve_admitted`` applies the
same admission before the #119 ``approve``, so an approval cannot even be recorded
for an assisted or unverified reproduction. This module has no target vocabulary.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from experiments.p04_clarification.gate import Gate, PreReplay
from experiments.p04_integration.attempts import (
    AttemptBook,
    AttemptRecord,
    admit,
    fingerprint,
    original_failure,
)
from experiments.p04_learning.procedures import Failure, Procedure
from experiments.p04_promotion.authority import Grants
from experiments.p04_promotion.evidence import Ledger
from experiments.p04_promotion.gate import Approval, VerifiedGate, VerifiedPromotion, approve
from experiments.p04_replay.repair import Proposal
from experiments.p04_replay.replay import Run

__all__ = ["IntegratedGate", "IntegratedPromotion", "admitted", "approve_admitted"]


def _bound(book: AttemptBook, ledger: Ledger, run: Run) -> AttemptRecord:
    """The evaluator's record of exactly this run, with its seal still current."""
    if type(run) is not Run:
        raise ValueError("evidence must be #111 runs")
    try:
        record = book.get(run.id)
        _, seal = ledger.get(run.id)
    except LookupError as error:
        raise ValueError(str(error)) from error
    if fingerprint(run) != record.identity:
        raise ValueError(f"{run.id} is not the run its attempt recorded")
    if record.seal != seal:
        raise ValueError(f"{run.id} attempt is bound to other evidence")
    return record


def admitted(
    proposal: Proposal,
    runs: tuple[Run, ...],
    book: AttemptBook,
    ledger: Ledger,
    clarifications: PreReplay,
) -> tuple[AttemptRecord, tuple[AttemptRecord, ...]]:
    """Check the original failure and every reproduction; return their records."""
    if not isinstance(runs, tuple) or not runs:
        raise ValueError("promotion needs a tuple of reproduction runs")
    original = _bound(book, ledger, proposal.run)
    original_failure(original)
    candidate = proposal.candidate
    records: list[AttemptRecord] = []
    for run in runs:
        record = _bound(book, ledger, run)
        admit(record)
        if (record.decision.procedure, record.decision.digest) != (
            candidate.procedure.key,
            candidate.digest,
        ):
            raise ValueError(f"{run.id} was admitted by #120 for another revision")
        records.append(record)
    if len({r.attempt for r in records}) != len(records):
        raise ValueError("reproductions must be distinct attempts")
    for request in dict.fromkeys(r.run.request for r in records):
        decision = clarifications.decide(candidate, request)
        if decision.gate is not Gate.PROCEED:
            holds = [f"{h.reason}:{h.subject}" for h in decision.holds]
            raise ValueError(f"#120 now gives {decision.gate} for the candidate: {holds}")
    return original, tuple(records)


def approve_admitted(
    reviewer: str,
    proposal: Proposal,
    current: Procedure,
    runs: tuple[Run, ...],
    *,
    book: AttemptBook,
    ledger: Ledger,
    grants: Grants,
    clarifications: PreReplay,
) -> Approval:
    """The #119 ``approve``, reached only when every reproduction is admitted."""
    admitted(proposal, runs, book, ledger, clarifications)
    return approve(reviewer, proposal, current, runs, ledger, grants)


@dataclass(frozen=True, slots=True)
class IntegratedPromotion:
    promotion: VerifiedPromotion
    original: AttemptRecord
    attempts: tuple[AttemptRecord, ...]

    @property
    def failure(self) -> Failure:
        return self.promotion.failure


@dataclass(slots=True)
class IntegratedGate:
    """Attempt admission and #120 re-check in front of the #119 ``VerifiedGate``."""

    verified: VerifiedGate
    book: AttemptBook
    clarifications: PreReplay
    promotions: list[IntegratedPromotion] = field(default_factory=list)

    def promote(
        self,
        proposal: Proposal,
        *,
        current: Procedure,
        runs: tuple[Run, ...],
        approval: Approval | None,
    ) -> IntegratedPromotion:
        original, records = admitted(
            proposal, runs, self.book, self.verified.ledger, self.clarifications
        )
        promoted = self.verified.promote(proposal, current=current, runs=runs, approval=approval)
        result = IntegratedPromotion(promoted, original, records)
        self.promotions.append(result)
        return result
