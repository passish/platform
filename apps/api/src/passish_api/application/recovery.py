"""BC12 reconciliation of uncertain effects (#46).

An assignment generation becomes uncertain when it may have reached the target
without a settled outcome: a lost response, an engine termination, a crash after the
submission intent, or a lease that expired after sending. ``RecoveryService`` settles
it from the target's own records, independently of the original worker, engine and
callbacks, and never submits anything.

One round:

1. Under the assignment's row lock, record the round (the reconciler's intent)
   and commit before the target is contacted.
2. Without any database lock, ask the target. A fencing target first refuses,
   durably and atomically, submissions of the key from this generation and older
   ones, then looks the key up. A timeout or error is inconclusive.
3. Under the row lock again, after reading the clock, recheck that the same
   generation is still uncertain, then authority, stop requests and the deadline
   and attempt bounds. Then, in one transaction, finish the round, settle or keep
   the assignment, resolve the submission intent, release the retained hold once,
   and write the mission history and outbox entry.

PRESENT completes the work once. ABSENT settles it only with a proof that the old
submission can no longer commit: the target fenced the generation, or no live
submission intent exists and the generation's dispatch mapping records the guarded
submission path, on which nothing submits without an intent (#73). An external or
unknown path, a missing mapping and a mapping recorded before #73 never support
``no_intent``; neither does pod disappearance, lease expiry or any caller input.
The work is then retried within the original bounds, or cancelled
if a stop or lost authority forbids another submission. An unproven absence, an
inconclusive lookup, a missing acknowledgement or an engine termination keeps the
work uncertain, blocks a recovering mission and retains the hold. A retry is only
made eligible. Admission must claim it again, reserving budget and taking a new
fenced generation with the same operation key.
"""

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Protocol
from uuid import UUID, uuid4

from passish_api.application.admission import AdmissionService, AdmissionTransaction, Scoped
from passish_api.application.mission_contract import Json
from passish_api.application.registration_contract import ContractError
from passish_api.application.runtime import RuntimeTransaction, Submission, TargetUncertain
from passish_api.domain.assignment import Assignment, AssignmentStatus, Proof
from passish_api.domain.mission import MissionRef, MissionScope, MissionState, Reconciliation
from passish_api.domain.registry import ErrorCode


class Decision(StrEnum):
    COMPLETED = "completed"
    RETRY = "retry"
    FAILED = "failed"
    CANCELLED = "cancelled"
    BLOCKED = "blocked"
    SUPERSEDED = "superseded"


DECISIONS = {
    AssignmentStatus.COMPLETED: Decision.COMPLETED,
    AssignmentStatus.ELIGIBLE: Decision.RETRY,
    AssignmentStatus.FAILED: Decision.FAILED,
    AssignmentStatus.CANCELLED: Decision.CANCELLED,
    AssignmentStatus.UNCERTAIN: Decision.BLOCKED,
}


@dataclass(frozen=True)
class Operation:
    """What the target is asked about: the scoped key and the generation to fence."""

    scope: MissionScope
    mission_id: str
    assignment_id: str
    operation_key: str
    generation: int


@dataclass(frozen=True)
class TargetFinding:
    """The target's own record. ``fenced_through`` is set only by a fencing target."""

    result: Reconciliation
    fenced_through: int | None = None
    detail: str = ""


class RecoveryTarget(Protocol):
    """Reconciliation side of a target. It has no way to submit an effect.

    ``reconcile`` must never create an effect. A fencing target refuses submissions
    of ``operation.operation_key`` from ``operation.generation`` and older ones before
    looking it up, in one atomic step, and reports ``fenced_through``. A target that
    cannot vouch for absence returns INCONCLUSIVE or raises ``TargetUncertain``.
    """

    def reconcile(self, operation: Operation) -> TargetFinding: ...


@dataclass(frozen=True)
class RecoveryRound:
    round_id: str
    scope: MissionScope
    mission_id: str
    assignment_id: str
    generation: int
    operation_key: str
    reconciler: str
    started_at: datetime


class RecoveryTransaction(AdmissionTransaction, RuntimeTransaction, Protocol):
    def uncertain_assignments(
        self, revisit_before: datetime, limit: int
    ) -> list[Scoped[Assignment]]:
        """Uncertain work whose latest round started before ``revisit_before``, or none."""
        ...

    def begin_round(self, round_: RecoveryRound) -> None: ...

    def finish_round(
        self,
        round_: RecoveryRound,
        finding: TargetFinding,
        proof: Proof | None,
        decision: Decision,
        finished_at: datetime,
    ) -> bool:
        """Finish an open round once; False if it was already finished."""
        ...

    def resolve_intents(
        self, scope: MissionScope, operation_key: str, result: Reconciliation, at: datetime
    ) -> int:
        """Resolve the key's live intents as present or absent; return how many."""
        ...


class RecoveryStore(Protocol):
    def transaction(self) -> AbstractContextManager[RecoveryTransaction]: ...


@dataclass(frozen=True)
class RecoverySettings:
    """Bounds; the defaults are placeholders for tests and development."""

    reconciler: str = "reconciler"
    sweep_limit: int = 20
    revisit_after: timedelta = timedelta(seconds=30)


@dataclass(frozen=True)
class RecoveryReport:
    assignment_id: str
    generation: int
    decision: Decision | None
    result: Reconciliation | None
    proof: Proof | None


class RecoveryService:
    def __init__(
        self,
        admission: AdmissionService,
        store: RecoveryStore,
        target: RecoveryTarget,
        settings: RecoverySettings = RecoverySettings(),
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self.admission = admission
        self.store = store
        self.target = target
        self.settings = settings
        self.new_id = new_id

    def sweep(self) -> list[RecoveryReport]:
        """Reconcile a bounded batch of uncertain work not looked at recently."""

        now = self.admission.clock()
        with self.store.transaction() as tx:
            items = tx.uncertain_assignments(
                now - self.settings.revisit_after, self.settings.sweep_limit
            )
        reports = []
        for item in items:
            scope = item.scope
            try:
                report = self.reconcile(
                    UUID(scope.organization_id), UUID(scope.product_id), item.value.assignment_id
                )
            except ContractError:
                continue  # Lost a race with another writer; the next sweep looks again.
            if report.decision is not None:
                reports.append(report)
        return reports

    def reconcile(
        self, organization_id: UUID, product_id: UUID, assignment_id: str
    ) -> RecoveryReport:
        """Run one round for the assignment's uncertain generation; a no-op otherwise."""

        scope = MissionScope(str(organization_id), str(product_id))
        round_ = self._begin(scope, assignment_id)
        if isinstance(round_, Assignment):
            return RecoveryReport(assignment_id, round_.generation, None, None, None)
        operation = Operation(
            scope, round_.mission_id, assignment_id, round_.operation_key, round_.generation
        )
        try:
            finding = self.target.reconcile(operation)
        except TargetUncertain as error:
            finding = TargetFinding(Reconciliation.INCONCLUSIVE, None, _detail(error))
        except Exception as error:  # noqa: BLE001 - a failed lookup proves nothing.
            finding = TargetFinding(Reconciliation.INCONCLUSIVE, None, type(error).__name__)
        return self._settle(round_, Reconciliation(finding.result), finding)

    def _begin(self, scope: MissionScope, assignment_id: str) -> RecoveryRound | Assignment:
        with self.store.transaction() as tx:
            current = tx.assignment(scope, assignment_id, lock=True)
            if current is None:
                raise ContractError(ErrorCode.NOT_FOUND)
            if current.status is not AssignmentStatus.UNCERTAIN:
                return current  # Settled already: a repeated or competing round.
            round_ = RecoveryRound(
                str(self.new_id()),
                scope,
                current.mission_id,
                assignment_id,
                current.generation,
                current.operation_key,
                self.settings.reconciler,
                self.admission.clock(),
            )
            tx.begin_round(round_)
            return round_

    def _settle(
        self, round_: RecoveryRound, result: Reconciliation, finding: TargetFinding
    ) -> RecoveryReport:
        scope, generation = round_.scope, round_.generation
        ref = MissionRef(scope, round_.mission_id)
        with self.store.transaction() as tx:
            current = tx.assignment(scope, round_.assignment_id, lock=True)
            # Read the clock only once the lock is held, as the executor does.
            now = self.admission.clock()
            assert current is not None
            if current.status is not AssignmentStatus.UNCERTAIN or current.generation != generation:
                # Another round settled it first: keep what this lookup saw, change nothing.
                tx.finish_round(round_, finding, None, Decision.SUPERSEDED, now)
                self._log(tx, round_, "recovery.superseded", finding, None, Decision.SUPERSEDED)
                return RecoveryReport(round_.assignment_id, generation, None, result, None)
            self.admission.recheck_authority(tx, ref)
            current = tx.assignment(scope, round_.assignment_id, lock=True)
            mission = tx.load(ref)
            assert current is not None and mission is not None
            refusal = None
            if mission.terminal or mission.state is MissionState.CANCELLING:
                refusal = f"mission_{mission.state.value}"
            proof = self._proof(tx, scope, current, finding)
            settled = current.reconcile(generation, result, proof, now, refusal)
            decision = DECISIONS[settled.status]
            # The round is finished before the assignment leaves uncertainty: the
            # database refuses that change without a matching finished round.
            if not tx.finish_round(round_, finding, proof, decision, now):
                raise ContractError(ErrorCode.STALE_REVISION)
            self._log(tx, round_, "recovery.round", finding, proof, decision)
            if settled == current:
                self.admission.block_unresolved(tx, ref, f"recovery:{finding.result}")
                return RecoveryReport(round_.assignment_id, generation, decision, result, proof)
            if not tx.save_assignment(scope, settled, current):
                raise ContractError(ErrorCode.STALE_REVISION)
            if result is Reconciliation.PRESENT or proof is Proof.TARGET_FENCED:
                tx.resolve_intents(scope, round_.operation_key, result, now)
            cause = f"reconciled:{decision.value}"
            self.admission.release_hold(tx, scope, round_.assignment_id, cause)
            tx.log(
                scope,
                round_.mission_id,
                f"assignment.{settled.status.value}",
                {
                    "assignment_id": round_.assignment_id,
                    "generation": generation,
                    "cause": cause,
                },
            )
            self.admission.track_effects(tx, ref, cause, result)
            return RecoveryReport(round_.assignment_id, generation, decision, result, proof)

    @staticmethod
    def _proof(
        tx: RecoveryTransaction, scope: MissionScope, current: Assignment, finding: TargetFinding
    ) -> Proof:
        """Decided under the row lock: an unclaimed generation cannot record an intent.

        A fence covering the generation is reported as such, whatever the intents. A
        missing intent counts only where the stored mapping of this very generation
        says every submission had to record one (#73).
        """

        fenced = finding.fenced_through
        if fenced is not None and fenced >= current.generation:
            return Proof.TARGET_FENCED
        mapping = tx.dispatch(scope, current.assignment_id, current.generation)
        if (
            mapping is not None
            and mapping.submission is Submission.GUARDED
            and not tx.intent_exists(scope, current.operation_key)
        ):
            return Proof.NO_INTENT
        return Proof.NONE

    @staticmethod
    def _log(
        tx: RecoveryTransaction,
        round_: RecoveryRound,
        event_type: str,
        finding: TargetFinding,
        proof: Proof | None,
        decision: Decision,
    ) -> None:
        detail: dict[str, Json] = {
            "round_id": round_.round_id,
            "assignment_id": round_.assignment_id,
            "generation": round_.generation,
            "result": Reconciliation(finding.result).value,
            "fenced_through": finding.fenced_through,
            "proof": None if proof is None else proof.value,
            "decision": decision.value,
            "reconciler": round_.reconciler,
        }
        tx.log(round_.scope, round_.mission_id, event_type, detail)


def _detail(error: Exception) -> str:
    text = str(error).strip() or type(error).__name__
    return text[:100]


__all__ = [
    "Decision",
    "Operation",
    "RecoveryReport",
    "RecoveryRound",
    "RecoveryService",
    "RecoverySettings",
    "RecoveryStore",
    "RecoveryTarget",
    "RecoveryTransaction",
    "TargetFinding",
]
