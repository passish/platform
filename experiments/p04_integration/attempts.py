"""Evaluator-owned attempt records and the guarded conversion to #111 runs.

A #121 ``Attempt`` knows whether a passed replay was autonomous or assisted, whether
delivery was confirmed and whether cleanup ran. Its #111 ``Run`` does not: an assisted
pass is still a ``passed`` run, and #119 compares only run facts. This module keeps
that knowledge next to the evaluator's sealed evidence, in an ``AttemptBook`` that
only the trusted composition writes, and converts records back to runs only through
two guards:

- ``admit`` returns a run only for a passed, autonomous, confirmed and cleaned attempt
  that the evaluator verified and whose journal agrees with the recorder;
- ``original_failure`` returns a run only for an unassisted automation failure that the
  evaluator confirmed, so the failure kept by promotion is the one actually observed.

Every record is bound to one attempt id, one run id, a structural fingerprint of the
exact run, the evidence seal and the #120 decision that admitted the replay. This
module has no target vocabulary.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass

from experiments.p04_clarification.gate import Gate, ReplayDecision
from experiments.p04_promotion.evidence import EvidenceRecord, Verdict
from experiments.p04_replay.evaluation.recorder import Event
from experiments.p04_replay.replay import Run, Status
from experiments.p04_resilient_replay.attempt import (
    Attempt,
    Cleanup,
    Completion,
    Delivery,
    Dispatch,
    Intervention,
    Outcome,
    Phase,
)

__all__ = [
    "AttemptBook",
    "AttemptRecord",
    "admit",
    "bind",
    "fingerprint",
    "journal_matches",
    "original_failure",
]


def fingerprint(run: Run) -> str:
    """Structural identity of one exact run.

    ``Run`` equality treats ``True``, ``1`` and ``1.0`` as equal and ignores enum versus
    text differences in nested values. The dataclass ``repr`` keeps them apart, so a
    run rebuilt with lookalike values gets a different fingerprint.
    """
    if type(run) is not Run:
        raise ValueError("fingerprint needs a #111 Run")
    return hashlib.sha256(repr(run).encode()).hexdigest()


def journal_matches(dispatches: Sequence[Dispatch], events: Sequence[Event]) -> bool:
    """The replayer's settled intents equal the recorder's act events, in order.

    An intent whose response was lost has no settled entry. If the recorder saw such
    an act, or saw an act with no intent, the two views differ.
    """
    settled = {d.sequence: d for d in dispatches if d.phase in (Phase.RETURNED, Phase.REJECTED)}
    intents = [d for d in dispatches if d.phase is Phase.INTENT]
    claimed = [
        (d.locator, d.inputs, settled[d.sequence].phase is Phase.REJECTED)
        for d in intents
        if d.sequence in settled
    ]
    lost = len(intents) - len(claimed)
    acts = [(e.locator, e.inputs, bool(e.raised)) for e in events if e.kind == "act"]
    return lost == 0 and claimed == acts


@dataclass(frozen=True, slots=True)
class AttemptRecord:
    """What the trusted evaluator knows about one attempt that reached the target."""

    attempt: str
    run: Run
    identity: str
    outcome: Outcome
    completion: Completion
    delivery: Delivery
    cleanup: Cleanup
    interventions: tuple[Intervention, ...]
    journal: bool
    decision: ReplayDecision
    verdict: Verdict
    seal: str


def bind(
    attempt: Attempt,
    decision: ReplayDecision,
    events: Sequence[Event],
    evidence: EvidenceRecord,
    seal: str,
) -> AttemptRecord:
    """Bind one attempt to its #120 decision and the evaluator's own record of it."""
    if not isinstance(attempt, Attempt) or type(attempt.run) is not Run:
        raise ValueError("bind needs a #121 Attempt with a #111 Run")
    if decision.gate is not Gate.PROCEED:
        raise ValueError("only a replay that #120 let proceed has an attempt")
    if (decision.procedure, decision.digest) != (attempt.run.key, attempt.run.digest):
        raise ValueError("the #120 decision names another procedure revision")
    if evidence.run != attempt.run.id:
        raise ValueError("the evidence names another run")
    if not isinstance(seal, str) or not seal:
        raise ValueError("the evidence needs a seal")
    return AttemptRecord(
        attempt=attempt.id,
        run=attempt.run,
        identity=fingerprint(attempt.run),
        outcome=attempt.outcome,
        completion=attempt.completion,
        delivery=attempt.delivery,
        cleanup=attempt.cleanup,
        interventions=attempt.interventions,
        journal=journal_matches(attempt.dispatches, events),
        decision=decision,
        verdict=evidence.verdict,
        seal=seal,
    )


def admit(record: AttemptRecord) -> Run:
    """The only conversion from an attempt to promotion evidence.

    Raises ``ValueError`` naming every reason the attempt is not a verified,
    autonomous, cleaned reproduction.
    """
    reasons: list[str] = []
    if record.outcome is not Outcome.PASSED or record.run.status is not Status.PASSED:
        reasons.append(f"outcome {record.outcome}, run {record.run.status}")
    if record.completion is not Completion.AUTONOMOUS or record.interventions:
        actors = sorted({i.actor for i in record.interventions})
        reasons.append(f"completion {record.completion} {actors}".rstrip(" []"))
    if record.delivery is not Delivery.CONFIRMED:
        reasons.append(f"delivery {record.delivery}")
    if record.cleanup is not Cleanup.CLEANED or record.run.cleaned is not True:
        reasons.append(f"cleanup {record.cleanup}")
    if record.verdict is not Verdict.VERIFIED:
        reasons.append(f"evaluator verdict {record.verdict}")
    if not record.journal:
        reasons.append("journal differs from the recorder")
    if reasons:
        raise ValueError(f"{record.attempt} ({record.run.id}) is not admitted: {reasons}")
    return record.run


def original_failure(record: AttemptRecord) -> Run:
    """Return the run of an unassisted, evaluator-confirmed automation failure."""
    reasons: list[str] = []
    if record.outcome is not Outcome.INCONCLUSIVE or record.run.status is not Status.INCONCLUSIVE:
        reasons.append(f"outcome {record.outcome}, run {record.run.status}")
    if record.interventions:
        reasons.append("assisted")
    if record.delivery is Delivery.UNCONFIRMED:
        reasons.append("delivery unconfirmed")
    if record.cleanup is not Cleanup.CLEANED:
        reasons.append(f"cleanup {record.cleanup}")
    if record.verdict is not Verdict.AUTOMATION:
        reasons.append(f"evaluator verdict {record.verdict}")
    if not record.journal:
        reasons.append("journal differs from the recorder")
    if reasons:
        raise ValueError(
            f"{record.attempt} ({record.run.id}) is not an original failure: {reasons}"
        )
    return record.run


class AttemptBook:
    """Append-only attempt records, keyed by run id; one record per attempt and run."""

    def __init__(self) -> None:
        self._records: dict[str, AttemptRecord] = {}

    def append(self, record: AttemptRecord) -> None:
        if not isinstance(record, AttemptRecord):
            raise ValueError("record must be an AttemptRecord")
        if record.run.id in self._records:
            raise ValueError(f"an attempt for {record.run.id} is already recorded")
        if any(r.attempt == record.attempt for r in self._records.values()):
            raise ValueError(f"{record.attempt} is already recorded")
        self._records[record.run.id] = record

    def get(self, run: str) -> AttemptRecord:
        record = self._records.get(run)
        if record is None:
            raise LookupError(f"no attempt record for {run}")
        return record

    def records(self) -> tuple[AttemptRecord, ...]:
        return tuple(self._records.values())

    def __len__(self) -> int:
        return len(self._records)
