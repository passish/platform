"""BC12 work assignments: durable identity, leases, generation fencing and delivery.

A work assignment is one logical execution of a plan task. Its operation key is stable
across attempts and reassignments. Each claim advances the generation; a command
carrying another generation, or arriving after the claim ended, is stale. Repeating the
outcome already recorded for the current generation is an idempotent no-op. Delivery
to the runtime is tracked separately from execution. Before the runtime could have
received an attempt, an expired lease is reassignable. Once sending started, the
effect is uncertain and the assignment is never reassigned blindly: it waits for
reconciliation (#46), which settles it only from an independent lookup of the target.
"""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum

from passish_api.domain.mission import Reconciliation
from passish_api.domain.resources import Resources


class WorkKind(StrEnum):
    REGRESSION = "regression"
    EXPLORATION = "exploration"
    CLEANUP = "cleanup"


class PriorityClass(StrEnum):
    URGENT = "urgent"
    STANDARD = "standard"
    BACKGROUND = "background"

    @property
    def rank(self) -> int:
        return list(PriorityClass).index(self)


class AssignmentStatus(StrEnum):
    ELIGIBLE = "eligible"
    CLAIMED = "claimed"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    UNCERTAIN = "uncertain"


SETTLED = frozenset(
    {AssignmentStatus.COMPLETED, AssignmentStatus.FAILED, AssignmentStatus.CANCELLED}
)


class Delivery(StrEnum):
    """Runtime hand-off: NONE before a claim, PENDING until the relay starts sending."""

    NONE = "none"
    PENDING = "pending"
    SENDING = "sending"
    DELIVERED = "delivered"
    UNKNOWN = "unknown"


# Delivery states in which the runtime may hold the attempt.
MAY_HAVE_STARTED = frozenset({Delivery.SENDING, Delivery.DELIVERED, Delivery.UNKNOWN})


class Outcome(StrEnum):
    """Worker report. Only an explicit no-effect failure permits a retry."""

    SUCCEEDED = "succeeded"
    FAILED_NO_EFFECT = "failed_no_effect"
    EFFECT_UNKNOWN = "effect_unknown"


class Proof(StrEnum):
    """Why an absent effect can no longer commit for the reconciled generation.

    NO_INTENT: no live submission intent exists, the generation can no longer record
    one because it is not claimed, and its runtime guarantees that nothing submits
    without one (the application decides that from durable dispatch records, #73).
    TARGET_FENCED: the target durably refuses submissions of this key from the
    generation and older ones. NONE: absence was observed, but a submission already
    in flight may still commit later.
    """

    NO_INTENT = "no_intent"
    TARGET_FENCED = "target_fenced"
    NONE = "none"


class AssignmentRejection(StrEnum):
    STALE_GENERATION = "stale_generation"
    LEASE_EXPIRED = "lease_expired"
    ILLEGAL_TRANSITION = "illegal_transition"
    CAPABILITY_MISMATCH = "capability_mismatch"
    ATTEMPTS_EXHAUSTED = "attempts_exhausted"
    DEADLINE_PASSED = "deadline_passed"
    STOP_REQUESTED = "stop_requested"
    WRONG_WORKER = "wrong_worker"


class AssignmentRejected(Exception):
    def __init__(self, code: AssignmentRejection, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


def _reject(code: AssignmentRejection, detail: str) -> AssignmentRejected:
    return AssignmentRejected(code, detail)


@dataclass(frozen=True)
class Assignment:
    assignment_id: str
    mission_id: str
    plan_revision: int
    task_id: str
    kind: WorkKind
    priority: PriorityClass
    capabilities: frozenset[str]
    environment_id: str
    estimate: Resources
    max_attempts: int
    deadline: datetime
    enqueued_at: datetime
    generation: int = 0
    status: AssignmentStatus = AssignmentStatus.ELIGIBLE
    delivery: Delivery = Delivery.NONE
    worker_id: str | None = None
    lease_expires_at: datetime | None = None
    attempts: int = 0
    stop_requested: bool = False
    reason: str | None = None
    expected_fingerprint: str | None = None
    outcome: Outcome | None = None

    @property
    def operation_key(self) -> str:
        """Stable across attempts, reassignments and runtime replays."""

        return f"{self.mission_id}:{self.plan_revision}:{self.task_id}"

    @property
    def settled(self) -> bool:
        return self.status in SETTLED

    # -- guards ----------------------------------------------------------------------

    def _current(self, generation: int, worker_id: str | None = None) -> None:
        if generation != self.generation:
            raise _reject(
                AssignmentRejection.STALE_GENERATION,
                f"generation {generation} superseded by {self.generation}",
            )
        if self.status is not AssignmentStatus.CLAIMED:
            raise _reject(AssignmentRejection.STALE_GENERATION, f"claim ended; {self.status}")
        if worker_id is not None and worker_id != self.worker_id:
            raise _reject(AssignmentRejection.WRONG_WORKER, "lease belongs to another worker")

    def lease_expired(self, now: datetime) -> bool:
        return self.lease_expires_at is not None and now >= self.lease_expires_at

    def claimable(self, capabilities: frozenset[str], now: datetime) -> AssignmentRejection | None:
        """Why this worker cannot claim now, or None."""

        if self.status is not AssignmentStatus.ELIGIBLE or self.stop_requested:
            return AssignmentRejection.ILLEGAL_TRANSITION
        if not self.capabilities <= capabilities:
            return AssignmentRejection.CAPABILITY_MISMATCH
        if self.attempts >= self.max_attempts:
            return AssignmentRejection.ATTEMPTS_EXHAUSTED
        if now >= self.deadline:
            return AssignmentRejection.DEADLINE_PASSED
        return None

    # -- lease lifecycle ----------------------------------------------------------------

    def claim(
        self,
        worker_id: str,
        capabilities: frozenset[str],
        fingerprint: str,
        now: datetime,
        lease_for: timedelta,
    ) -> "Assignment":
        """Take a fenced lease, pin the verified environment fingerprint and record the
        dispatch intent for the relay."""

        problem = self.claimable(capabilities, now)
        if problem is not None:
            raise _reject(problem, f"cannot claim {self.status} assignment")
        return replace(
            self,
            status=AssignmentStatus.CLAIMED,
            generation=self.generation + 1,
            attempts=self.attempts + 1,
            worker_id=worker_id,
            lease_expires_at=min(now + lease_for, self.deadline),
            delivery=Delivery.PENDING,
            reason=None,
            expected_fingerprint=fingerprint,
            outcome=None,
        )

    def heartbeat(
        self, generation: int, worker_id: str, now: datetime, lease_for: timedelta
    ) -> "Assignment":
        """Renew a live lease; an expired lease is never revived."""

        self._current(generation, worker_id)
        if self.lease_expired(now):
            raise _reject(AssignmentRejection.LEASE_EXPIRED, "lease expired before heartbeat")
        return replace(self, lease_expires_at=min(now + lease_for, self.deadline))

    def submission_problem(
        self, generation: int, worker_id: str, now: datetime
    ) -> AssignmentRejection | None:
        """Why the holder of this generation must not submit an effect now, or None.

        Decide under the assignment's row lock together with recording the submission
        intent, so a stop, reassignment or lease expiry is either seen or comes after.
        """

        try:
            self._current(generation, worker_id)
        except AssignmentRejected as error:
            return error.code
        if self.stop_requested:
            return AssignmentRejection.STOP_REQUESTED
        if self.lease_expired(now):
            return AssignmentRejection.LEASE_EXPIRED
        return None

    def begin_send(self, generation: int, now: datetime) -> "Assignment":
        """The relay is about to hand the attempt to the runtime."""

        self._current(generation)
        if self.stop_requested:
            raise _reject(AssignmentRejection.STOP_REQUESTED, "stop forbids another submission")
        if self.lease_expired(now):
            raise _reject(AssignmentRejection.LEASE_EXPIRED, "lease expired before delivery")
        if self.delivery not in (Delivery.PENDING, Delivery.UNKNOWN):
            raise _reject(AssignmentRejection.ILLEGAL_TRANSITION, f"delivery is {self.delivery}")
        return replace(self, delivery=Delivery.SENDING)

    def record_delivery(self, generation: int, delivered: bool) -> "Assignment":
        if generation != self.generation or self.delivery is not Delivery.SENDING:
            raise _reject(AssignmentRejection.STALE_GENERATION, "no matching delivery in flight")
        return replace(self, delivery=Delivery.DELIVERED if delivered else Delivery.UNKNOWN)

    def complete(
        self, generation: int, worker_id: str, outcome: Outcome, now: datetime
    ) -> "Assignment":
        """Settle the current attempt. A no-effect failure is retried within bounds."""

        outcome = Outcome(outcome)
        if generation == self.generation and self.outcome is outcome:
            return self
        self._current(generation, worker_id)
        if outcome is Outcome.SUCCEEDED:
            closed = self._close(AssignmentStatus.COMPLETED, None)
        elif outcome is Outcome.EFFECT_UNKNOWN:
            closed = self._close(AssignmentStatus.UNCERTAIN, "effect_unknown")
        else:
            closed = self._reopen("failed_no_effect", now)
        return replace(closed, outcome=outcome)

    def _reopen(self, reason: str, now: datetime) -> "Assignment":
        """Return to the queue for another attempt, or fail when no attempt remains."""

        if self.stop_requested:
            return self._close(AssignmentStatus.CANCELLED, self.reason)
        reopened = self._close(AssignmentStatus.ELIGIBLE, reason)
        problem = reopened.claimable(self.capabilities, now)
        return reopened if problem is None else self._close(AssignmentStatus.FAILED, problem.value)

    def expire(self, now: datetime) -> "Assignment | None":
        """Fence an expired lease; None when the lease is still live or absent.

        Never sent: reassignable. Possibly started: uncertain, never reassigned.
        """

        if self.status is not AssignmentStatus.CLAIMED or not self.lease_expired(now):
            return None
        if self.delivery in MAY_HAVE_STARTED:
            return self._close(AssignmentStatus.UNCERTAIN, "lease_expired_after_send")
        # The runtime never received this attempt, so it does not count against retries.
        return replace(self, attempts=self.attempts - 1)._reopen("lease_expired", now)

    def reconcile(
        self,
        generation: int,
        result: Reconciliation,
        proof: Proof,
        now: datetime,
        refusal: str | None = None,
    ) -> "Assignment":
        """Settle an uncertain generation from an independent lookup, never by replay.

        PRESENT completes it. ABSENT settles it only with a proof that the old
        submission cannot still commit; it then retries within the attempt and time
        bounds unless a stop request or ``refusal`` (no current authority) forbids
        another submission. Anything else leaves it uncertain, so its hold is kept.
        """

        if self.status is not AssignmentStatus.UNCERTAIN or generation != self.generation:
            raise _reject(AssignmentRejection.STALE_GENERATION, "no matching uncertain generation")
        result = Reconciliation(result)
        if result is Reconciliation.PRESENT:
            closed = self._close(AssignmentStatus.COMPLETED, "reconciled_present")
            return replace(closed, outcome=Outcome.SUCCEEDED)
        if result is not Reconciliation.ABSENT or Proof(proof) is Proof.NONE:
            return self
        if self.stop_requested or refusal is not None:
            reason = self.reason if self.stop_requested else refusal
            closed = self._close(AssignmentStatus.CANCELLED, reason)
        else:
            closed = self._reopen("reconciled_absent", now)
        return replace(closed, outcome=Outcome.FAILED_NO_EFFECT)

    def stop(self, reason: str) -> "Assignment":
        """Cancellation or revocation: fence what has not started, flag what may have."""

        if self.settled:
            return self
        if self.status is AssignmentStatus.ELIGIBLE or (
            self.status is AssignmentStatus.CLAIMED and self.delivery not in MAY_HAVE_STARTED
        ):
            return self._close(AssignmentStatus.CANCELLED, reason)
        return replace(self, stop_requested=True, reason=reason)

    def _close(self, status: AssignmentStatus, reason: str | None) -> "Assignment":
        """Leave the claim. The old holder is fenced because nothing is claimed now;
        the next claim advances the generation."""

        return replace(
            self,
            status=status,
            worker_id=None,
            lease_expires_at=None,
            delivery=self.delivery if status is AssignmentStatus.UNCERTAIN else Delivery.NONE,
            reason=reason,
        )
