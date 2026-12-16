"""Typed entry point over the frozen repair workflow, with typed refusals (#132).

``TypedRepairs`` keeps the three existing stages and adds no stage:

- ``admit`` reads raw typed components (a document or a ``Submission``), binds them to
  the evaluator's record of the original failed run and to the catalogue's current
  revision, and compares them with the original before any ``Repair`` is constructed.
  Only components without a difference are turned into a frozen #111 ``Repair`` and
  ``Proposal`` (through ``diagnose`` for the observed label change).
- ``approve`` checks the catalogue, the reviewer's grant and the evaluator's records of
  every reproduction, then calls the frozen integrated ``approve_admitted``.
- ``promote`` repeats the checks against the approval, then calls the frozen
  ``IntegratedGate.promote`` and only then advances the catalogue.

A refusal returns a ``Refusal``; it is appended to ``refusals`` and changes nothing
else: no evidence is consumed, no ledger, book, gate or catalogue entry changes. Its
reason comes from ``classify`` over observed differences. If every typed check passes
and a frozen layer still refuses, the refusal is ``unclassified`` with the layer named;
its message is kept as a note and never read. The current revision is always read
from the catalogue, never from the caller. This module has no target vocabulary.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field

from experiments.p04_discovery.learner import Session
from experiments.p04_integration.attempts import AttemptRecord, fingerprint
from experiments.p04_integration.gate import (
    IntegratedGate,
    IntegratedPromotion,
    approve_admitted,
)
from experiments.p04_learning.claims import Scope
from experiments.p04_learning.procedures import Failure, Procedure, Repair, Step
from experiments.p04_promotion.authority import AUTOMATION_IDENTITY
from experiments.p04_promotion.evidence import EvidenceRecord, Verdict
from experiments.p04_promotion.gate import Approval, Facts, facts_from_record, facts_from_run
from experiments.p04_refusals.catalogue import Catalogue
from experiments.p04_refusals.compare import structure
from experiments.p04_refusals.mapping import submission_from_document, submission_to_document
from experiments.p04_refusals.model import (
    Difference,
    Dimension,
    Layer,
    Limits,
    Reason,
    Refusal,
    Stage,
    Submission,
    classify,
)
from experiments.p04_refusals.shape import is_id, run_shape, submission_shape
from experiments.p04_replay.plan import Plan, digest
from experiments.p04_replay.repair import Proposal, diagnose
from experiments.p04_replay.replay import Run, Status

__all__ = ["Admitted", "Approved", "Promoted", "TypedRepairs"]


@dataclass(frozen=True, slots=True)
class Admitted:
    id: str
    submission: Submission
    proposal: Proposal
    candidate: str
    base: Plan
    failure_seal: str


@dataclass(frozen=True, slots=True)
class Approved:
    id: str
    admission: str
    approval: Approval
    runs: tuple[str, ...]
    seals: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class Promoted:
    approval: str
    result: IntegratedPromotion
    previous: Plan
    current: Plan


@dataclass(frozen=True, slots=True)
class _Failure:
    attempt: AttemptRecord
    evidence: EvidenceRecord
    seal: str
    original: Plan
    step: int


@dataclass(frozen=True, slots=True)
class _Binding:
    """What a refusal is bound to: subject, candidate, base, failed run, evidence, reviewer."""

    subject: tuple[str, str, str] = ("", "", "")
    candidate: str = ""
    failed: str = ""
    base: int | None = None
    runs: tuple[object, ...] = ()
    reviewer: str = ""


def _integral(run: Run) -> bool:
    pins = run.decisions
    return (
        type(run.revision) is int
        and isinstance(pins, tuple)
        and all(
            isinstance(pair, tuple) and len(pair) == 2 and type(pair[1]) is int for pair in pins
        )
    )


def _revision(plan: Plan) -> str:
    return f"r{plan.procedure.revision} {plan.digest}"


@dataclass(slots=True)
class TypedRepairs:
    gate: IntegratedGate
    session: Session
    catalogue: Catalogue
    limits: Limits = field(default_factory=Limits)
    admissions: dict[str, Admitted] = field(default_factory=dict)
    approvals: dict[str, Approved] = field(default_factory=dict)
    refusals: list[Refusal] = field(default_factory=list)

    # state -------------------------------------------------------------------
    def state(self) -> tuple[object, ...]:
        """Everything a refusal must leave unchanged (the refusal log excluded)."""
        verified = self.gate.verified
        return (
            verified.ledger.seals(),
            tuple(r.attempt for r in self.gate.book.records()),
            frozenset(verified.gate.consumed),
            len(verified.gate.promotions),
            len(verified.promotions),
            len(self.gate.promotions),
            self.catalogue.snapshot(),
            tuple(sorted(self.admissions)),
            tuple(sorted(self.approvals)),
        )

    # admission ---------------------------------------------------------------
    def admit(self, components: Submission | Mapping[str, object]) -> Admitted | Refusal:
        if isinstance(components, Submission):
            problems = submission_shape(components)
            if problems:
                return self._refuse(Stage.ADMISSION, problems, _Binding())
        document = (
            submission_to_document(components) if isinstance(components, Submission) else components
        )
        parsed = submission_from_document(document)
        if not isinstance(parsed, Submission):
            values = [
                document.get(name) if isinstance(document, Mapping) else None
                for name in ("tenant", "product", "procedure")
            ]
            text = [v if isinstance(v, str) and v.strip() else "" for v in values]
            return self._refuse(Stage.ADMISSION, parsed, _Binding((text[0], text[1], text[2])))
        sub = parsed
        names = (sub.tenant, sub.product, sub.procedure)
        if len(sub.steps) > self.limits.max_steps:
            limit = Difference(
                Dimension.LIMIT, "steps", f"at most {self.limits.max_steps}", str(len(sub.steps))
            )
            return self._refuse(Stage.ADMISSION, (limit,), _Binding(names, failed=sub.failed_run))
        scope = Scope(sub.tenant, sub.product)
        candidate = Procedure(
            scope,
            sub.procedure,
            sub.revision,
            tuple(Step(s.action, s.locator, s.assertion) for s in sub.steps),
        )
        bound = _Binding(names, digest(candidate), sub.failed_run, sub.base_revision)
        current = self.catalogue.current(scope, sub.procedure)
        if current is None:
            missing = Difference(Dimension.SUBJECT, "catalogue", "a current revision", "none")
            return self._refuse(Stage.ADMISSION, (missing,), bound)
        failure = self._failure(sub.failed_run, scope, sub.procedure)
        if not isinstance(failure, _Failure):
            return self._refuse(Stage.ADMISSION, failure, bound)
        original = failure.original
        found: list[Difference] = []
        if (sub.base_revision, sub.base_digest) != (original.procedure.revision, original.digest):
            found.append(
                Difference(
                    Dimension.BASE,
                    "candidate base",
                    _revision(original),
                    f"r{sub.base_revision} {sub.base_digest}",
                )
            )
        if current.digest != original.digest:
            found.append(
                Difference(Dimension.CURRENT, "catalogue", _revision(original), _revision(current))
            )
        if sub.revision != original.procedure.revision + 1:
            found.append(
                Difference(
                    Dimension.REVISION,
                    "candidate",
                    str(original.procedure.revision + 1),
                    str(sub.revision),
                )
            )
        run = failure.attempt.run
        # the frozen diagnosis is read-only; its exact locator is system data (1.1)
        diagnosis = diagnose(original, run, self.session)
        rediscovered = (
            diagnosis.repair.candidate.steps[failure.step].locator
            if isinstance(diagnosis, Proposal)
            else None
        )
        found += structure(
            original.procedure, original.role, failure.step, sub.role, sub.steps, rediscovered
        )
        if found:
            return self._refuse(Stage.ADMISSION, tuple(found), bound)
        if not isinstance(diagnosis, Proposal):
            return self._refuse(Stage.ADMISSION, (), bound, Layer.DIAGNOSE, diagnosis)
        try:
            repair = Repair(Failure(original.procedure, failure.step, run.reason), candidate)
        except ValueError as error:
            return self._refuse(Stage.ADMISSION, (), bound, Layer.REPAIR, str(error))
        proposal = Proposal(original, run, diagnosis.change, repair)
        admitted = Admitted(
            id=f"admission-{len(self.admissions) + 1:04d}",
            submission=sub,
            proposal=proposal,
            candidate=digest(candidate),
            base=original,
            failure_seal=failure.seal,
        )
        self.admissions[admitted.id] = admitted
        return admitted

    def _failure(self, run_id: str, scope: Scope, key: str) -> _Failure | tuple[Difference, ...]:
        """The evaluator's records of the original failed run, or why they do not fit."""
        try:
            attempt = self.gate.book.get(run_id)
            evidence, seal = self.gate.verified.ledger.get(run_id)
        except LookupError:
            return (Difference(Dimension.FAILURE_RECORD, run_id, "evaluator records", "none"),)
        found: list[Difference] = []
        if (evidence.scope, evidence.procedure) != (scope, key):
            found.append(
                Difference(
                    Dimension.FAILURE_RECORD,
                    run_id,
                    f"{scope.tenant}/{scope.product}/{key}",
                    f"{evidence.scope.tenant}/{evidence.scope.product}/{evidence.procedure}",
                )
            )
        if (
            evidence.verdict is not Verdict.AUTOMATION
            or attempt.run.status is not Status.INCONCLUSIVE
            or evidence.failed_step is None
        ):
            found.append(
                Difference(
                    Dimension.FAILURE_RECORD,
                    run_id,
                    "evaluator-confirmed automation failure",
                    f"{evidence.verdict}, {attempt.run.status}",
                )
            )
        original = self.catalogue.known(evidence.digest)
        if original is None:
            found.append(
                Difference(Dimension.FAILURE_RECORD, run_id, "a known revision", evidence.digest)
            )
        if found or original is None or evidence.failed_step is None:
            return tuple(found)
        return _Failure(attempt, evidence, seal, original, evidence.failed_step)

    # approval ----------------------------------------------------------------
    def approve(self, admission: str, reviewer: str, runs: tuple[Run, ...]) -> Approved | Refusal:
        valid, shapes, count = self._screen(runs)
        admitted = self.admissions.get(admission) if is_id(admission) else None
        if admitted is None:
            missing = _missing(Dimension.ADMISSION, admission, "an admitted candidate")
            return self._refuse(
                Stage.APPROVAL, (missing,), _Binding(runs=valid, reviewer=_name(reviewer))
            )
        current = self._current(admitted)
        found = self._staleness(admitted, current)
        found += self._authority(admitted, reviewer, None)
        found += shapes
        found += self._evidence(admitted, valid, count, bool(shapes))
        bound = self._bound(admitted, valid, reviewer)
        if found or current is None:
            return self._refuse(Stage.APPROVAL, tuple(found), bound)
        try:
            approval = approve_admitted(
                reviewer,
                admitted.proposal,
                current.procedure,
                valid,
                book=self.gate.book,
                ledger=self.gate.verified.ledger,
                grants=self.gate.verified.grants,
                clarifications=self.gate.clarifications,
            )
        except ValueError as error:
            return self._refuse(Stage.APPROVAL, (), bound, Layer.INTEGRATED_APPROVAL, str(error))
        approved = Approved(
            id=f"approval-{len(self.approvals) + 1:04d}",
            admission=admitted.id,
            approval=approval,
            runs=tuple(run.id for run in valid),
            seals=approval.evidence,
        )
        self.approvals[approved.id] = approved
        return approved

    # promotion ---------------------------------------------------------------
    def promote(self, approval: str, runs: tuple[Run, ...]) -> Promoted | Refusal:
        valid, shapes, count = self._screen(runs)
        approved = self.approvals.get(approval) if is_id(approval) else None
        if approved is None:
            missing = _missing(Dimension.APPROVAL, approval, "a recorded approval")
            return self._refuse(Stage.PROMOTION, (missing,), _Binding(runs=valid))
        admitted = self.admissions[approved.admission]
        reviewer = approved.approval.reviewer
        current = self._current(admitted)
        found = self._staleness(admitted, current)
        found += self._authority(admitted, reviewer, approved.approval.grant)
        found += shapes
        submitted = sorted(run.id for run in valid)
        if submitted != sorted(approved.runs) or len(submitted) != count:
            found.append(
                Difference(
                    Dimension.APPROVAL,
                    approved.id,
                    ", ".join(sorted(approved.runs)),
                    ", ".join(submitted),
                )
            )
        seals = self.gate.verified.ledger.seals()
        for run_id, seal in approved.seals:
            if seals.get(run_id) != seal:
                found.append(
                    Difference(Dimension.EVIDENCE_SEAL, run_id, seal, seals.get(run_id, ""))
                )
        found += self._evidence(admitted, valid, count, bool(shapes))
        bound = self._bound(admitted, valid, reviewer)
        if found or current is None:
            return self._refuse(Stage.PROMOTION, tuple(found), bound)
        try:
            result = self.gate.promote(
                admitted.proposal,
                current=current.procedure,
                runs=valid,
                approval=approved.approval,
            )
        except ValueError as error:
            return self._refuse(Stage.PROMOTION, (), bound, Layer.INTEGRATED_PROMOTION, str(error))
        promoted = admitted.proposal.candidate
        self.catalogue.advance(current, promoted)
        return Promoted(approved.id, result, current, promoted)

    # checks ------------------------------------------------------------------
    def _current(self, admitted: Admitted) -> Plan | None:
        scope = admitted.base.procedure.scope
        return self.catalogue.current(scope, admitted.base.procedure.key)

    def _staleness(self, admitted: Admitted, current: Plan | None) -> list[Difference]:
        if current is None:
            return [Difference(Dimension.SUBJECT, "catalogue", "a current revision", "none")]
        if current.digest != admitted.base.digest:
            return [
                Difference(
                    Dimension.CURRENT, "catalogue", _revision(admitted.base), _revision(current)
                )
            ]
        return []

    def _authority(self, admitted: Admitted, reviewer: str, relied: int | None) -> list[Difference]:
        name = reviewer if isinstance(reviewer, str) else ""
        if not name.strip() or name != name.strip() or name.casefold() == AUTOMATION_IDENTITY:
            return [Difference(Dimension.REVIEWER, "reviewer", "a named human", repr(reviewer))]
        scope = admitted.base.procedure.scope
        key = admitted.base.procedure.key
        grant = self.gate.verified.grants.current(scope, key, name)
        where = f"{name} on {scope.tenant}/{scope.product}/{key}"
        if grant is None:
            return [Difference(Dimension.GRANT, where, "an active grant", "none")]
        if not grant.active:
            return [
                Difference(Dimension.GRANT, where, "an active grant", f"revoked r{grant.revision}")
            ]
        if relied is not None and grant.revision != relied:
            return [
                Difference(Dimension.GRANT, where, f"grant r{relied}", f"grant r{grant.revision}")
            ]
        return []

    def _screen(self, runs: object) -> tuple[tuple[Run, ...], list[Difference], int]:
        """Shape-valid runs, the shape differences of the rest, and the count submitted.

        Runs once, before any id is hashed, mapped, fingerprinted or bound (1.1).
        """
        if type(runs) is not tuple:
            return (
                (),
                [Difference(Dimension.EVIDENCE_SHAPE, "runs", "tuple", type(runs).__name__)],
                0,
            )
        valid: list[Run] = []
        found: list[Difference] = []
        for position, run in enumerate(runs):
            problems = run_shape(position, run)
            if problems:
                found += problems
            elif type(run) is Run:
                valid.append(run)
        return tuple(valid), found, len(runs)

    def _evidence(
        self, admitted: Admitted, runs: tuple[Run, ...], count: int, misshapen: bool
    ) -> list[Difference]:
        """Compare every shape-valid reproduction with its evaluator records; never guess.

        ``count`` is the number of submitted runs; ``misshapen`` says some were screened
        out, in which case a container problem was already reported.
        """
        if count == 0 and misshapen:
            return []
        if count > self.limits.max_evidence:
            return [
                Difference(
                    Dimension.LIMIT, "runs", f"at most {self.limits.max_evidence}", str(count)
                )
            ]
        found: list[Difference] = []
        if count < self.limits.min_evidence:
            found.append(
                Difference(
                    Dimension.EVIDENCE_COUNT,
                    "runs",
                    f"at least {self.limits.min_evidence}",
                    str(count),
                )  # fmt: skip
            )
        proposal = admitted.proposal
        candidate = proposal.candidate
        failure, _ = self.gate.verified.ledger.get(proposal.run.id)
        consumed = self.gate.verified.gate.consumed
        records: dict[str, EvidenceRecord] = {}
        listed: set[str] = set()
        for run in runs:
            if run.id in listed:
                found.append(
                    Difference(Dimension.EVIDENCE_DISTINCT, run.id, "listed once", "listed twice")
                )
                continue
            listed.add(run.id)
            if run.id == proposal.run.id:
                found.append(
                    Difference(
                        Dimension.EVIDENCE_DISTINCT, run.id, "a reproduction", "the failed run"
                    )
                )
                continue
            try:
                attempt = self.gate.book.get(run.id)
                evidence, _ = self.gate.verified.ledger.get(run.id)
            except LookupError:
                found.append(
                    Difference(Dimension.EVIDENCE_RECORD, run.id, "evaluator records", "none")
                )
                continue
            found += self._claims(run, attempt, evidence)
            if evidence.scope != candidate.procedure.scope or (
                evidence.procedure,
                evidence.revision,
                evidence.digest,
            ) != (candidate.procedure.key, candidate.procedure.revision, candidate.digest):
                found.append(
                    Difference(
                        Dimension.EVIDENCE_REVISION,
                        run.id,
                        _revision(candidate),
                        f"r{evidence.revision} {evidence.digest}",
                    )
                )
            if evidence.role != admitted.base.role:
                found.append(
                    Difference(Dimension.EVIDENCE_ROLE, run.id, admitted.base.role, evidence.role)
                )
            if evidence.release != failure.release:
                found.append(
                    Difference(
                        Dimension.EVIDENCE_RELEASE, run.id, failure.release, evidence.release
                    )
                )
            if run.id in consumed:
                found.append(Difference(Dimension.EVIDENCE_CONSUMED, run.id, "unused", "consumed"))
            records[run.id] = evidence
        found += _distinct(failure, records)
        found += _outcomes(records)
        return found

    @staticmethod
    def _claims(run: Run, attempt: AttemptRecord, evidence: EvidenceRecord) -> list[Difference]:
        if not _integral(run):
            return [
                Difference(
                    Dimension.EVIDENCE_FACT,
                    f"{run.id}.revision",
                    "int",
                    type(run.revision).__name__,
                )
            ]
        claimed, observed = facts_from_run(run), facts_from_record(evidence)
        found: list[Difference] = []
        for name in Facts.__slots__:
            before, after = getattr(observed, name), getattr(claimed, name)
            if before != after:
                dimension = Dimension.EVIDENCE_ROLE if name == "role" else Dimension.EVIDENCE_FACT
                found.append(Difference(dimension, f"{run.id}.{name}", str(before), str(after)))
        if not found and fingerprint(run) != attempt.identity:
            found.append(
                Difference(Dimension.EVIDENCE_IDENTITY, run.id, attempt.identity, fingerprint(run))
            )
        return found

    # refusal records -----------------------------------------------------------
    @staticmethod
    def _bound(admitted: Admitted, runs: tuple[Run, ...], reviewer: object) -> _Binding:
        procedure = admitted.base.procedure
        return _Binding(
            (procedure.scope.tenant, procedure.scope.product, procedure.key),
            admitted.candidate,
            admitted.proposal.run.id,
            procedure.revision,
            runs,
            _name(reviewer),
        )

    def _refuse(
        self,
        stage: Stage,
        differences: tuple[Difference, ...],
        bound: _Binding,
        delegated: Layer | None = None,
        note: str = "",
    ) -> Refusal:
        seals = self.gate.verified.ledger.seals()
        tenant, product, key = bound.subject
        current = None
        if tenant and product and key:
            current = self.catalogue.current(Scope(tenant, product), key)
        evidence = tuple((run.id, seals.get(run.id, "")) for run in bound.runs if type(run) is Run)
        refusal = Refusal(
            sequence=len(self.refusals) + 1,
            stage=stage,
            reason=classify(differences) if differences else Reason.UNCLASSIFIED,
            tenant=tenant,
            product=product,
            procedure=key,
            candidate=bound.candidate,
            base_revision=bound.base,
            current_revision=None if current is None else current.procedure.revision,
            current_digest="" if current is None else current.digest,
            failure=(bound.failed, seals.get(bound.failed, "")),
            evidence=evidence,
            reviewer=bound.reviewer,
            differences=differences,
            delegated=delegated,
            note=note,
        )
        self.refusals.append(refusal)
        return refusal


def _missing(dimension: Dimension, given: object, expected: str) -> Difference:
    """An unknown id; a non-text id is reported by its type and never hashed."""
    if is_id(given) and isinstance(given, str):
        return Difference(dimension, given, expected, "none")
    return Difference(dimension, "id", f"{expected} id", type(given).__name__)


def _name(reviewer: object) -> str:
    return reviewer if isinstance(reviewer, str) else repr(reviewer)


def _distinct(failure: EvidenceRecord, records: Mapping[str, EvidenceRecord]) -> list[Difference]:
    """Repeated datasets (the failure's included) and repeated initial records."""
    found: list[Difference] = []
    datasets: dict[str, list[str]] = defaultdict(list)
    datasets[failure.dataset].append(failure.run)
    initial: dict[str, list[str]] = defaultdict(list)
    for run_id, record in records.items():
        datasets[record.dataset].append(run_id)
        initial[record.initial].append(run_id)
    for value, ids in sorted(datasets.items()):
        if len(ids) > 1:
            found.append(
                Difference(
                    Dimension.EVIDENCE_DISTINCT, f"dataset {value}", "one run", ", ".join(ids)
                )
            )
    for ids in initial.values():
        if len(ids) > 1:
            found.append(
                Difference(
                    Dimension.EVIDENCE_DISTINCT, "initial records", "distinct", ", ".join(ids)
                )
            )
    return found


def _outcomes(records: Mapping[str, EvidenceRecord]) -> list[Difference]:
    """Mixed when some reproductions are verified passes; unsuccessful when none are."""
    if not records:
        return []
    outcomes = {
        run_id: record.verdict is Verdict.VERIFIED and record.status == str(Status.PASSED)
        for run_id, record in records.items()
    }
    observed = ", ".join(f"{run_id} {records[run_id].verdict}" for run_id in sorted(records))
    if not any(outcomes.values()):
        return [Difference(Dimension.OUTCOMES_UNSUCCESSFUL, "runs", "verified passes", observed)]
    if not all(outcomes.values()):
        return [Difference(Dimension.OUTCOMES_MIXED, "runs", "verified passes", observed)]
    return []
