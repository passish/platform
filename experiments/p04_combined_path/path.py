"""The combined Phase 4 replay and repair path (#138): one composition, four bound stages.

``compose`` wires the existing layers once, without changing any of them:

- the #126 ``NumericSession`` learner (bounded numeric search);
- one #134 ``GovernedDecisions`` history per scope, read by the frozen replayer and
  repair gate through ``HistoryView`` and by the integrated pipeline and gate as
  their #120 ``PreReplay``;
- the #127 version 3 ``SnapshotReplay`` over the version 2 ``PlannedReplay`` over the
  integration ``Pipeline`` (#121 resilient replay, #119 evaluator, attempt book);
- the #132 1.1 ``TypedRepairs`` desk and its ``Catalogue`` over the integrated gate,
  which keeps every #111, #119, #120 and integration check;
- evaluator-owned expectations injected only through ``Pipeline(expectations=...)``.

``CombinedReplay`` dispatches a bound order. At the exact history tick it binds the
#134 ``Clearance`` to the order, plan snapshot, revision and attempt, and dispatches
only on ``proceed``. ``CombinedDesk`` wraps the typed desk. At admission, approval and
promotion it clears the candidate again at the current tick, checks that every run
was dispatched here with the plan snapshot the stage needs, unedited and with a
consistent decision, consults the optional #136 role and rejection seam, then runs
the #127 snapshot and planned audits and the #132 desk. Any refusal is a typed
``CombinedRefusal`` and changes nothing else. A refusal of the #132 desk is carried
unchanged. This module has no target vocabulary.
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
)
from experiments.p04_combined_path.seam import Connection, EffectEvidence, objections
from experiments.p04_discovery.port import Application
from experiments.p04_governed_replay.history import GovernedDecisions
from experiments.p04_governed_replay.interface import Clearance, to_replay_decision
from experiments.p04_governed_replay.mapping import repin
from experiments.p04_governed_replay.view import HistoryView
from experiments.p04_integration.attempts import AttemptBook, fingerprint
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
from experiments.p04_promotion.evidence import Ledger
from experiments.p04_promotion.gate import VerifiedGate
from experiments.p04_refusals.catalogue import Catalogue
from experiments.p04_refusals.entry import Admitted, Approved, Promoted, TypedRepairs
from experiments.p04_refusals.mapping import submission_from_document, submission_to_document
from experiments.p04_refusals.model import Limits, Refusal, Submission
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
        clearance: Clearance | None = None,
        typed: Refusal | None = None,
        note: str = "",
    ) -> CombinedRefusal:
        refusal = CombinedRefusal(
            sequence=len(self.refusals) + 1,
            stage=stage,
            tick=tick,
            reference=reference,
            findings=findings,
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
    return (Finding(Guard.CLEARANCE, where, str(Gate.PROCEED), f"{clearance.gate} {reasons}",
                    clearance.holds),)  # fmt: skip


@dataclass(slots=True)
class CombinedReplay:
    """Clearance bound at the exact tick in front of the #127 v3 ``SnapshotReplay``."""

    history: GovernedDecisions
    snapshots: SnapshotReplay
    catalogue: Catalogue
    records: Records
    _dispatches: dict[str, ClearanceBinding] = field(default_factory=dict)
    _edited: set[str] = field(default_factory=set)

    def bind(self, plan: Plan, request: Request) -> PlannedOrder | CombinedRefusal:
        """Bind an order; a planned input equal to a dispatched edit is refused."""
        tick = self.history.now
        found: list[Finding] = []
        overrides = request.overrides if type(request) is Request else ()
        procedure = plan.procedure if type(plan) is Plan else None
        if procedure is not None and isinstance(overrides, tuple):
            for pair in overrides:
                if not (type(pair) is tuple and len(pair) == 2):
                    continue
                slot, value = pair
                if not (type(slot) is str and type(value) is str):
                    continue
                if _edit_key(procedure.scope, procedure.key, slot, value) in self._edited:
                    found.append(Finding(Guard.RESUBMITTED_EDIT, slot, "a planned value",
                                         "a value an operator edit dispatched"))  # fmt: skip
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
        try:
            result = self.snapshots.execute(
                order, plan, app, request, read=read, edit=edit, wrap=wrap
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
        binding = self.records.bind(
            Stage.DISPATCH, tick, clearance, plan, self.catalogue,
            ((run_id, executed.record.seal),), reference, consistent=consistent,
        )  # fmt: skip
        self._dispatches[run_id] = binding
        if edit is not None and result.record.edit is not None:
            procedure = plan.procedure
            self._edited.add(_edit_key(procedure.scope, procedure.key, edit.slot, edit.replacement))
        return Dispatched(result, binding)

    def dispatched(self, run_id: str) -> ClearanceBinding | None:
        return self._dispatches.get(run_id)


@dataclass(slots=True)
class CombinedDesk:
    """Typed clearance and provenance in front of the #132 typed desk at three stages."""

    desk: TypedRepairs
    replay: CombinedReplay
    seam: EffectEvidence | None = None
    _admissions: dict[str, ClearanceBinding] = field(default_factory=dict)
    _approvals: dict[str, ClearanceBinding] = field(default_factory=dict)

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

    # provenance --------------------------------------------------------------
    def _provenance(self, run: Run, role: str, plan: Plan, original: bool) -> list[Finding]:
        """Was ``run`` dispatched here, with ``plan``, unedited and consistent?"""
        binding = self.replay.dispatched(run.id)
        if binding is None:
            return [Finding(Guard.UNBOUND, f"{role} {run.id}", "a combined dispatch", "none")]
        found: list[Finding] = []
        if binding.plan != _plan_digest(plan):
            found.append(Finding(Guard.SNAPSHOT, f"{role} {run.id}", _plan_digest(plan),
                                 binding.plan))  # fmt: skip
        if not binding.consistent:
            found.append(Finding(Guard.TICK, f"{role} {run.id}", "decision equal to clearance",
                                 f"tick {binding.tick} differs"))  # fmt: skip
        planned = self.replay.snapshots.planned.book
        try:
            record = planned.get(run.id)
        except LookupError:
            return [*found, Finding(Guard.UNBOUND, f"{role} {run.id}", "a planned record", "none")]
        if record.edit is not None:
            found.append(Finding(Guard.ASSISTED, f"{role} {run.id}", "no operator edit",
                                 str(record.edit.kind)))  # fmt: skip
        try:
            attempt = self.desk.gate.book.get(run.id)
        except LookupError:
            return found
        if attempt.interventions or (
            not original and attempt.completion is not Completion.AUTONOMOUS
        ):
            if record.edit is None:
                found.append(Finding(Guard.ASSISTED, f"{role} {run.id}", "autonomous",
                                     str(attempt.completion)))  # fmt: skip
        return found

    def _assessed(self, runs: tuple[Run, ...]) -> list[Finding]:
        if self.seam is None:
            return []
        found: list[Finding] = []
        for run in runs:
            try:
                record = self.desk.gate.book.get(run.id)
                evidence, _ = self.desk.gate.verified.ledger.get(run.id)
            except LookupError:
                continue
            assessment = self.seam.assess(record, evidence)
            for where, expected, observed in objections(assessment, run.id):
                found.append(Finding(Guard.EVIDENCE, where, expected, observed))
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

    def _identical(self, runs: tuple[Run, ...]) -> bool:
        """Every run is exactly the run the evaluator recorded (else #132 must refuse)."""
        for run in runs:
            try:
                if fingerprint(run) != self.desk.gate.book.get(run.id).identity:
                    return False
            except LookupError:
                return False
        return True

    def _audit(self, proposal: Proposal, runs: tuple[Run, ...]) -> str:
        """The #127 v3 snapshot and v2 planned audits; '' when both pass."""
        try:
            verified_runs(proposal, runs, self.replay.snapshots)
            audited(proposal, runs, self.replay.snapshots.planned.book)
        except ValueError as error:
            return str(error)
        return ""

    # admission ---------------------------------------------------------------
    def admit(self, components: Submission | Mapping[str, object]) -> Admitted | CombinedRefusal:
        tick = self.history.now
        submission = self._submission(components)
        if submission is None:
            return self._typed(Stage.ADMISSION, tick, "", self.desk.admit(components))
        found: list[Finding] = []
        failed = submission.failed_run
        scope = Scope(submission.tenant, submission.product)
        current = self.desk.catalogue.current(scope, submission.procedure)
        binding = self.replay.dispatched(failed)
        try:
            attempt = self.desk.gate.book.get(failed)
        except LookupError:
            attempt = None
        if binding is None or attempt is None or current is None:
            # an unknown run or subject: the typed desk names it; nothing combined applies
            if binding is None and attempt is not None:
                found.append(Finding(Guard.UNBOUND, f"original failure {failed}",
                                     "a combined dispatch", "none"))  # fmt: skip
            if found:
                return self.records.refuse(Stage.ADMISSION, tick, failed, tuple(found))
            return self._typed(Stage.ADMISSION, tick, failed, self.desk.admit(components))
        run = attempt.run
        original = self.desk.catalogue.known(run.digest) or current
        found += self._provenance(run, "original failure", original, original=True)
        if binding.plan != _plan_digest(current):
            found.append(Finding(Guard.CATALOGUE, f"original failure {failed}",
                                 _plan_digest(current), binding.plan))  # fmt: skip
        diagnosis = diagnose(original, run, self.desk.session)
        target = diagnosis.candidate if isinstance(diagnosis, Proposal) else original
        clearance, held = self._cleared(target, (run,), "candidate")
        found += held
        if found:
            return self.records.refuse(
                Stage.ADMISSION, tick, failed, tuple(found), clearance=clearance
            )
        result = self.desk.admit(components)
        if isinstance(result, Refusal):
            return self._typed(Stage.ADMISSION, tick, failed, result, clearance)
        if _plan_digest(result.proposal.candidate) != _plan_digest(target):
            raise RuntimeError("invariant: the admitted candidate is not the cleared candidate")
        self._admissions[result.id] = self.records.bind(
            Stage.ADMISSION, tick, clearance, result.proposal.candidate, self.desk.catalogue,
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
        clearance, findings = self._stage(admitted.proposal, runs)
        found += findings
        if found:
            return self.records.refuse(
                Stage.APPROVAL, tick, admission, tuple(found), clearance=clearance
            )
        if self._identical(runs):
            note = self._audit(admitted.proposal, runs)
            if note:
                finding = Finding(Guard.DELEGATED, admission, "#127 audits pass", "refused")
                return self.records.refuse(Stage.APPROVAL, tick, admission, (finding,),
                                           clearance=clearance, note=note)  # fmt: skip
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
        clearance, findings = self._stage(admitted.proposal, runs)
        found += findings
        if found:
            return self.records.refuse(
                Stage.PROMOTION, tick, approval, tuple(found), clearance=clearance
            )
        if self._identical(runs):
            note = self._audit(admitted.proposal, runs)
            if note:
                finding = Finding(Guard.DELEGATED, approval, "#127 audits pass", "refused")
                return self.records.refuse(Stage.PROMOTION, tick, approval, (finding,),
                                           clearance=clearance, note=note)  # fmt: skip
        candidate = admitted.proposal.candidate
        result = self.desk.promote(approval, runs)
        if isinstance(result, Refusal):
            return self._typed(Stage.PROMOTION, tick, approval, result, clearance)
        self.records.bind(
            Stage.PROMOTION, tick, clearance, candidate, self.desk.catalogue,
            self._seals(runs), approval,
        )  # fmt: skip
        return result

    def _stage(self, proposal: Proposal, runs: tuple[Run, ...]) -> tuple[Clearance, list[Finding]]:
        """Combined guards shared by approval and promotion; read-only."""
        found = self._provenance(proposal.run, "original failure", proposal.plan, original=True)
        for run in dict.fromkeys(runs):
            found += self._provenance(run, "reproduction", proposal.candidate, original=False)
        found += self._assessed(runs)
        clearance, held = self._cleared(proposal.candidate, runs, "candidate")
        return clearance, found + held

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

    Each plan must already carry the history's current pins (``repin``). The learner
    never receives ``expectations``; only the evaluator's pipeline does.
    """
    if not isinstance(session, NumericSession):
        raise ValueError("the combined path uses the bounded numeric learner")
    if not isinstance(history, GovernedDecisions) or history.scope != session.scope:
        raise ValueError("one governed history for the session's scope is required")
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
    replay = CombinedReplay(history, snapshots, catalogue, Records())
    desk = CombinedDesk(TypedRepairs(gate, session, catalogue, limits or Limits()), replay, seam)
    return CombinedPath(
        session, history, view, replayer, pipeline, ledger, book, grants, operators, gate,
        catalogue, replay, desk,
    )  # fmt: skip
