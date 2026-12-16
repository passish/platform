"""Verified promotion: scoped reviewer authority and sealed evaluator evidence (#119).

``VerifiedGate`` wraps the frozen #111 ``Gate`` and runs its own checks first. It
takes no verification flags from the caller. For every submitted run it reads the
evaluator's sealed record from the ledger and compares the run's claimed facts with
the record's facts field by field: scope, procedure, revision, digest, role, dataset,
release, decision pins and status. The record must be a verified, clean,
single-write effect in the demonstrated role. The original failed run must have an
evaluator record of an automation failure for the original revision.

The approval names the exact scope, procedure, candidate, the current revision the
reviewer read, the grant revision relied on and the seal of every record shown. A
change to any of these after approval makes it stale. Only then is the frozen gate
called, with flags derived from the records, so all of its checks (distinct ids,
consumption, release, cleanup, dataset reuse, decision pins, #9 ``promote``) still
apply. A refusal at any point changes nothing: no run is consumed and nothing is
recorded.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from experiments.p04_learning.claims import Scope
from experiments.p04_learning.procedures import Failure, Procedure
from experiments.p04_promotion.authority import Grants, ReviewGrant, canonical_reviewer
from experiments.p04_promotion.evidence import EvidenceRecord, Ledger, Order, Verdict
from experiments.p04_replay.plan import Plan, digest
from experiments.p04_replay.repair import Gate, Promotion, Proposal, Review
from experiments.p04_replay.replay import Run, Status

__all__ = [
    "Approval",
    "Facts",
    "VerifiedGate",
    "VerifiedPromotion",
    "approve",
    "facts_from_record",
    "facts_from_run",
    "order_for",
    "strict_int",
    "strict_pins",
]

REQUIRED_CHECKS = (
    "consistent",
    "fresh",
    "cleanup",
    "single_write",
    "effect",
    "order",
    "role",
    "release",
    "conformance",
)


@dataclass(frozen=True, slots=True)
class Facts:
    """The comparable facts of one replay, from either the run or the evaluator."""

    run: str
    scope: Scope
    procedure: str
    revision: int
    digest: str
    role: str
    dataset: str
    release: str
    pins: tuple[tuple[str, int], ...]
    status: str


def strict_int(name: str, value: object) -> int:
    """Return ``value`` only if it is exactly an ``int``; ``True`` and ``1.0`` are refused."""
    if type(value) is not int:
        raise ValueError(f"{name} must be an integer, not {type(value).__name__}")
    return value


def strict_pins(name: str, pins: object) -> tuple[tuple[str, int], ...]:
    """Return sorted (subject, revision) pairs whose revisions are exactly integers."""
    if not isinstance(pins, tuple):
        raise ValueError(f"{name} must be a tuple of pairs")
    found: list[tuple[str, int]] = []
    for pair in pins:
        if not isinstance(pair, tuple) or len(pair) != 2 or not isinstance(pair[0], str):
            raise ValueError(f"{name} entries must be (subject, revision) pairs")
        found.append((pair[0], strict_int(f"{name} revision for {pair[0]}", pair[1])))
    return tuple(sorted(found))


def facts_from_run(run: Run) -> Facts:
    """Map the replayer's claims, field by field, refusing non-integer revisions."""
    return Facts(
        run=run.id,
        scope=run.request.scope,
        procedure=run.key,
        revision=strict_int(f"{run.id} revision", run.revision),
        digest=run.digest,
        role=run.request.role,
        dataset=run.dataset,
        release=run.release,
        pins=strict_pins(f"{run.id} decision pins", run.decisions),
        status=str(run.status),
    )


def facts_from_record(record: EvidenceRecord) -> Facts:
    """Map the evaluator's facts, field by field, refusing non-integer revisions."""
    return Facts(
        run=record.run,
        scope=record.scope,
        procedure=record.procedure,
        revision=strict_int(f"{record.run} evidence revision", record.revision),
        digest=record.digest,
        role=record.role,
        dataset=record.dataset,
        release=record.release,
        pins=strict_pins(f"{record.run} evidence pins", record.pins),
        status=record.status,
    )


def _differences(claimed: Facts, observed: Facts) -> list[str]:
    return [name for name in Facts.__slots__ if getattr(claimed, name) != getattr(observed, name)]


@dataclass(frozen=True, slots=True)
class Approval:
    """An explicit review of one candidate, bound to what the reviewer was shown."""

    reviewer: str
    scope: Scope
    procedure: str
    candidate: str
    base: str
    grant: int
    evidence: tuple[tuple[str, str], ...]
    approved: bool


@dataclass(frozen=True, slots=True)
class VerifiedPromotion:
    promotion: Promotion
    approval: Approval
    grant: ReviewGrant
    records: tuple[EvidenceRecord, ...]
    seals: tuple[tuple[str, str], ...]
    original: Procedure
    assertions: tuple[str, ...]

    @property
    def failure(self) -> Failure:
        return self.promotion.failure


def approve(
    reviewer: str,
    proposal: Proposal,
    current: Procedure,
    runs: tuple[Run, ...],
    ledger: Ledger,
    grants: Grants,
) -> Approval:
    """Record what a reviewer saw: candidate, current revision, grant and record seals.

    Refuses when the reviewer holds no active grant for the exact scope and procedure.
    """
    scope = proposal.repair.candidate.scope
    key = proposal.repair.candidate.key
    name = canonical_reviewer(reviewer)
    grant = grants.current(scope, key, name)
    if grant is None or not grant.active:
        raise ValueError(f"{name} has no review grant for {scope.tenant}/{scope.product}/{key}")
    evidence = tuple((run.id, ledger.get(run.id)[1]) for run in runs)
    return Approval(
        reviewer=name,
        scope=scope,
        procedure=key,
        candidate=digest(proposal.repair.candidate),
        base=digest(current),
        grant=grant.revision,
        evidence=evidence,
        approved=True,
    )


def order_for(plan: Plan, dataset: str) -> Order:
    """Bind an evaluator order to the plan's exact procedure and demonstrated role."""
    return Order(
        scope=plan.procedure.scope,
        procedure=plan.procedure,
        role=plan.role,
        dataset=dataset,
        pins=tuple(sorted((c.subject, c.revision) for c in plan.constraints)),
    )


def _assertions(procedure: Procedure) -> tuple[str, ...]:
    return tuple(step.assertion for step in procedure.steps)


@dataclass(slots=True)
class VerifiedGate:
    """Promotion with reviewer grants and sealed evaluator evidence, around ``Gate``."""

    gate: Gate
    ledger: Ledger
    grants: Grants
    promotions: list[VerifiedPromotion] = field(default_factory=list)

    def promote(
        self,
        proposal: Proposal,
        *,
        current: Procedure,
        runs: tuple[Run, ...],
        approval: Approval | None,
    ) -> VerifiedPromotion:
        """Promote the candidate or raise ``ValueError`` naming the first violated rule."""
        candidate = proposal.repair.candidate
        original = proposal.plan.procedure
        expected = digest(candidate)
        if not isinstance(approval, Approval) or approval.approved is not True:
            raise ValueError("candidate has no approving review")
        grant = self._authority(approval, candidate, expected, current)
        if _assertions(candidate) != _assertions(original):
            raise ValueError("candidate assertions differ from the original")
        self._original(proposal)
        records = self._evidence(proposal, runs, approval, expected)
        promotion = self.gate.promote(
            proposal,
            current=current,
            runs=runs,
            verified={record.run: record.verdict is Verdict.VERIFIED for record in records},
            review=Review(approval.reviewer, expected, tuple(run.id for run in runs), True),
        )
        record = VerifiedPromotion(
            promotion=promotion,
            approval=approval,
            grant=grant,
            records=records,
            seals=approval.evidence,
            original=original,
            assertions=_assertions(original),
        )
        self.promotions.append(record)
        return record

    # authority -----------------------------------------------------------
    def _authority(
        self, approval: Approval, candidate: Procedure, expected: str, current: Procedure
    ) -> ReviewGrant:
        reviewer = canonical_reviewer(approval.reviewer)
        if approval.scope != candidate.scope:
            raise ValueError("approval names another tenant or product")
        if approval.procedure != candidate.key:
            raise ValueError("approval names another procedure")
        if approval.candidate != expected:
            raise ValueError("review names a different candidate revision")
        grant = self.grants.current(candidate.scope, candidate.key, reviewer)
        if grant is None or not grant.active:
            raise ValueError(
                f"{reviewer} has no review grant for {candidate.scope.tenant}/"
                f"{candidate.scope.product}/{candidate.key}"
            )
        if grant.revision != strict_int("approval grant revision", approval.grant):
            raise ValueError(
                f"approval is stale: it relied on grant revision {approval.grant}, "
                f"current {grant.revision}"
            )
        if approval.base != digest(current):
            raise ValueError("approval is stale: the current revision changed after review")
        return grant

    # original failure ----------------------------------------------------
    def _original(self, proposal: Proposal) -> None:
        run = proposal.run
        try:
            record, _ = self.ledger.get(run.id)
        except LookupError as error:
            raise ValueError(f"original failure: {error}") from error
        differs = _differences(facts_from_run(run), facts_from_record(record))
        if differs:
            raise ValueError(f"original failure differs from its evaluator record: {differs}")
        if record.verdict is not Verdict.AUTOMATION or run.status is not Status.INCONCLUSIVE:
            raise ValueError("original failure is not an evaluator-confirmed automation failure")
        if record.digest != proposal.plan.digest or record.role != proposal.plan.role:
            raise ValueError("original failure is not evidence for the original revision")
        if record.failed_step != proposal.repair.failure.index:
            raise ValueError("original failure step differs from the repaired step")

    # evidence ------------------------------------------------------------
    def _evidence(
        self, proposal: Proposal, runs: tuple[Run, ...], approval: Approval, expected: str
    ) -> tuple[EvidenceRecord, ...]:
        shown = dict(approval.evidence)
        if len(shown) != len(approval.evidence):
            raise ValueError("review lists a run more than once")
        if sorted(shown) != sorted(run.id for run in runs):
            raise ValueError("review does not cover exactly the submitted runs")
        candidate = proposal.repair.candidate
        pins = strict_pins(
            "candidate decision pins",
            tuple((c.subject, c.revision) for c in proposal.candidate.constraints),
        )
        records: list[EvidenceRecord] = []
        for run in runs:
            try:
                record, seal = self.ledger.get(run.id)
            except LookupError as error:
                raise ValueError(str(error)) from error
            if shown[run.id] != seal:
                raise ValueError(f"approval is stale: {run.id} evidence changed after review")
            differs = _differences(facts_from_run(run), facts_from_record(record))
            if differs:
                raise ValueError(f"{run.id} differs from its evaluator record: {differs}")
            if record.scope != candidate.scope:
                raise ValueError(f"{run.id} evidence is for another tenant or product")
            if (record.procedure, record.revision, record.digest) != (
                candidate.key,
                candidate.revision,
                expected,
            ):
                raise ValueError(f"{run.id} is evidence for another revision")
            if record.role != proposal.plan.role:
                raise ValueError(f"{run.id} did not run in the demonstrated role")
            if record.pins != pins:
                raise ValueError(f"{run.id} decision pins differ from the candidate's")
            if record.status != Status.PASSED or record.verdict is not Verdict.VERIFIED:
                raise ValueError(f"{run.id} is not a verified pass ({record.verdict})")
            failed = [name for name in REQUIRED_CHECKS if not record.check(name)]
            if failed:
                raise ValueError(f"{run.id} evaluator checks failed: {failed}")
            records.append(record)
        starts = [record.initial for record in records]
        if len(set(starts)) != len(starts):
            raise ValueError("reproductions did not start from distinct records")
        return tuple(records)
