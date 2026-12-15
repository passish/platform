"""BC06 Mission aggregate: scoped identity, origins, plan revisions and lifecycle.

Framework-free and immutable. Every command takes the caller's expected revision and
supplied time or identities; it returns a new aggregate and at most one event, or raises
``MissionRejected`` without producing an event. Storage, clocks, authorization, request
deduplication, scheduling, leases and reservations stay outside this module (RFC 0002).
"""

from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Literal

MAX_TEXT = 200


class MissionState(StrEnum):
    CREATED = "created"
    PLANNING = "planning"
    AWAITING_APPROVAL = "awaiting_approval"
    QUEUED = "queued"
    RUNNING = "running"
    PAUSED = "paused"
    BLOCKED = "blocked"
    RECOVERING = "recovering"
    EVALUATING = "evaluating"
    CANCELLING = "cancelling"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


TERMINAL = frozenset({MissionState.COMPLETED, MissionState.FAILED, MissionState.CANCELLED})
ACTIVE = frozenset(MissionState) - TERMINAL - {MissionState.CANCELLING}


class Command(StrEnum):
    BEGIN_PLANNING = "begin_planning"
    SUBMIT_PLAN = "submit_plan"
    APPROVE = "approve"
    DENY = "deny"
    REPLAN = "replan"
    START = "start"
    PAUSE = "pause"
    BLOCK = "block"
    RESUME = "resume"
    INTERRUPT = "interrupt"
    RECONCILE = "reconcile"
    BEGIN_EVALUATION = "begin_evaluation"
    COMPLETE = "complete"
    FAIL = "fail"
    CANCEL = "cancel"
    FINISH_CANCELLATION = "finish_cancellation"
    RECORD_CLEANUP = "record_cleanup"
    COALESCE = "coalesce"


S = MissionState
# Explicit state table for commands that move the lifecycle. Targets that depend on
# inputs (plan approval, reconciliation result, recovery bound) are decided in methods.
TRANSITIONS: dict[Command, frozenset[MissionState]] = {
    Command.BEGIN_PLANNING: frozenset({S.CREATED}),
    Command.SUBMIT_PLAN: frozenset({S.PLANNING}),
    Command.APPROVE: frozenset({S.AWAITING_APPROVAL}),
    Command.DENY: frozenset({S.AWAITING_APPROVAL}),
    Command.REPLAN: frozenset({S.AWAITING_APPROVAL, S.PAUSED, S.BLOCKED, S.EVALUATING}),
    Command.START: frozenset({S.QUEUED}),
    Command.PAUSE: frozenset({S.RUNNING}),
    Command.BLOCK: frozenset({S.PLANNING, S.RUNNING}),
    Command.RESUME: frozenset({S.PAUSED, S.BLOCKED}),
    Command.INTERRUPT: frozenset({S.RUNNING}),
    Command.RECONCILE: frozenset({S.RECOVERING, S.BLOCKED, S.CANCELLING}),
    Command.BEGIN_EVALUATION: frozenset({S.RUNNING}),
    Command.COMPLETE: frozenset({S.EVALUATING}),
    Command.FAIL: frozenset({S.EVALUATING}),
    Command.CANCEL: ACTIVE,
    Command.FINISH_CANCELLATION: frozenset({S.CANCELLING}),
    Command.RECORD_CLEANUP: frozenset(MissionState),
    Command.COALESCE: ACTIVE,
}


class RejectionCode(StrEnum):
    INVALID_INPUT = "invalid_input"
    STALE_REVISION = "stale_revision"
    ILLEGAL_TRANSITION = "illegal_transition"
    TERMINAL = "terminal"
    CYCLE = "cycle"
    BOUND_EXCEEDED = "bound_exceeded"
    STALE_PLAN = "stale_plan"
    SCOPE_MISMATCH = "scope_mismatch"
    STALE_APPROVAL = "stale_approval"
    APPROVAL_EXPIRED = "approval_expired"
    APPROVAL_INSUFFICIENT = "approval_insufficient"
    UNRESOLVED_EFFECT = "unresolved_effect"
    EVIDENCE_INCOMPLETE = "evidence_incomplete"
    CLEANUP_UNSETTLED = "cleanup_unsettled"
    REQUEST_CONFLICT = "request_conflict"
    PLAN_UNAUTHORIZED = "plan_unauthorized"


class MissionRejected(Exception):
    """A command was refused; the aggregate and its event stream are unchanged."""

    def __init__(self, code: RejectionCode, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


def _reject(code: RejectionCode, detail: str) -> MissionRejected:
    return MissionRejected(code, detail)


def _text(value: str, name: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_TEXT:
        raise _reject(RejectionCode.INVALID_INPUT, f"{name} must be 1-{MAX_TEXT} characters")
    return value


def _aware(value: datetime, name: str) -> datetime:
    if value.tzinfo is None:
        raise _reject(RejectionCode.INVALID_INPUT, f"{name} must be timezone-aware")
    return value


@dataclass(frozen=True)
class MissionScope:
    """Organization and product resolved by authorization before any lookup."""

    organization_id: str
    product_id: str

    def __post_init__(self) -> None:
        _text(self.organization_id, "organization_id")
        _text(self.product_id, "product_id")


@dataclass(frozen=True)
class MissionRef:
    """Scoped identity: equal mission IDs in different scopes are different missions."""

    scope: MissionScope
    mission_id: str

    def __post_init__(self) -> None:
        _text(self.mission_id, "mission_id")


class OriginKind(StrEnum):
    EXPLICIT = "explicit"
    POLICY = "policy"


@dataclass(frozen=True)
class ExplicitOrigin:
    """UI, REST or MCP request keyed within principal and scope."""

    principal_id: str
    request_key: str
    payload_fingerprint: str
    kind: Literal[OriginKind.EXPLICIT] = field(default=OriginKind.EXPLICIT, init=False)

    def __post_init__(self) -> None:
        for name in ("principal_id", "request_key", "payload_fingerprint"):
            _text(getattr(self, name), name)


@dataclass(frozen=True)
class PolicyOrigin:
    """Enabled product policy occurrence, deduplicated by policy revision."""

    policy_id: str
    policy_revision: int
    occurrence_id: str
    owner_id: str
    kind: Literal[OriginKind.POLICY] = field(default=OriginKind.POLICY, init=False)

    def __post_init__(self) -> None:
        for name in ("policy_id", "occurrence_id", "owner_id"):
            _text(getattr(self, name), name)
        if self.policy_revision < 1:
            raise _reject(RejectionCode.INVALID_INPUT, "policy_revision must be positive")


Origin = ExplicitOrigin | PolicyOrigin


class RequestMatch(StrEnum):
    REPLAY = "replay"
    CONFLICT = "conflict"
    UNRELATED = "unrelated"


def match_request(existing: Origin, incoming: Origin) -> RequestMatch:
    """Classify a create request against an origin already stored in the same scope.

    Callers look up candidates only within the authorized scope; finding them is a
    persistence concern (#43).
    """

    match existing, incoming:
        case ExplicitOrigin(), ExplicitOrigin():
            if (existing.principal_id, existing.request_key) != (
                incoming.principal_id,
                incoming.request_key,
            ):
                return RequestMatch.UNRELATED
            if existing.payload_fingerprint == incoming.payload_fingerprint:
                return RequestMatch.REPLAY
            return RequestMatch.CONFLICT
        case PolicyOrigin(), PolicyOrigin():
            key = (existing.policy_id, existing.policy_revision, existing.occurrence_id)
            same = key == (incoming.policy_id, incoming.policy_revision, incoming.occurrence_id)
            return RequestMatch.REPLAY if same else RequestMatch.UNRELATED
    return RequestMatch.UNRELATED


@dataclass(frozen=True)
class MissionLimits:
    """Bounds that hold across all plan revisions of one mission."""

    max_plan_revisions: int
    max_tasks_per_plan: int
    max_total_tasks: int
    max_depth: int
    max_attempts_per_task: int
    max_recoveries: int
    max_elapsed: timedelta

    def __post_init__(self) -> None:
        for name in (
            "max_plan_revisions",
            "max_tasks_per_plan",
            "max_total_tasks",
            "max_depth",
            "max_attempts_per_task",
        ):
            if getattr(self, name) < 1:
                raise _reject(RejectionCode.INVALID_INPUT, f"{name} must be positive")
        if self.max_recoveries < 0 or self.max_elapsed <= timedelta(0):
            raise _reject(RejectionCode.INVALID_INPUT, "recovery and elapsed bounds invalid")


class EdgeKind(StrEnum):
    SEQUENTIAL = "sequential"
    CONDITIONAL = "conditional"


@dataclass(frozen=True)
class PlanTask:
    task_id: str
    max_attempts: int
    actions: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        _text(self.task_id, "task_id")
        if self.max_attempts < 1:
            raise _reject(RejectionCode.INVALID_INPUT, "max_attempts must be positive")
        for action in self.actions:
            _text(action, "action")


@dataclass(frozen=True)
class PlanEdge:
    """``after`` may start once ``before`` settles; conditional edges name a condition."""

    before: str
    after: str
    kind: EdgeKind = EdgeKind.SEQUENTIAL
    condition: str | None = None

    def __post_init__(self) -> None:
        if (self.kind is EdgeKind.CONDITIONAL) != (self.condition is not None):
            raise _reject(RejectionCode.INVALID_INPUT, "only conditional edges carry conditions")
        if self.condition is not None:
            _text(self.condition, "condition")


@dataclass(frozen=True)
class MissionPlan:
    """One immutable plan revision: an acyclic task graph.

    Tasks without a path between them may run in parallel.
    """

    revision: int
    parent_revision: int | None
    reason: str
    tasks: tuple[PlanTask, ...]
    edges: tuple[PlanEdge, ...] = ()
    reused_tasks: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        _text(self.reason, "reason")
        if self.revision < 1 or self.parent_revision != (
            None if self.revision == 1 else self.revision - 1
        ):
            raise _reject(RejectionCode.INVALID_INPUT, "plan revision lineage is invalid")
        if not self.tasks:
            raise _reject(RejectionCode.INVALID_INPUT, "a plan needs at least one task")
        ids = [task.task_id for task in self.tasks]
        if len(set(ids)) != len(ids):
            raise _reject(RejectionCode.INVALID_INPUT, "duplicate task identity")
        known = set(ids)
        pairs = set()
        for edge in self.edges:
            if edge.before not in known or edge.after not in known:
                raise _reject(RejectionCode.INVALID_INPUT, "edge references an unknown task")
            if (edge.before, edge.after) in pairs:
                raise _reject(RejectionCode.INVALID_INPUT, "duplicate edge")
            pairs.add((edge.before, edge.after))
        if not self.reused_tasks <= known:
            raise _reject(RejectionCode.INVALID_INPUT, "reused task is not part of this plan")
        if self.revision == 1 and self.reused_tasks:
            raise _reject(RejectionCode.INVALID_INPUT, "the first plan has nothing to reuse")
        _ = self.depth  # Computing depth rejects cycles at construction.

    @property
    def task_ids(self) -> frozenset[str]:
        return frozenset(task.task_id for task in self.tasks)

    @property
    def required_actions(self) -> frozenset[str]:
        return frozenset(action for task in self.tasks for action in task.actions)

    @property
    def depth(self) -> int:
        """Longest dependency chain in tasks; raises CYCLE on any cycle (Kahn's order)."""

        incoming = {task.task_id: 0 for task in self.tasks}
        outgoing: dict[str, list[str]] = {task.task_id: [] for task in self.tasks}
        for edge in self.edges:
            incoming[edge.after] += 1
            outgoing[edge.before].append(edge.after)
        level = {task_id: 1 for task_id in incoming}
        ready = [task_id for task_id, count in incoming.items() if count == 0]
        seen = 0
        while ready:
            current = ready.pop()
            seen += 1
            for nxt in outgoing[current]:
                level[nxt] = max(level[nxt], level[current] + 1)
                incoming[nxt] -= 1
                if incoming[nxt] == 0:
                    ready.append(nxt)
        if seen != len(incoming):
            raise _reject(RejectionCode.CYCLE, "plan dependencies contain a cycle")
        return max(level.values())


@dataclass(frozen=True)
class Approval:
    """BC18 decision as supplied to the aggregate.

    The application must verify the approver's authority; the domain checks binding.
    """

    approver_id: str
    mission: MissionRef
    plan_revision: int
    permitted_actions: frozenset[str]
    expires_at: datetime

    def __post_init__(self) -> None:
        _text(self.approver_id, "approver_id")
        _aware(self.expires_at, "expires_at")


class ReasonCode(StrEnum):
    UNRESOLVED_REQUIREMENT = "unresolved_requirement"
    MISSING_INPUT = "missing_input"
    UNKNOWN_EFFECT = "unknown_effect"
    SCOPE_CHANGED = "scope_changed"
    APPROVAL_REVISION_CHANGED = "approval_revision_changed"
    EVALUATION_REPLAN = "evaluation_replan"
    OPERATOR_REQUEST = "operator_request"
    SAFE_CHECKPOINT = "safe_checkpoint"
    APPROVAL_DENIED = "approval_denied"
    POLICY_REVOKED = "policy_revoked"
    WORKER_INTERRUPTED = "worker_interrupted"
    RECOVERY_EXHAUSTED = "recovery_exhausted"
    EVALUATION_FAILED = "evaluation_failed"


@dataclass(frozen=True)
class Reason:
    code: ReasonCode
    detail: str = ""

    def __post_init__(self) -> None:
        if len(self.detail) > MAX_TEXT:
            raise _reject(RejectionCode.INVALID_INPUT, "reason detail too long")


class Reconciliation(StrEnum):
    """Independent lookup of an effect whose acknowledgement went missing."""

    PRESENT = "present"
    ABSENT = "absent"
    INCONCLUSIVE = "inconclusive"


class EvidenceStatus(StrEnum):
    PENDING = "pending"
    COMPLETE = "complete"
    INCOMPLETE = "incomplete"


class CleanupStatus(StrEnum):
    NONE = "none"
    PENDING = "pending"
    RELEASED = "released"
    UNRESOLVED = "unresolved"


CLEANUP_TRANSITIONS = {
    CleanupStatus.NONE: frozenset({CleanupStatus.PENDING}),
    CleanupStatus.PENDING: frozenset({CleanupStatus.RELEASED, CleanupStatus.UNRESOLVED}),
    CleanupStatus.UNRESOLVED: frozenset({CleanupStatus.RELEASED, CleanupStatus.UNRESOLVED}),
    CleanupStatus.RELEASED: frozenset({CleanupStatus.PENDING}),
}


@dataclass(frozen=True)
class CleanupOutcome:
    """Resource settlement, observable independently of the mission outcome."""

    status: CleanupStatus = CleanupStatus.NONE
    confirmation_ref: str | None = None
    owner_id: str | None = None
    retry_by: datetime | None = None

    def __post_init__(self) -> None:
        released = self.status is CleanupStatus.RELEASED
        orphan = self.status is CleanupStatus.UNRESOLVED
        if released != (self.confirmation_ref is not None):
            raise _reject(RejectionCode.INVALID_INPUT, "only a release carries a confirmation")
        if orphan != (self.owner_id is not None) or orphan != (self.retry_by is not None):
            raise _reject(RejectionCode.INVALID_INPUT, "an orphan needs exactly owner and deadline")
        if self.confirmation_ref is not None:
            _text(self.confirmation_ref, "confirmation_ref")
        if self.owner_id is not None:
            _text(self.owner_id, "owner_id")
        if self.retry_by is not None:
            _aware(self.retry_by, "retry_by")

    @property
    def settled(self) -> bool:
        return self.status is not CleanupStatus.PENDING


@dataclass(frozen=True)
class MissionEvent:
    """Domain event for the audit history and outbox; not yet a versioned wire contract."""

    mission: MissionRef
    command: Command
    revision: int
    from_state: MissionState
    to_state: MissionState
    reason: Reason | None = None


@dataclass(frozen=True)
class Change:
    """Result of a command. ``event`` is None for a recognized idempotent no-op."""

    mission: "Mission"
    event: MissionEvent | None


@dataclass(frozen=True)
class Mission:
    ref: MissionRef
    origins: tuple[Origin, ...]
    objective: str
    work_fingerprint: str
    limits: MissionLimits
    created_at: datetime
    state: MissionState = MissionState.CREATED
    revision: int = 1
    plans: tuple[MissionPlan, ...] = ()
    approval: Approval | None = None
    authorized_plan: int | None = None
    blocked_in_planning: bool = False
    reason: Reason | None = None
    unknown_effect: bool = False
    recoveries: int = 0
    evidence: EvidenceStatus = EvidenceStatus.PENDING
    cleanup: CleanupOutcome = CleanupOutcome()
    repeats: MissionRef | None = None

    @classmethod
    def create(
        cls,
        ref: MissionRef,
        origin: Origin,
        objective: str,
        work_fingerprint: str,
        limits: MissionLimits,
        created_at: datetime,
        repeats: MissionRef | None = None,
    ) -> "Mission":
        """Start at Created, revision 1. A repeat of a finished mission links to it."""

        _text(objective, "objective")
        _text(work_fingerprint, "work_fingerprint")
        _aware(created_at, "created_at")
        if repeats is not None and (repeats.scope != ref.scope or repeats == ref):
            raise _reject(RejectionCode.SCOPE_MISMATCH, "a repeat links within its own scope")
        return cls(ref, (origin,), objective, work_fingerprint, limits, created_at, repeats=repeats)

    @property
    def plan(self) -> MissionPlan | None:
        return self.plans[-1] if self.plans else None

    @property
    def terminal(self) -> bool:
        return self.state in TERMINAL

    # -- helpers ---------------------------------------------------------------

    def _guard(self, command: Command, expected_revision: int) -> None:
        if self.terminal:
            raise _reject(RejectionCode.TERMINAL, f"{self.state} cannot {command}")
        if expected_revision != self.revision:
            raise _reject(
                RejectionCode.STALE_REVISION,
                f"expected {expected_revision}, current {self.revision}",
            )
        if self.state not in TRANSITIONS[command]:
            raise _reject(RejectionCode.ILLEGAL_TRANSITION, f"{self.state} cannot {command}")

    def _apply(
        self,
        command: Command,
        to_state: MissionState,
        reason: Reason | None = None,
        base: "Mission | None" = None,
    ) -> Change:
        """Advance the revision exactly once; ``base`` carries other field changes."""

        updated = replace(base or self, state=to_state, reason=reason, revision=self.revision + 1)
        event = MissionEvent(self.ref, command, updated.revision, self.state, to_state, reason)
        return Change(updated, event)

    def _unchanged(self) -> Change:
        return Change(self, None)

    def _require_authorized_plan(self) -> None:
        """Queued is reachable only for a plan revision that was preauthorized or approved."""

        if self.plan is None or self.authorized_plan != self.plan.revision:
            raise _reject(RejectionCode.PLAN_UNAUTHORIZED, "current plan is not authorized")

    def _within_elapsed(self, now: datetime) -> None:
        if _aware(now, "now") - self.created_at > self.limits.max_elapsed:
            raise _reject(RejectionCode.BOUND_EXCEEDED, "elapsed time bound exceeded")

    # -- planning and approval ---------------------------------------------------

    def begin_planning(self, expected_revision: int) -> Change:
        self._guard(Command.BEGIN_PLANNING, expected_revision)
        return self._apply(Command.BEGIN_PLANNING, S.PLANNING)

    def submit_plan(
        self, expected_revision: int, plan: MissionPlan, preauthorized_actions: Iterable[str]
    ) -> Change:
        """Record the next immutable plan revision and queue or await approval.

        ``preauthorized_actions`` comes from the policy or grant resolved by the
        application. Any action outside it requires approval, so a revision cannot
        silently expand a grant.
        """

        self._guard(Command.SUBMIT_PLAN, expected_revision)
        current = self.plan
        if plan.revision != (current.revision + 1 if current else 1):
            raise _reject(RejectionCode.STALE_PLAN, "plan does not follow the current revision")
        if current is not None and not plan.reused_tasks <= current.task_ids:
            raise _reject(RejectionCode.INVALID_INPUT, "reused task absent from parent plan")
        limits = self.limits
        if (
            plan.revision > limits.max_plan_revisions
            or len(plan.tasks) > limits.max_tasks_per_plan
            or sum(len(p.tasks) for p in self.plans) + len(plan.tasks) > limits.max_total_tasks
            or plan.depth > limits.max_depth
            or any(task.max_attempts > limits.max_attempts_per_task for task in plan.tasks)
        ):
            raise _reject(RejectionCode.BOUND_EXCEEDED, "plan exceeds mission limits")
        needs_approval = not plan.required_actions <= frozenset(preauthorized_actions)
        target = S.AWAITING_APPROVAL if needs_approval else S.QUEUED
        return self._apply(
            Command.SUBMIT_PLAN,
            target,
            base=replace(
                self,
                plans=(*self.plans, plan),
                approval=None,
                authorized_plan=None if needs_approval else plan.revision,
            ),
        )

    def approve(self, expected_revision: int, approval: Approval, now: datetime) -> Change:
        self._guard(Command.APPROVE, expected_revision)
        plan = self.plan
        assert plan is not None  # Awaiting approval is only reachable with a plan.
        if approval.mission != self.ref:
            raise _reject(RejectionCode.SCOPE_MISMATCH, "approval is bound to another mission")
        if approval.plan_revision != plan.revision:
            raise _reject(RejectionCode.STALE_APPROVAL, "approval names another plan revision")
        if _aware(now, "now") >= approval.expires_at:
            raise _reject(RejectionCode.APPROVAL_EXPIRED, "approval has expired")
        if not plan.required_actions <= approval.permitted_actions:
            raise _reject(RejectionCode.APPROVAL_INSUFFICIENT, "plan exceeds approved actions")
        authorized = replace(self, approval=approval, authorized_plan=plan.revision)
        return self._apply(Command.APPROVE, S.QUEUED, base=authorized)

    def deny(self, expected_revision: int, detail: str = "") -> Change:
        """Denial uses cancellation with a reason."""

        self._guard(Command.DENY, expected_revision)
        return self._apply(Command.DENY, S.CANCELLING, Reason(ReasonCode.APPROVAL_DENIED, detail))

    def replan(self, expected_revision: int, reason: Reason) -> Change:
        """Return to Planning; the next plan must follow the current revision."""

        self._guard(Command.REPLAN, expected_revision)
        if self.unknown_effect:
            raise _reject(RejectionCode.UNRESOLVED_EFFECT, "settle effects before replanning")
        if self.plan is not None and self.plan.revision >= self.limits.max_plan_revisions:
            raise _reject(RejectionCode.BOUND_EXCEEDED, "no plan revisions remain")
        cleared = replace(self, approval=None, authorized_plan=None, blocked_in_planning=False)
        return self._apply(Command.REPLAN, S.PLANNING, reason, cleared)

    # -- execution ------------------------------------------------------------------

    def start(self, expected_revision: int, now: datetime) -> Change:
        """Admission (resources, lease, capability) is checked by the application first."""

        self._guard(Command.START, expected_revision)
        self._within_elapsed(now)
        return self._apply(Command.START, S.RUNNING)

    def pause(self, expected_revision: int) -> Change:
        self._guard(Command.PAUSE, expected_revision)
        return self._apply(Command.PAUSE, S.PAUSED, Reason(ReasonCode.SAFE_CHECKPOINT))

    def block(self, expected_revision: int, reason: Reason) -> Change:
        self._guard(Command.BLOCK, expected_revision)
        origin = replace(self, blocked_in_planning=self.state is S.PLANNING)
        return self._apply(Command.BLOCK, S.BLOCKED, reason, origin)

    def resume(self, expected_revision: int, now: datetime) -> Change:
        """Resume through admission; an unknown effect must be reconciled instead.

        A mission blocked during planning returns to Planning. Any other resume requeues
        only an authorized plan revision, so a block cannot bypass submission or approval.
        """

        self._guard(Command.RESUME, expected_revision)
        if self.unknown_effect:
            raise _reject(RejectionCode.UNRESOLVED_EFFECT, "reconcile before resuming")
        self._within_elapsed(now)
        if self.blocked_in_planning:
            unblocked = replace(self, blocked_in_planning=False)
            return self._apply(Command.RESUME, S.PLANNING, base=unblocked)
        self._require_authorized_plan()
        return self._apply(Command.RESUME, S.QUEUED)

    def interrupt(self, expected_revision: int, detail: str = "") -> Change:
        """A missing acknowledgement or worker loss: the effect is unknown until looked up."""

        self._guard(Command.INTERRUPT, expected_revision)
        return self._apply(
            Command.INTERRUPT,
            S.RECOVERING,
            Reason(ReasonCode.WORKER_INTERRUPTED, detail),
            replace(self, unknown_effect=True, recoveries=self.recoveries + 1),
        )

    def reconcile(self, expected_revision: int, result: Reconciliation) -> Change:
        """Settle an unknown effect from an independent lookup, never by replaying it.

        Recovering requeues on a settled lookup, fails once recovery is exhausted and
        blocks on an inconclusive one. During cancellation a settled lookup only clears
        the unknown effect; it never requeues. Whether a retry is authorized after
        authoritative absence is an application decision.
        """

        self._guard(Command.RECONCILE, expected_revision)
        if not self.unknown_effect:
            raise _reject(RejectionCode.ILLEGAL_TRANSITION, "no unknown effect to reconcile")
        if result is Reconciliation.INCONCLUSIVE:
            if self.state is S.RECOVERING:
                return self._apply(Command.RECONCILE, S.BLOCKED, Reason(ReasonCode.UNKNOWN_EFFECT))
            return self._unchanged()
        settled = replace(self, unknown_effect=False)
        if self.state is S.CANCELLING:
            return self._apply(Command.RECONCILE, S.CANCELLING, self.reason, settled)
        if self.recoveries > self.limits.max_recoveries:
            exhausted = replace(settled, evidence=EvidenceStatus.INCOMPLETE)
            return self._apply(
                Command.RECONCILE, S.FAILED, Reason(ReasonCode.RECOVERY_EXHAUSTED), exhausted
            )
        self._require_authorized_plan()
        return self._apply(Command.RECONCILE, S.QUEUED, base=settled)

    def begin_evaluation(self, expected_revision: int) -> Change:
        self._guard(Command.BEGIN_EVALUATION, expected_revision)
        return self._apply(Command.BEGIN_EVALUATION, S.EVALUATING)

    def complete(self, expected_revision: int, evidence: EvidenceStatus) -> Change:
        """Completion records that the mission concluded, not the business verdict."""

        self._guard(Command.COMPLETE, expected_revision)
        if evidence is not EvidenceStatus.COMPLETE:
            raise _reject(RejectionCode.EVIDENCE_INCOMPLETE, "completion requires evidence")
        return self._apply(Command.COMPLETE, S.COMPLETED, base=replace(self, evidence=evidence))

    def fail(self, expected_revision: int, reason: Reason, evidence: EvidenceStatus) -> Change:
        self._guard(Command.FAIL, expected_revision)
        if evidence is EvidenceStatus.PENDING:
            raise _reject(RejectionCode.INVALID_INPUT, "record final evidence completeness")
        return self._apply(Command.FAIL, S.FAILED, reason, replace(self, evidence=evidence))

    # -- cancellation ----------------------------------------------------------------

    def cancel(self, expected_revision: int, reason: Reason) -> Change:
        """Fence further work. Repeats and races with a committed outcome are no-ops.

        A cancellation arriving after a terminal commit returns that committed outcome
        unchanged; it never reopens or relabels the mission.
        """

        if self.terminal or self.state is S.CANCELLING:
            return self._unchanged()
        self._guard(Command.CANCEL, expected_revision)
        return self._apply(Command.CANCEL, S.CANCELLING, reason)

    def finish_cancellation(self, expected_revision: int, evidence: EvidenceStatus) -> Change:
        """Cancellation completes only after effects and resources are settled."""

        self._guard(Command.FINISH_CANCELLATION, expected_revision)
        if self.unknown_effect:
            raise _reject(RejectionCode.UNRESOLVED_EFFECT, "reconcile effects before cancelling")
        if not self.cleanup.settled:
            raise _reject(RejectionCode.CLEANUP_UNSETTLED, "settle or record orphaned resources")
        if evidence is EvidenceStatus.PENDING:
            raise _reject(RejectionCode.INVALID_INPUT, "record final evidence completeness")
        return self._apply(
            Command.FINISH_CANCELLATION, S.CANCELLED, self.reason, replace(self, evidence=evidence)
        )

    # -- independent observations ------------------------------------------------------

    def record_cleanup(self, expected_revision: int, outcome: CleanupOutcome) -> Change:
        """Cleanup stays observable after business settlement; it never reopens a mission."""

        if outcome == self.cleanup:
            return self._unchanged()
        if expected_revision != self.revision:
            raise _reject(
                RejectionCode.STALE_REVISION,
                f"expected {expected_revision}, current {self.revision}",
            )
        allowed = CLEANUP_TRANSITIONS[self.cleanup.status]
        if outcome.status not in allowed or (
            self.terminal and outcome.status is CleanupStatus.PENDING
        ):
            raise _reject(
                RejectionCode.ILLEGAL_TRANSITION,
                f"cleanup {self.cleanup.status} cannot become {outcome.status}",
            )
        return self._apply(
            Command.RECORD_CLEANUP, self.state, self.reason, replace(self, cleanup=outcome)
        )

    def coalesce(self, expected_revision: int, origin: Origin, work_fingerprint: str) -> Change:
        """Attach an equivalent request from another origin, preserving both.

        ``work_fingerprint`` must cover scope, authority, inputs, objective and evidence
        requirements; the application computes it after authorization.
        """

        if origin in self.origins and not self.terminal:
            return self._unchanged()
        self._guard(Command.COALESCE, expected_revision)
        if work_fingerprint != self.work_fingerprint:
            raise _reject(RejectionCode.REQUEST_CONFLICT, "work is not equivalent")
        for existing in self.origins:
            if match_request(existing, origin) is RequestMatch.CONFLICT:
                raise _reject(RejectionCode.REQUEST_CONFLICT, "request key reused for new work")
        return self._apply(
            Command.COALESCE,
            self.state,
            self.reason,
            replace(self, origins=(*self.origins, origin)),
        )
