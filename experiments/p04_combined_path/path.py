"""The combined Phase 4 replay and repair path (#138): one composition, four bound stages.

``compose`` wires the existing layers once, without changing any of them:

- the #126 ``NumericSession`` learner, whose own knowledge backs the one history;
- one #134 ``GovernedDecisions`` history per scope, read by the frozen replayer and
  repair gate through ``HistoryView`` and by the integrated pipeline and gate as their
  #120 ``PreReplay``;
- the #127 version 3 ``SnapshotReplay`` over the version 2 ``PlannedReplay`` over the
  integration ``Pipeline`` (#121 resilient replay, #119 evaluator, attempt book);
- the #132 1.1 ``TypedRepairs`` desk and its ``Catalogue`` over the integrated gate,
  which keeps every #111, #119, #120 and integration check;
- evaluator-owned expectations, injected only through ``Pipeline(expectations=...)``;
- an evaluator-side ``EffectEvidence`` adapter, injected through the seam.

Stage precedence at admission, approval and promotion:

1. A malformed input or an unknown admission or approval goes straight to the #132
   desk, which records its own typed refusal.
2. Combined findings are collected: provenance of every run, the catalogue snapshot,
   the evaluator assessment (approval and promotion) and the #134 clearance now.
   Only when none of them fired, the #127 snapshot and planned audits run as a
   backstop (``delegated``, always ``unclassified``).
3. The #132 checks are previewed without mutation: a throwaway desk at admission and
   the desk's own typed comparisons at approval and promotion.
4. With any combined finding, the stage refuses. Its reason is one #132 class only
   when every observation falls in that class, and ``ambiguous`` otherwise. Combined
   guards have no prereg-3 class and count as ``unclassified``.
5. Otherwise the #132 desk runs for real. Its refusal is carried unchanged.

Every refusal is a ``CombinedRefusal`` and changes nothing else. Combined guards cover
only what the #132 checks cannot observe, so a single prereg-3 defect keeps its own
reason. Nothing here reads a message, a case id, a scenario name, an expected answer or
a caller flag. This module has no target vocabulary and imports no evaluator package.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from experiments.p04_clarification.gate import Gate
from experiments.p04_combined_path.model import (
    ClearanceBinding,
    CombinedRefusal,
    Finding,
    Guard,
    Stage,
    combined_reason,
)
from experiments.p04_combined_path.seam import (
    EVALUATOR_ERROR,
    Connection,
    EffectEvidence,
    Expected,
    commitment_problems,
    objections,
)
from experiments.p04_discovery.port import Application
from experiments.p04_governed_replay.history import GovernedDecisions
from experiments.p04_governed_replay.interface import Clearance, to_replay_decision
from experiments.p04_governed_replay.mapping import repin
from experiments.p04_governed_replay.view import HistoryView
from experiments.p04_integration.attempts import AttemptBook, AttemptRecord, fingerprint
from experiments.p04_integration.gate import IntegratedGate
from experiments.p04_integration.pipeline import Held, Pipeline
from experiments.p04_learning.claims import Scope
from experiments.p04_numeric_discovery.session import NumericSession
from experiments.p04_operator_edit.edit import Edit, Operators
from experiments.p04_operator_edit.planned import PlannedOrder
from experiments.p04_operator_edit.planned_replay import PlannedExecution, PlannedReplay, audited
from experiments.p04_operator_edit.snapshot import (
    plan_snapshot,
    same_typed_request,
    snapshot_differences,
    snapshot_digest,
)
from experiments.p04_operator_edit.snapshot_replay import PlanBinding, SnapshotReplay, verified_runs
from experiments.p04_promotion.authority import Grants
from experiments.p04_promotion.evidence import EvidenceRecord, Ledger, Verdict
from experiments.p04_promotion.gate import VerifiedGate
from experiments.p04_refusals.catalogue import Catalogue
from experiments.p04_refusals.entry import Admitted, Approved, Promoted, TypedRepairs
from experiments.p04_refusals.mapping import submission_from_document, submission_to_document
from experiments.p04_refusals.model import (
    Difference,
    Dimension,
    Limits,
    Reason,
    Refusal,
    Submission,
    classify,
)
from experiments.p04_refusals.shape import is_id, run_shape, submission_shape
from experiments.p04_replay.evaluation.expectations import Expectation
from experiments.p04_replay.evaluation.recorder import Snapshot
from experiments.p04_replay.plan import Plan
from experiments.p04_replay.repair import Gate as RepairGate
from experiments.p04_replay.repair import Proposal, diagnose
from experiments.p04_replay.replay import Replayer, Request, Run
from experiments.p04_resilient_replay.attempt import Completion
from experiments.p04_resilient_replay.resilient import ResilientReplayer

__all__ = [
    "CombinedDesk",
    "CombinedPath",
    "CombinedReplay",
    "Dispatched",
    "Records",
    "Withheld",
    "compose",
]


def _plan_digest(plan: Plan) -> str:
    return snapshot_digest(plan_snapshot(plan))


def _edit_key(scope: Scope, procedure: str, slot: str, value: str) -> str:
    """Evaluator-private key of one dispatched replacement; never written to a record."""
    text = "\x1f".join((scope.tenant, scope.product, procedure, slot, value))
    return hashlib.sha256(text.encode()).hexdigest()


def _preview(differences: tuple[Difference, ...]) -> Reason | None:
    return classify(differences) if differences else None


@dataclass(slots=True)
class Records:
    """Append-only clearance bindings and combined refusals shared by all stages."""

    bindings: list[ClearanceBinding] = field(default_factory=list)
    refusals: list[CombinedRefusal] = field(default_factory=list)

    def bind(
        self,
        stage: Stage,
        tick: int,
        clearance: Clearance,
        plan: Plan,
        catalogue: Catalogue,
        attempts: tuple[tuple[str, str], ...],
        reference: str,
        *,
        consistent: bool = True,
        observations: str = "",
    ) -> ClearanceBinding:
        procedure = plan.procedure
        current = catalogue.current(procedure.scope, procedure.key)
        binding = ClearanceBinding(
            sequence=len(self.bindings) + 1,
            stage=stage,
            tick=tick,
            clearance=clearance,
            plan=_plan_digest(plan),
            procedure=procedure.key,
            revision=procedure.revision,
            digest=plan.digest,
            catalogue=None if current is None else (current.procedure.revision, current.digest),
            attempts=attempts,
            reference=reference,
            consistent=consistent,
            observations=observations,
        )
        self.bindings.append(binding)
        return binding

    def refuse(
        self,
        stage: Stage,
        tick: int,
        reference: str,
        findings: tuple[Finding, ...],
        *,
        preview: tuple[Difference, ...] = (),
        preview_reason: Reason | None = None,
        clearance: Clearance | None = None,
        typed: Refusal | None = None,
        note: str = "",
    ) -> CombinedRefusal:
        if typed is not None:
            reason = typed.reason
        else:
            reason = combined_reason(findings, preview_reason or _preview(preview))
        refusal = CombinedRefusal(
            sequence=len(self.refusals) + 1,
            stage=stage,
            tick=tick,
            reference=reference,
            findings=findings,
            reason=reason,
            preview=preview,
            clearance=clearance,
            typed=typed,
            note=note,
        )
        self.refusals.append(refusal)
        return refusal


@dataclass(frozen=True, slots=True)
class Withheld:
    """#134 paused or refused at dispatch; nothing reached the target."""

    binding: ClearanceBinding


@dataclass(frozen=True, slots=True)
class Dispatched:
    execution: PlannedExecution
    binding: ClearanceBinding


def _clearance_finding(clearance: Clearance, where: str) -> tuple[Finding, ...]:
    if clearance.gate is Gate.PROCEED:
        return ()
    reasons = ", ".join(sorted({str(h.reason) for h in clearance.holds}))
    observed = f"{clearance.gate} {reasons}"
    return (Finding(Guard.CLEARANCE, where, str(Gate.PROCEED), observed, clearance.holds),)


@dataclass(slots=True)
class CombinedReplay:
    """Clearance bound at the exact tick in front of the #127 v3 ``SnapshotReplay``."""

    history: GovernedDecisions
    snapshots: SnapshotReplay
    catalogue: Catalogue
    records: Records
    seam: EffectEvidence | None = None
    _dispatches: dict[str, ClearanceBinding] = field(default_factory=dict)
    _edited: set[str] = field(default_factory=set)

    def _resubmitted(self, plan: object, overrides: object) -> list[Finding]:
        """Planned inputs equal to a replacement an operator edit dispatched (exact match)."""
        if type(plan) is not Plan or not isinstance(overrides, tuple):
            return []
        procedure = plan.procedure
        found: list[Finding] = []
        for pair in overrides:
            if not (type(pair) is tuple and len(pair) == 2):
                continue
            slot, value = pair
            if type(slot) is str and type(value) is str:
                if _edit_key(procedure.scope, procedure.key, slot, value) in self._edited:
                    found.append(Finding(Guard.RESUBMITTED_EDIT, slot, "a planned value",
                                         "a value an operator edit dispatched"))  # fmt: skip
        return found

    def bind(self, plan: Plan, request: Request) -> PlannedOrder | CombinedRefusal:
        """Bind an order; a planned input equal to a dispatched edit is refused."""
        tick = self.history.now
        overrides = request.overrides if type(request) is Request else ()
        found = self._resubmitted(plan, overrides)
        if found:
            return self.records.refuse(Stage.DISPATCH, tick, "", tuple(found))
        try:
            return self.snapshots.bind(plan, request)
        except ValueError as error:
            finding = Finding(Guard.DELEGATED, "bind", "a bound order", "refused")
            return self.records.refuse(Stage.DISPATCH, tick, "", (finding,), note=str(error))

    def _binding(self, order: object) -> PlanBinding | None:
        if type(order) is not PlannedOrder:
            return None
        return next((b for b in self.snapshots.bindings() if b.order == order.id), None)

    def check(self, order: PlannedOrder, plan: Plan, request: Request) -> tuple[Finding, ...]:
        """Typed, read-only pre-dispatch checks; values are never named."""
        binding = self._binding(order)
        if binding is None:
            return (Finding(Guard.UNBOUND, "order", "an order bound here", "none"),)
        found: list[Finding] = []
        try:
            stored = self.snapshots.planned.book.registered(order)
        except ValueError:
            return (Finding(Guard.UNBOUND, binding.order, "the registered order", "altered"),)
        try:
            current = plan_snapshot(plan)
        except ValueError:
            current = ""
        if current != binding.snapshot:
            fields = snapshot_differences(binding.snapshot, current) if current else ["types"]
            found.append(Finding(Guard.SNAPSHOT, binding.order, "the bound plan snapshot",
                                 ", ".join(fields)))  # fmt: skip
        if not same_typed_request(request, stored.request()):
            found.append(Finding(Guard.REQUEST, binding.order, "the order baseline", "differs"))
        # an order bound before an edit may not carry the edited value either
        found += self._resubmitted(plan, stored.request().overrides)
        return tuple(found)

    def dispatch(
        self,
        order: PlannedOrder,
        plan: Plan,
        app: Application,
        request: Request,
        *,
        read: Callable[[], Snapshot],
        edit: Edit | None = None,
        wrap: Callable[[Application], Application] | None = None,
    ) -> Dispatched | Withheld | CombinedRefusal:
        tick = self.history.now
        reference = order.id if type(order) is PlannedOrder else ""
        found = self.check(order, plan, request)
        if found:
            return self.records.refuse(Stage.DISPATCH, tick, reference, found)
        clearance = self.history.clear(plan, request)
        if clearance.gate is not Gate.PROCEED:
            binding = self.records.bind(
                Stage.DISPATCH, tick, clearance, plan, self.catalogue, (), reference
            )
            return Withheld(binding)
        if self.snapshots.planned.book.executed(order):
            finding = Finding(Guard.DELEGATED, reference, "an unexecuted order", "executed")
            return self.records.refuse(
                Stage.DISPATCH, tick, reference, (finding,), clearance=clearance
            )
        # the evaluator's own instruments sit below the pipeline's recorder
        target = self.seam.instrument(plan, request, app, read) if self.seam else app
        try:
            result = self.snapshots.execute(
                order, plan, target, request, read=read, edit=edit, wrap=wrap
            )
        except ValueError as error:
            finding = Finding(Guard.DELEGATED, reference, "a dispatched order", "refused")
            return self.records.refuse(
                Stage.DISPATCH, tick, reference, (finding,), clearance=clearance, note=str(error)
            )
        if isinstance(result, Held):
            binding = self.records.bind(
                Stage.DISPATCH, tick, clearance, plan, self.catalogue, (), reference,
                consistent=False,
            )  # fmt: skip
            return Withheld(binding)
        executed = result.executed
        consistent = self.history.now == tick and executed.decision == to_replay_decision(clearance)
        run_id = executed.attempt.run.id
        observations = self._committed(executed.record, executed.evidence, plan)
        binding = self.records.bind(
            Stage.DISPATCH, tick, clearance, plan, self.catalogue,
            ((run_id, executed.record.seal),), reference, consistent=consistent,
            observations=observations,
        )  # fmt: skip
        self._dispatches[run_id] = binding
        if edit is not None and result.record.edit is not None:
            procedure = plan.procedure
            self._edited.add(_edit_key(procedure.scope, procedure.key, edit.slot, edit.replacement))
        return Dispatched(result, binding)

    def _committed(self, record: AttemptRecord, evidence: EvidenceRecord, plan: Plan) -> str:
        """The evaluator's observation digest for this run, or "" if it does not bind.

        Asked once, when dispatch completes and before any assessment exists. The
        commitment must name this run, its seal, the dispatched plan snapshot and the
        sealed initial records; otherwise no binding is kept and every later approval
        or promotion that relies on the run refuses.
        """
        if self.seam is None:
            return ""
        commitment = self.seam.commit(record, evidence)
        expected = Expected(record.run.id, record.seal, _plan_digest(plan), evidence.initial,
                            evidence.verdict, "")  # fmt: skip
        if commitment is None or commitment_problems(commitment, expected):
            return ""
        return commitment.observations

    def dispatched(self, run_id: str) -> ClearanceBinding | None:
        return self._dispatches.get(run_id)


@dataclass(slots=True)
class CombinedDesk:
    """Typed clearance, provenance and evaluator evidence in front of the #132 desk."""

    desk: TypedRepairs
    replay: CombinedReplay
    _admissions: dict[str, ClearanceBinding] = field(default_factory=dict)
    _approvals: dict[str, ClearanceBinding] = field(default_factory=dict)

    @property
    def seam(self) -> EffectEvidence | None:
        return self.replay.seam

    @property
    def connection(self) -> Connection:
        return Connection.UNCONNECTED if self.seam is None else Connection.CONNECTED

    @property
    def history(self) -> GovernedDecisions:
        return self.replay.history

    @property
    def records(self) -> Records:
        return self.replay.records

    def state(self) -> tuple[object, ...]:
        """Everything a combined refusal must leave unchanged (refusal logs excluded)."""
        return (
            *self.desk.state(),
            self.history.now,
            self.history.log,
            len(self.replay.snapshots.planned.book.records()),
            tuple(sorted(self._admissions)),
            tuple(sorted(self._approvals)),
            len(self.records.bindings),
        )

    # provenance and evidence -------------------------------------------------
    def _provenance(self, run: Run, role: str, plan: Plan) -> list[Finding]:
        """Was ``run`` dispatched here, with ``plan``, unedited and consistent?

        A run of another procedure revision is left to #132 (``evidence_revision`` or
        ``original_not_current``); only a snapshot difference under the same digest,
        which #132 cannot observe, is a ``snapshot`` finding.
        """
        where = f"{role} {run.id}"
        binding = self.replay.dispatched(run.id)
        if binding is None:
            return [Finding(Guard.UNBOUND, where, "a combined dispatch", "none")]
        found: list[Finding] = []
        if binding.digest == plan.digest and binding.plan != _plan_digest(plan):
            found.append(Finding(Guard.SNAPSHOT, where, _plan_digest(plan), binding.plan))
        if not binding.consistent:
            found.append(Finding(Guard.TICK, where, "decision equal to clearance",
                                 f"tick {binding.tick} differs"))  # fmt: skip
        try:
            record = self.replay.snapshots.planned.book.get(run.id)
        except LookupError:
            return [*found, Finding(Guard.UNBOUND, where, "a planned record", "none")]
        if record.edit is not None:
            found.append(Finding(Guard.ASSISTED, where, "no operator edit",
                                 str(record.edit.kind)))  # fmt: skip
            return found
        try:
            attempt = self.desk.gate.book.get(run.id)
        except LookupError:
            return found
        # an incomplete or failed attempt is an outcome that #132 classifies, not assistance
        if attempt.interventions or attempt.completion is Completion.ASSISTED:
            found.append(Finding(Guard.ASSISTED, where, "autonomous", str(attempt.completion)))
        return found

    def _assessed(self, proposal: Proposal, runs: tuple[Run, ...], role: str) -> list[Finding]:
        """Evaluator-backed assessment of every reproduction #132 would count as a pass.

        Runs whose sealed verdict is not ``verified`` or whose observed role is not the
        candidate role are left to #132 (outcomes and ``evidence_role``), so a single
        prereg-3 defect keeps its reason. A missing seam refuses every approval. Only
        the ``assess`` call is guarded: if it raises, that run gets an ``evaluator_error``
        evidence finding with the exception as its cause, and nothing else changes.
        """
        if self.seam is None:
            return [Finding(Guard.EVIDENCE, "seam", str(Connection.CONNECTED),
                            str(Connection.UNCONNECTED))]  # fmt: skip
        found: list[Finding] = []
        seals = self.desk.gate.verified.ledger.seals()
        for run in dict.fromkeys(runs):
            binding = self.replay.dispatched(run.id)
            if binding is None or run.id == proposal.run.id:
                continue
            try:
                record = self.desk.gate.book.get(run.id)
                evidence, _ = self.desk.gate.verified.ledger.get(run.id)
            except LookupError:
                continue
            if evidence.verdict is not Verdict.VERIFIED or evidence.role != role:
                continue
            expected = Expected(run.id, seals.get(run.id, ""), binding.plan, evidence.initial,
                                evidence.verdict, binding.observations)  # fmt: skip
            try:
                assessment = self.seam.assess(record, evidence)
            except Exception as error:  # noqa: BLE001 - the evaluator boundary fails closed
                found.append(Finding(Guard.EVIDENCE, f"{run.id}.assessment",
                                     "an evaluator assessment", EVALUATOR_ERROR,
                                     cause=f"{type(error).__name__}: {error}"))  # fmt: skip
                continue
            for where, want, got in objections(assessment, expected):
                found.append(Finding(Guard.EVIDENCE, where, want, got))
        return found

    def _cleared(
        self, plan: Plan, runs: tuple[Run, ...], where: str
    ) -> tuple[Clearance, list[Finding]]:
        """Clear ``plan`` now for each distinct request; the first non-proceed is kept."""
        requests = list(dict.fromkeys(run.request for run in runs)) or [
            Request(plan.procedure.scope, plan.role, plan.demonstration_dataset)
        ]
        first: Clearance | None = None
        found: list[Finding] = []
        for request in requests:
            clearance = self.history.clear(plan, request)
            if first is None or (first.gate is Gate.PROCEED and clearance.gate is not Gate.PROCEED):
                first = clearance
            found += _clearance_finding(clearance, where)
        assert first is not None
        return first, found

    def _seals(self, runs: tuple[Run, ...]) -> tuple[tuple[str, str], ...]:
        seals = self.desk.gate.verified.ledger.seals()
        return tuple((run.id, seals.get(run.id, "")) for run in runs)

    @staticmethod
    def _screened(runs: object) -> bool:
        return (
            type(runs) is tuple
            and bool(runs)
            and all(not run_shape(i, run) and type(run) is Run for i, run in enumerate(runs))
        )

    def _identical(self, proposal: Proposal, runs: tuple[Run, ...]) -> bool:
        """Every run is exactly the run the evaluator recorded (else #132 must refuse)."""
        for run in (proposal.run, *runs):
            try:
                if fingerprint(run) != self.desk.gate.book.get(run.id).identity:
                    return False
            except LookupError:
                return False
        return True

    def _audit(self, proposal: Proposal, runs: tuple[Run, ...], where: str) -> list[Finding]:
        """The #127 v3 snapshot and v2 planned audits, before #132; read-only."""
        if not self._identical(proposal, runs):
            return []
        try:
            verified_runs(proposal, runs, self.replay.snapshots)
            audited(proposal, runs, self.replay.snapshots.planned.book)
        except ValueError:
            return [Finding(Guard.DELEGATED, where, "#127 audits pass", "refused")]
        return []

    # non-mutating #132 previews ------------------------------------------------
    def _throwaway(self) -> TypedRepairs:
        """A desk over the same read-only records; its own maps absorb any write."""
        d = self.desk
        return TypedRepairs(
            d.gate, d.session, d.catalogue, d.limits, dict(d.admissions), dict(d.approvals)
        )

    def _approval_preview(
        self, admitted: Admitted, reviewer: str, runs: tuple[Run, ...]
    ) -> tuple[Difference, ...]:
        """The #132 approval's typed comparisons, without the delegated frozen call."""
        d = self.desk
        valid, shapes, count = d._screen(runs)
        current = d._current(admitted)
        found = d._staleness(admitted, current) + d._authority(admitted, reviewer, None)
        found += shapes + d._evidence(admitted, valid, count, bool(shapes))
        return tuple(found)

    def _promotion_preview(
        self, approved: Approved, admitted: Admitted, runs: tuple[Run, ...]
    ) -> tuple[Difference, ...]:
        """The #132 promotion's typed comparisons, without the delegated frozen call."""
        d = self.desk
        valid, shapes, count = d._screen(runs)
        current = d._current(admitted)
        found = d._staleness(admitted, current)
        found += d._authority(admitted, approved.approval.reviewer, approved.approval.grant)
        found += shapes
        submitted = sorted(run.id for run in valid)
        if submitted != sorted(approved.runs) or len(submitted) != count:
            expected = ", ".join(sorted(approved.runs))
            found.append(
                Difference(Dimension.APPROVAL, approved.id, expected, ", ".join(submitted))
            )
        seals = d.gate.verified.ledger.seals()
        for run_id, seal in approved.seals:
            if seals.get(run_id) != seal:
                found.append(
                    Difference(Dimension.EVIDENCE_SEAL, run_id, seal, seals.get(run_id, ""))
                )
        found += d._evidence(admitted, valid, count, bool(shapes))
        return tuple(found)

    # admission ---------------------------------------------------------------
    def admit(self, components: Submission | Mapping[str, object]) -> Admitted | CombinedRefusal:
        tick = self.history.now
        submission = self._submission(components)
        if submission is None:
            return self._typed(Stage.ADMISSION, tick, "", self.desk.admit(components))
        failed = submission.failed_run
        scope = Scope(submission.tenant, submission.product)
        current = self.desk.catalogue.current(scope, submission.procedure)
        try:
            attempt = self.desk.gate.book.get(failed)
        except LookupError:
            attempt = None
        if attempt is None or current is None:
            # an unknown run or subject: the #132 desk names it
            return self._typed(Stage.ADMISSION, tick, failed, self.desk.admit(components))
        preview = self._throwaway().admit(components)
        run = attempt.run
        original = self.desk.catalogue.known(run.digest) or current
        found = self._provenance(run, "original failure", original)
        binding = self.replay.dispatched(failed)
        if (
            binding is not None
            and binding.digest == current.digest
            and binding.plan != _plan_digest(current)
        ):
            found.append(Finding(Guard.CATALOGUE, f"original failure {failed}",
                                 _plan_digest(current), binding.plan))  # fmt: skip
        if isinstance(preview, Admitted):
            candidate = preview.proposal.candidate
        else:
            diagnosis = diagnose(original, run, self.desk.session)
            candidate = diagnosis.candidate if isinstance(diagnosis, Proposal) else original
        clearance, held = self._cleared(candidate, (run,), "candidate")
        found += held
        if found:
            refused = preview if isinstance(preview, Refusal) else None
            return self.records.refuse(
                Stage.ADMISSION, tick, failed, tuple(found),
                preview=refused.differences if refused else (),
                preview_reason=refused.reason if refused else None,
                clearance=clearance,
            )  # fmt: skip
        result = self.desk.admit(components)
        if isinstance(result, Refusal):
            return self._typed(Stage.ADMISSION, tick, failed, result, clearance)
        if _plan_digest(result.proposal.candidate) != _plan_digest(candidate):
            # the throwaway desk read the same records; a difference is a defect here
            raise RuntimeError("invariant: the admitted candidate is not the cleared candidate")
        self._admissions[result.id] = self.records.bind(
            Stage.ADMISSION, tick, clearance, candidate, self.desk.catalogue,
            self._seals((run,)), result.id,
        )  # fmt: skip
        return result

    @staticmethod
    def _submission(components: object) -> Submission | None:
        if isinstance(components, Submission):
            if submission_shape(components):
                return None
            parsed = submission_from_document(submission_to_document(components))
        elif isinstance(components, Mapping):
            parsed = submission_from_document(components)
        else:
            return None
        return parsed if isinstance(parsed, Submission) else None

    # approval and promotion --------------------------------------------------
    def approve(
        self, admission: str, reviewer: str, runs: tuple[Run, ...]
    ) -> Approved | CombinedRefusal:
        tick = self.history.now
        admitted = self.desk.admissions.get(admission) if is_id(admission) else None
        if admitted is None or not self._screened(runs):
            return self._typed(Stage.APPROVAL, tick, _ref(admission),
                               self.desk.approve(admission, reviewer, runs))  # fmt: skip
        found: list[Finding] = []
        if admission not in self._admissions:
            found.append(Finding(Guard.STAGE_ORDER, admission, "a combined admission", "none"))
        clearance, findings = self._stage(admitted, runs, admission)
        found += findings
        if found:
            preview = self._approval_preview(admitted, reviewer, runs)
            return self.records.refuse(
                Stage.APPROVAL, tick, admission, tuple(found), preview=preview,
                clearance=clearance,
            )  # fmt: skip
        result = self.desk.approve(admission, reviewer, runs)
        if isinstance(result, Refusal):
            return self._typed(Stage.APPROVAL, tick, admission, result, clearance)
        self._approvals[result.id] = self.records.bind(
            Stage.APPROVAL, tick, clearance, admitted.proposal.candidate, self.desk.catalogue,
            self._seals(runs), result.id,
        )  # fmt: skip
        return result

    def promote(self, approval: str, runs: tuple[Run, ...]) -> Promoted | CombinedRefusal:
        tick = self.history.now
        approved = self.desk.approvals.get(approval) if is_id(approval) else None
        if approved is None or not self._screened(runs):
            return self._typed(Stage.PROMOTION, tick, _ref(approval),
                               self.desk.promote(approval, runs))  # fmt: skip
        admitted = self.desk.admissions[approved.admission]
        found: list[Finding] = []
        if approval not in self._approvals:
            found.append(Finding(Guard.STAGE_ORDER, approval, "a combined approval", "none"))
        clearance, findings = self._stage(admitted, runs, approval)
        found += findings
        if found:
            preview = self._promotion_preview(approved, admitted, runs)
            return self.records.refuse(
                Stage.PROMOTION, tick, approval, tuple(found), preview=preview,
                clearance=clearance,
            )  # fmt: skip
        candidate = admitted.proposal.candidate
        result = self.desk.promote(approval, runs)
        if isinstance(result, Refusal):
            return self._typed(Stage.PROMOTION, tick, approval, result, clearance)
        self.records.bind(
            Stage.PROMOTION, tick, clearance, candidate, self.desk.catalogue,
            self._seals(runs), approval,
        )  # fmt: skip
        return result

    def _stage(
        self, admitted: Admitted, runs: tuple[Run, ...], where: str
    ) -> tuple[Clearance, list[Finding]]:
        """Combined guards shared by approval and promotion; read-only."""
        proposal = admitted.proposal
        found = self._provenance(proposal.run, "original failure", proposal.plan)
        for run in dict.fromkeys(runs):
            if run.id != proposal.run.id:
                found += self._provenance(run, "reproduction", proposal.candidate)
        found += self._assessed(proposal, runs, admitted.base.role)
        clearance, held = self._cleared(proposal.candidate, runs, "candidate")
        found += held
        if not found:
            # a backstop for what the combined guards did not observe; still before #132
            found += self._audit(proposal, runs, where)
        return clearance, found

    def _typed(
        self,
        stage: Stage,
        tick: int,
        reference: str,
        result: Admitted | Approved | Promoted | Refusal,
        clearance: Clearance | None = None,
    ) -> CombinedRefusal:
        if not isinstance(result, Refusal):
            raise RuntimeError("invariant: the typed desk accepted input the screen rejected")
        finding = Finding(Guard.TYPED, str(result.stage), "accepted", str(result.reason))
        return self.records.refuse(
            stage, tick, reference, (finding,), clearance=clearance, typed=result
        )

    def bindings(self, stage: Stage | None = None) -> tuple[ClearanceBinding, ...]:
        return tuple(b for b in self.records.bindings if stage is None or b.stage is stage)


def _ref(value: object) -> str:
    return value if is_id(value) and isinstance(value, str) else ""


@dataclass(slots=True)
class CombinedPath:
    """Every layer of one composition, exposed read-only for evaluators and tests."""

    session: NumericSession
    history: GovernedDecisions
    view: HistoryView
    replayer: Replayer
    pipeline: Pipeline
    ledger: Ledger
    book: AttemptBook
    grants: Grants
    operators: Operators
    gate: IntegratedGate
    catalogue: Catalogue
    replay: CombinedReplay
    desk: CombinedDesk


def compose(
    session: NumericSession,
    history: GovernedDecisions,
    plans: tuple[Plan, ...],
    *,
    expectations: Mapping[str, Expectation],
    limits: Limits | None = None,
    seam: EffectEvidence | None = None,
) -> CombinedPath:
    """Wire one combined path. ``plans`` become the catalogue's first revisions.

    ``history`` must be built over this learner's own knowledge object, not merely one
    of the same scope. Each plan must already carry the history's current pins. The
    learner never receives ``expectations``; only the evaluator's pipeline does.
    Without ``seam``, dispatch works but approval and promotion always refuse.
    """
    if not isinstance(session, NumericSession):
        raise ValueError("the combined path uses the bounded numeric learner")
    if not isinstance(history, GovernedDecisions):
        raise ValueError("one governed history is required")
    # GovernedDecisions exposes no accessor; its slot is pinned by its own manifest
    if getattr(history, "_knowledge", None) is not session.knowledge:
        raise ValueError("the governed history must use this learner's own knowledge")
    if not isinstance(expectations, Mapping):
        raise ValueError("expectations must be the evaluator's mapping")
    view = HistoryView(history)
    replayer = Replayer(view, frozenset(item.dataset for item in session.evidence()))
    ledger, book, grants, operators = Ledger(), AttemptBook(), Grants(), Operators()
    verified = VerifiedGate(RepairGate(view), ledger, grants)
    gate = IntegratedGate(verified, book, history)
    pipeline = Pipeline(history, ResilientReplayer(replayer), ledger, book, expectations)
    catalogue = Catalogue()
    for plan in plans:
        if plan != repin(plan, history):
            raise ValueError("catalogue plans must carry the history's current pins")
        catalogue.register(plan)
    snapshots = SnapshotReplay(PlannedReplay(pipeline, operators))
    replay = CombinedReplay(history, snapshots, catalogue, Records(), seam)
    desk = CombinedDesk(TypedRepairs(gate, session, catalogue, limits or Limits()), replay)
    return CombinedPath(
        session, history, view, replayer, pipeline, ledger, book, grants, operators, gate,
        catalogue, replay, desk,
    )  # fmt: skip
