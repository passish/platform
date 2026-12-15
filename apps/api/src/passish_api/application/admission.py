"""BC06/BC12/BC16 admission, scheduling, leases and budgets (#44).

One deterministic service admits explicit requests and opt-in policy occurrences. It
authorizes the caller or the policy's delegated scope, derives the work fingerprint
and grant itself, deduplicates occurrences, coalesces equivalent pending work and
records every decision for replay. Mission changes reuse the #43 unit of work, so an
admission, its mission event and its outbox entry commit together.

Workers claim eligible assignments through the fair scheduler. A claim rechecks
authority, expiry, approval, readiness, fingerprint, capability, attempt and elapsed
bounds, reserves the estimate against organization, product and mission accounts
under row locks, and records a dispatch intent. The relay hands intents to a
``RuntimeDelivery`` port outside any transaction (#45 supplies the real adapter).
Usage is charged once per usage event and the unused hold is released once. Expired
leases are fenced: unsent work is requeued, possibly started work becomes uncertain and
waits for reconciliation (#46) instead of being reassigned.
"""

from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Protocol, runtime_checkable
from uuid import UUID, uuid4

from passish_api.application.admission_contract import (
    AdmissionOutcome,
    AdmissionResult,
    decode_explicit_request,
    decode_occurrence,
    decode_policy,
    encode_occurrence,
    encode_policy,
    encode_resources,
    encode_terms,
    work_fingerprint,
)
from passish_api.application.mission import (
    MissionService,
    MissionTransaction,
    PrincipalRequest,
    RequestKey,
    effects_lock,
    invalid,
    request_lock,
    utc_now,
)
from passish_api.application.mission_contract import (
    ActorKind,
    Apply,
    ContractViolation,
    Json,
    encode_limits,
    fingerprint,
)
from passish_api.application.registration_contract import ContractError
from passish_api.application.registry import Principal
from passish_api.domain.admission import (
    AdmissionRejected,
    AdmissionRejection,
    Candidate,
    Occurrence,
    Pick,
    Policy,
    PolicyStatus,
    PolicyTerms,
    SchedulerConfig,
    Served,
    Verdict,
    WorkSpec,
    evaluate_occurrence,
    order,
)
from passish_api.domain.assignment import (
    MAY_HAVE_STARTED,
    Assignment,
    AssignmentRejected,
    AssignmentRejection,
    AssignmentStatus,
    Outcome,
    PriorityClass,
    WorkKind,
)
from passish_api.domain.mission import (
    Command,
    EdgeKind,
    ExplicitOrigin,
    Mission,
    MissionRef,
    MissionRejected,
    MissionScope,
    MissionState,
    Origin,
    PolicyOrigin,
    Reason,
    ReasonCode,
    Reconciliation,
)
from passish_api.domain.registry import ErrorCode, Role
from passish_api.domain.resources import (
    EMPTY,
    BudgetAccount,
    BudgetLevel,
    Purpose,
    Reservation,
    ResourceRejected,
    ResourceRejection,
    Resources,
)

PENDING_STATES = frozenset(
    {
        MissionState.CREATED,
        MissionState.PLANNING,
        MissionState.AWAITING_APPROVAL,
        MissionState.QUEUED,
    }
)
DISPATCHABLE = frozenset({MissionState.QUEUED, MissionState.RUNNING})
SCHEDULER = "scheduler"


# -- records and ports --------------------------------------------------------------------


@dataclass(frozen=True)
class AccountKey:
    level: BudgetLevel
    scope_id: str


@dataclass(frozen=True)
class AdmissionRecord:
    """Server-side terms of an admitted mission; the mission keeps only its fingerprint."""

    ref: MissionRef
    work: WorkSpec
    work_fingerprint: str
    policy_id: str | None
    policy_revision: int | None
    admitted_at: datetime


@dataclass(frozen=True)
class Readiness:
    """BC11 readiness as recorded by provisioning; admission never contacts a target."""

    environment_id: str
    target_revision: str
    fingerprint: str
    ready: bool
    valid_until: datetime


class ReadinessHolder(Protocol):
    """Optional BC11 port: does this mission hold the lease that published readiness?

    Readiness is recorded per environment. A composition that leases one environment
    to one mission at a time installs this port, so a claim and the dispatch recheck
    also require that the assignment's own mission holds the live, ready lease.
    """

    def holds(
        self, scope: MissionScope, environment_id: str, mission_id: str, now: datetime
    ) -> bool: ...


@dataclass(frozen=True)
class Worker:
    worker_id: str
    products: frozenset[str]
    capabilities: frozenset[str]
    enabled: bool


@dataclass(frozen=True)
class ReservationRecord:
    reservation_id: str
    organization_id: str
    product_id: str
    mission_id: str
    assignment_id: str | None
    reservation: Reservation

    @property
    def keys(self) -> list[AccountKey]:
        keys = [
            AccountKey(BudgetLevel.ORGANIZATION, self.organization_id),
            AccountKey(BudgetLevel.PRODUCT, self.product_id),
        ]
        if self.reservation.purpose is Purpose.WORK:
            # Cleanup draws only on the protected organization and product reserves.
            keys.append(AccountKey(BudgetLevel.MISSION, self.mission_id))
        return keys


@dataclass(frozen=True)
class CandidateGroup:
    """Eligible work of one kind and priority class; the scheduler pages each group.

    Within a group, older work always ranks first (aging only promotes it), so the
    first admissible items of every group include the scheduler's best choices.
    """

    kind: WorkKind
    priority: PriorityClass


type Cursor = tuple[datetime, str]
GROUPS = tuple(CandidateGroup(kind, priority) for kind in WorkKind for priority in PriorityClass)


class PlanRefusal(StrEnum):
    """Why a queued plan is refused before any assignment exists."""

    CONDITIONAL_EDGE_UNSUPPORTED = "conditional_edge_unsupported"


@dataclass(frozen=True)
class Scoped[T]:
    scope: MissionScope
    value: T


class AdmissionTransaction(MissionTransaction, Protocol):
    def savepoint(self) -> AbstractContextManager[None]: ...
    def find_decision(
        self, scope: MissionScope, origin_key: str
    ) -> tuple[str, AdmissionResult] | None: ...
    def record_decision(
        self, scope: MissionScope, origin_key: str, digest: str, result: AdmissionResult
    ) -> None: ...
    def pending_equivalent(self, scope: MissionScope, work_fingerprint: str) -> str | None: ...
    def admission(self, ref: MissionRef) -> AdmissionRecord | None: ...
    def record_admission(self, record: AdmissionRecord) -> None: ...
    def policy(self, scope: MissionScope, policy_id: str) -> Policy | None: ...
    def put_policy(self, scope: MissionScope, policy: Policy, previous: Policy | None) -> bool:
        """Insert, or compare-and-swap on the previous document; False if another won."""
        ...

    def policy_activity(
        self, scope: MissionScope, policy_id: str, since: datetime
    ) -> tuple[int, Resources]:
        """Active missions admitted by the policy, and estimates admitted since ``since``."""
        ...

    def policy_missions(self, scope: MissionScope, policy_id: str) -> list[MissionRef]: ...
    def environment_exists(self, scope: MissionScope, environment_id: str) -> bool: ...
    def readiness(self, scope: MissionScope, environment_id: str) -> Readiness | None: ...
    def put_readiness(self, scope: MissionScope, readiness: Readiness) -> None: ...
    def worker(self, organization_id: str, worker_id: str) -> Worker | None: ...
    def put_worker(self, organization_id: str, worker: Worker) -> None: ...
    def workers(self, organization_id: str) -> list[Worker]: ...
    def accounts(
        self, organization_id: str, keys: Sequence[AccountKey], lock: bool
    ) -> dict[AccountKey, BudgetAccount]:
        """Locking reads take row locks in key order, so reservations cannot deadlock."""
        ...

    def put_account(
        self, organization_id: str, product_id: str | None, key: AccountKey, account: BudgetAccount
    ) -> None: ...
    def reservation(
        self, scope: MissionScope, reservation_id: str, lock: bool
    ) -> ReservationRecord | None: ...
    def active_reservation(
        self, scope: MissionScope, assignment_id: str
    ) -> ReservationRecord | None: ...
    def put_reservation(self, record: ReservationRecord, new: bool) -> None: ...
    def record_usage(
        self, scope: MissionScope, usage_event_id: str, reservation_id: str, amount: Resources
    ) -> bool:
        """Store a usage event once; False when its identity was already recorded."""
        ...

    def add_assignment(self, scope: MissionScope, assignment: Assignment) -> bool: ...
    def assignment(
        self, scope: MissionScope, assignment_id: str, lock: bool
    ) -> Assignment | None: ...
    def held_claim(self, scope: MissionScope, assignment_id: str, worker_id: str) -> bool:
        """Whether the worker held any claim generation of the assignment."""
        ...

    def save_assignment(
        self, scope: MissionScope, assignment: Assignment, previous: Assignment
    ) -> bool: ...
    def mission_assignments(self, ref: MissionRef) -> list[Assignment]: ...
    def candidates(
        self, scope: MissionScope, group: CandidateGroup, after: Cursor | None, limit: int
    ) -> list[Scoped[Assignment]]:
        """One keyset page of a product's eligible group in Queued or Running missions."""
        ...

    def scan_cursors(
        self, organization_id: str, worker_id: str
    ) -> dict[tuple[str, CandidateGroup], Cursor]:
        """Where each of the worker's truncated group scans continues, by product and group."""
        ...

    def put_scan_cursor(
        self,
        organization_id: str,
        worker_id: str,
        product_id: str,
        group: CandidateGroup,
        cursor: Cursor | None,
    ) -> None: ...
    def recent_served(self, organization_id: str, limit: int) -> list[Served]: ...
    def pending_deliveries(self, limit: int) -> list[Scoped[Assignment]]: ...
    def expired_leases(self, now: datetime, limit: int) -> list[Scoped[Assignment]]: ...
    def expired_reservations(self, now: datetime, limit: int) -> list[ReservationRecord]: ...
    def log(
        self, scope: MissionScope, mission_id: str | None, event_type: str, detail: Json
    ) -> None:
        """Append to the admission audit log (decisions, deferrals, stale callbacks)."""
        ...


class AdmissionStore(Protocol):
    def transaction(
        self, read_only: bool = False
    ) -> AbstractContextManager[AdmissionTransaction]: ...


@dataclass(frozen=True)
class DispatchRequest:
    """What the runtime receives: stable identity, attempt, generation and deadline."""

    organization_id: str
    product_id: str
    mission_id: str
    assignment_id: str
    operation_key: str
    attempt: int
    generation: int
    worker_id: str
    deadline: datetime


class RuntimeDelivery(Protocol):
    def deliver(self, request: DispatchRequest) -> bool:
        """True on a receipt. False or an exception means the outcome is unknown.

        Implementations must deduplicate by assignment identity and generation; the
        relay may resend the same request after an unknown outcome.
        """
        ...


# -- results ------------------------------------------------------------------------------


@dataclass(frozen=True)
class AdmissionPreview:
    """Dry run: what admission would decide, with blocked prerequisites. Nothing written."""

    outcome: AdmissionOutcome
    reason: str | None
    work_fingerprint: str
    coalesce_with: str | None
    estimate: Resources
    blocked: tuple[str, ...]


@dataclass(frozen=True)
class Lease:
    scope: MissionScope
    assignment_id: str
    mission_id: str
    operation_key: str
    generation: int
    worker_id: str
    lease_expires_at: datetime
    reservation_id: str
    pick: Pick


class CallbackResult(StrEnum):
    ACCEPTED = "accepted"
    DUPLICATE = "duplicate"
    STALE = "stale"


@dataclass(frozen=True)
class AdmissionSettings:
    """Configurable limits; the defaults are placeholders for tests and development."""

    lease_for: timedelta = timedelta(minutes=2)
    cleanup_hold_max: timedelta = timedelta(minutes=30)
    scheduler: SchedulerConfig = SchedulerConfig()
    # Per product, kind and priority group: admissible candidates kept, page size,
    # and rows scanned per claim, so an inadmissible prefix cannot hide later work.
    candidate_limit: int = 8
    candidate_page: int = 32
    candidate_scan_limit: int = 256
    sweep_limit: int = 100


def _reject(code: AdmissionRejection, detail: str) -> AdmissionRejected:
    return AdmissionRejected(code, detail)


PUT_POLICY = "put_policy"
SET_POLICY_STATUS = "set_policy_status"


def _current_version(policy: Policy, expected_version: int | None) -> None:
    """Optimistic concurrency on the control version; ``None`` expected a new policy."""

    if policy.version != expected_version:
        raise _reject(AdmissionRejection.STALE_REVISION, "policy changed")


def _key(value: str, name: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 200:
        raise _reject(AdmissionRejection.INVALID_INPUT, f"{name} must be 1-200 characters")
    return value


class AdmissionService:
    def __init__(
        self,
        store: AdmissionStore,
        missions: MissionService,
        settings: AdmissionSettings = AdmissionSettings(),
        clock: Callable[[], datetime] = utc_now,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self.store = store
        self.missions = missions
        self.settings = settings
        self.clock = clock
        self.new_id = new_id
        # Unset by default: readiness alone decides, as before (see ``ReadinessHolder``).
        self.readiness_holder: ReadinessHolder | None = None

    # -- grants ---------------------------------------------------------------------------

    def granted_actions(self, tx: MissionTransaction, ref: MissionRef) -> frozenset[str]:
        """Mission preauthorization port: only a live, current, enabled policy grants.

        Install as ``MissionService(preauthorized=...)``. Read in the command's own
        transaction, so a suspended, revoked, revised or expired policy grants nothing.
        """

        if not isinstance(tx, GrantReader):
            return frozenset()
        record = tx.admission(ref)
        if record is None or record.policy_id is None:
            return frozenset()
        policy = tx.policy(ref.scope, record.policy_id)
        if (
            policy is None
            or not policy.enabled
            or policy.revision != record.policy_revision
            or self.clock() >= policy.terms.expires_at
            or tx.membership(policy.owner_id, UUID(ref.scope.organization_id)) != Role.OWNER
        ):
            return frozenset()
        return policy.terms.granted_actions & record.work.actions

    # -- owner configuration -------------------------------------------------------------

    def _owner(
        self,
        tx: AdmissionTransaction,
        principal: Principal,
        organization_id: UUID,
        product_id: UUID,
    ) -> MissionScope:
        return MissionService.authorize(tx, principal, organization_id, product_id, True)

    def configure_budget(
        self,
        principal: Principal,
        organization_id: UUID,
        product_id: UUID,
        level: BudgetLevel,
        capacity: Resources,
        cleanup_reserve: Resources = EMPTY,
    ) -> BudgetAccount:
        """Set organization or product capacity; outstanding holds and actuals are kept."""

        level = BudgetLevel(level)
        if level is BudgetLevel.MISSION:
            raise _reject(AdmissionRejection.INVALID_INPUT, "mission budgets come from admission")
        with self.store.transaction() as tx:
            scope = self._owner(tx, principal, organization_id, product_id)
            scope_id = (
                scope.organization_id if level is BudgetLevel.ORGANIZATION else scope.product_id
            )
            key = AccountKey(level, scope_id)
            current = tx.accounts(scope.organization_id, [key], lock=True).get(key)
            try:
                account = BudgetAccount(
                    capacity,
                    cleanup_reserve,
                    current.reserved if current else EMPTY,
                    current.consumed if current else EMPTY,
                    current.overrun if current else EMPTY,
                )
            except ResourceRejected as error:
                raise _reject(AdmissionRejection.INVALID_INPUT, error.detail) from None
            product = None if level is BudgetLevel.ORGANIZATION else scope.product_id
            tx.put_account(scope.organization_id, product, key, account)
            return account

    def register_worker(
        self, principal: Principal, organization_id: UUID, product_id: UUID, worker: Worker
    ) -> None:
        """Owner of ``product_id`` registers a worker; it may serve only owned products."""

        _key(worker.worker_id, "worker_id")
        with self.store.transaction() as tx:
            self._owner(tx, principal, organization_id, product_id)
            for product in worker.products:
                MissionService.authorize(tx, principal, organization_id, UUID(product), True)
            tx.put_worker(str(organization_id), worker)

    def record_readiness(
        self, organization_id: UUID, product_id: UUID, readiness: Readiness
    ) -> None:
        """Authenticated BC11 provisioning source records a verified environment (#49)."""

        scope = MissionScope(str(organization_id), str(product_id))
        with self.store.transaction() as tx:
            if not tx.environment_exists(scope, readiness.environment_id):
                raise ContractError(ErrorCode.NOT_FOUND)
            tx.put_readiness(scope, readiness)

    def put_policy(
        self,
        principal: Principal,
        organization_id: UUID,
        product_id: UUID,
        policy_id: str,
        terms: PolicyTerms,
        expected_version: int | None,
        request_key: str,
    ) -> Policy:
        """Create a disabled policy or revise it. The caller becomes the owner of record.

        ``expected_version`` is the control version read by the caller (``None`` to
        create). The request key is reserved with the input fingerprint and response
        in the write's transaction, after the caller's current authority is checked.
        """

        _key(policy_id, "policy_id")
        command: dict[str, Json] = {
            "command": PUT_POLICY,
            "policy_id": policy_id,
            "expected_version": expected_version,
            "terms": encode_terms(terms),
        }
        with self.store.transaction() as tx:
            scope = self._owner(tx, principal, organization_id, product_id)
            key, replayed = self._policy_request(
                tx, principal, scope, policy_id, request_key, command
            )
            if replayed is not None:
                return replayed
            self._environment(tx, scope, terms.work)
            current = tx.policy(scope, policy_id)
            if current is None:
                if expected_version is not None:
                    raise ContractError(ErrorCode.NOT_FOUND)
                policy = Policy(policy_id, principal.principal_id, terms)
            else:
                _current_version(current, expected_version)
                policy = replace(current.revise(terms), owner_id=principal.principal_id)
            if not tx.put_policy(scope, policy, current):
                raise _reject(AdmissionRejection.STALE_REVISION, "policy changed")
            tx.log(
                scope,
                None,
                "policy.revised",
                {"policy_id": policy_id, "revision": policy.revision, "version": policy.version},
            )
            tx.reserve_principal_request(
                key, PrincipalRequest(fingerprint(command), encode_policy(policy))
            )
            return policy

    def set_policy_status(
        self,
        principal: Principal,
        organization_id: UUID,
        product_id: UUID,
        policy_id: str,
        status: PolicyStatus,
        expected_version: int,
        request_key: str,
    ) -> Policy:
        """Enable, suspend or revoke. Revocation also fences policy-only missions.

        Suspension only stops new admissions; admitted work keeps its grant revision.
        A write against an earlier control version is stale even if the policy has
        since returned to the same status, so a delayed duplicate cannot undo a later
        decision.
        """

        status = PolicyStatus(status)
        _key(policy_id, "policy_id")
        command: dict[str, Json] = {
            "command": SET_POLICY_STATUS,
            "policy_id": policy_id,
            "expected_version": expected_version,
            "status": status.value,
        }
        with self.store.transaction() as tx:
            scope = self._owner(tx, principal, organization_id, product_id)
            key, replayed = self._policy_request(
                tx, principal, scope, policy_id, request_key, command
            )
            if replayed is not None:
                return replayed
            current = tx.policy(scope, policy_id)
            if current is None:
                raise ContractError(ErrorCode.NOT_FOUND)
            _current_version(current, expected_version)
            if current.status is status:
                policy = current  # Already in force: no new version, event or fence.
            else:
                policy = current.with_status(status)
                if not tx.put_policy(scope, policy, current):
                    raise _reject(AdmissionRejection.STALE_REVISION, "policy changed")
                tx.log(
                    scope,
                    None,
                    f"policy.{status.value}",
                    {"policy_id": policy_id, "version": policy.version},
                )
                if status is PolicyStatus.REVOKED:
                    for ref in tx.policy_missions(scope, policy_id):
                        self._fence_if_unauthorized(tx, ref)
            tx.reserve_principal_request(
                key, PrincipalRequest(fingerprint(command), encode_policy(policy))
            )
            return policy

    @staticmethod
    def _policy_request(
        tx: AdmissionTransaction,
        principal: Principal,
        scope: MissionScope,
        policy_id: str,
        request_key: str,
        command: dict[str, Json],
    ) -> tuple[RequestKey, Policy | None]:
        """Serialize on the request key, then on the policy, and replay a recorded write.

        Called after the caller's current authority is checked, so a replay never
        outlives a revoked membership. Rejections reserve nothing.
        """

        _key(request_key, "request_key")
        key = RequestKey(
            UUID(scope.organization_id),
            UUID(scope.product_id),
            principal.principal_id,
            str(command["command"]),
            request_key,
        )
        tx.serialize(request_lock(key))  # Key before policy; occurrences take only the policy.
        tx.serialize(f"policy|{scope.organization_id}|{scope.product_id}|{policy_id}")
        stored = tx.principal_request(key)
        if stored is None:
            return key, None
        if stored.fingerprint != fingerprint(command) or stored.response is None:
            raise _reject(AdmissionRejection.REQUEST_CONFLICT, "request key reused for new input")
        return key, decode_policy(stored.response)

    # -- admission ------------------------------------------------------------------------

    def _environment(self, tx: AdmissionTransaction, scope: MissionScope, work: WorkSpec) -> None:
        if not tx.environment_exists(scope, work.environment_id):
            raise _reject(AdmissionRejection.UNKNOWN_ENVIRONMENT, "environment not in product")

    def _structural_budget(
        self, tx: AdmissionTransaction, scope: MissionScope, work: WorkSpec
    ) -> None:
        """Default deny: every estimated kind needs configured work capacity above it."""

        keys = [
            AccountKey(BudgetLevel.ORGANIZATION, scope.organization_id),
            AccountKey(BudgetLevel.PRODUCT, scope.product_id),
        ]
        accounts = tx.accounts(scope.organization_id, keys, lock=False)
        for key in keys:
            account = accounts.get(key)
            if account is None:
                raise _reject(AdmissionRejection.BUDGET_UNCONFIGURED, f"{key.level} budget")
            work_capacity = account.capacity.minus(account.cleanup_reserve)
            if not work.estimate.fits(work_capacity):
                raise _reject(AdmissionRejection.CAPACITY_EXCEEDED, f"{key.level} capacity")

    def _prerequisites(
        self, tx: AdmissionTransaction, scope: MissionScope, work: WorkSpec, now: datetime
    ) -> tuple[str, ...]:
        """Blocked prerequisites a dry run explains; they gate claims, not admission."""

        blocked = []
        ready = tx.readiness(scope, work.environment_id)
        if ready is None or not ready.ready or now >= ready.valid_until:
            blocked.append("environment_not_ready")
        elif ready.target_revision != work.target_revision:
            blocked.append("target_revision_mismatch")
        keys = [
            AccountKey(BudgetLevel.ORGANIZATION, scope.organization_id),
            AccountKey(BudgetLevel.PRODUCT, scope.product_id),
        ]
        accounts = tx.accounts(scope.organization_id, keys, lock=False)
        for key in keys:
            account = accounts.get(key)
            missing = (
                work.estimate.kinds
                if account is None
                else account.shortfall(work.estimate, Purpose.WORK)
            )
            if missing:
                blocked.append(f"budget:{key.level}:{','.join(sorted(missing))}")
        if not any(
            w.enabled and scope.product_id in w.products and work.capabilities <= w.capabilities
            for w in tx.workers(scope.organization_id)
        ):
            blocked.append("no_capable_worker")
        return tuple(blocked)

    def _draft(self, work: WorkSpec, work_print: str) -> Json:
        return {
            "objective": work.objective,
            "work_fingerprint": work_print,
            "limits": encode_limits(work.limits),
            "repeats": None,
        }

    def _admit_work(
        self,
        tx: AdmissionTransaction,
        scope: MissionScope,
        work: WorkSpec,
        work_print: str,
        origin: Origin,
        fresh: bool,
        actor: tuple[ActorKind, str, str],
        policy: Policy | None,
    ) -> AdmissionResult:
        """Coalesce into equivalent pending work or create a mission, in the caller's UoW."""

        tx.serialize(f"work|{scope.organization_id}|{scope.product_id}|{work_print}")
        existing = None if fresh else tx.pending_equivalent(scope, work_print)
        if existing is not None:
            ref = MissionRef(scope, existing)
            mission = tx.load(ref)
            assert mission is not None
            result = self.missions.perform_in(
                tx,
                ref,
                Command.COALESCE,
                lambda m, r, _: m.coalesce(r, origin, work_print),
                mission.revision,
                actor,
            )
            return AdmissionResult(
                AdmissionOutcome.COALESCED, None, work_print, result.mission, result.event_id
            )
        created = self.missions.create_in(tx, scope, origin, self._draft(work, work_print), actor)
        ref = created.mission.ref
        tx.record_admission(
            AdmissionRecord(
                ref,
                work,
                work_print,
                None if policy is None else policy.policy_id,
                None if policy is None else policy.revision,
                created.mission.created_at,
            )
        )
        tx.put_account(
            scope.organization_id,
            scope.product_id,
            AccountKey(BudgetLevel.MISSION, ref.mission_id),
            BudgetAccount(work.mission_budget),
        )
        return AdmissionResult(
            AdmissionOutcome.CREATED, None, work_print, created.mission, created.event_id
        )

    def admit(
        self,
        principal: Principal,
        organization_id: UUID,
        product_id: UUID,
        request_key: str,
        arguments: Json,
    ) -> AdmissionResult:
        """Admit an explicit request. The same key and input replay the recorded result."""

        result = self._explicit(principal, organization_id, product_id, request_key, arguments)
        assert isinstance(result, AdmissionResult)
        return result

    def preview(
        self,
        principal: Principal,
        organization_id: UUID,
        product_id: UUID,
        request_key: str,
        arguments: Json,
    ) -> AdmissionPreview:
        """Dry run of ``admit`` in a read-only transaction; never contacts a target."""

        result = self._explicit(
            principal, organization_id, product_id, request_key, arguments, dry_run=True
        )
        assert isinstance(result, AdmissionPreview)
        return result

    def _explicit(
        self,
        principal: Principal,
        organization_id: UUID,
        product_id: UUID,
        request_key: str,
        arguments: Json,
        dry_run: bool = False,
    ) -> AdmissionResult | AdmissionPreview:
        _key(request_key, "request_key")
        try:
            request = decode_explicit_request(arguments)
        except ContractViolation as error:
            raise invalid(error) from None
        digest = fingerprint({"command": "admit", "arguments": request.canonical})
        with self.store.transaction(read_only=dry_run) as tx:
            scope = self._owner(tx, principal, organization_id, product_id)
            origin_key = f"request|{principal.principal_id}|{request_key}"
            tx.serialize(f"admission|{organization_id}|{product_id}|{origin_key}")
            stored = tx.find_decision(scope, origin_key)
            if stored is not None:
                if stored[0] != digest:
                    raise _reject(AdmissionRejection.REQUEST_CONFLICT, "request key reused")
                return _recorded(stored[1], request.work.estimate) if dry_run else stored[1]
            self._environment(tx, scope, request.work)
            self._structural_budget(tx, scope, request.work)
            work_print = work_fingerprint(organization_id, product_id, request.work, frozenset())
            if dry_run:
                existing = None if request.fresh else tx.pending_equivalent(scope, work_print)
                return AdmissionPreview(
                    AdmissionOutcome.CREATED if existing is None else AdmissionOutcome.COALESCED,
                    None,
                    work_print,
                    existing,
                    request.work.estimate,
                    self._prerequisites(tx, scope, request.work, self.clock()),
                )
            origin = ExplicitOrigin(principal.principal_id, request_key, digest)
            actor = (ActorKind.PRINCIPAL, principal.principal_id, request_key)
            result = self._admit_work(
                tx, scope, request.work, work_print, origin, request.fresh, actor, None
            )
            tx.record_decision(scope, origin_key, digest, result)
            tx.log(scope, self._mission_id(result), f"admission.{result.outcome}", {})
            return result

    def admit_occurrence(
        self, organization_id: UUID, product_id: UUID, occurrence: Json
    ) -> AdmissionResult:
        """Decide an authenticated policy occurrence once per policy, revision and ID.

        Deferral, suppression, proposals and rejection are recorded with their reason,
        so redelivery returns the same decision. The adapter authenticates the source.
        """

        result = self._occurrence(organization_id, product_id, occurrence)
        assert isinstance(result, AdmissionResult)
        return result

    def preview_occurrence(
        self, organization_id: UUID, product_id: UUID, occurrence: Json
    ) -> AdmissionPreview:
        """Dry run of ``admit_occurrence``; records nothing, so a real delivery decides."""

        result = self._occurrence(organization_id, product_id, occurrence, dry_run=True)
        assert isinstance(result, AdmissionPreview)
        return result

    def _occurrence(
        self,
        organization_id: UUID,
        product_id: UUID,
        occurrence: Json,
        dry_run: bool = False,
    ) -> AdmissionResult | AdmissionPreview:
        try:
            event = decode_occurrence(occurrence)
        except ContractViolation as error:
            raise invalid(error) from None
        digest = fingerprint(encode_occurrence(event))
        scope = MissionScope(str(organization_id), str(product_id))
        origin_key = f"policy|{event.policy_id}|{event.policy_revision}|{event.occurrence_id}"
        with self.store.transaction(read_only=dry_run) as tx:
            if not tx.product_exists(organization_id, product_id):
                raise ContractError(ErrorCode.NOT_FOUND)
            tx.serialize(f"policy|{organization_id}|{product_id}|{event.policy_id}")
            stored = tx.find_decision(scope, origin_key)
            policy = tx.policy(scope, event.policy_id)
            if stored is not None:
                if stored[0] != digest:
                    raise _reject(AdmissionRejection.REQUEST_CONFLICT, "occurrence changed")
                if dry_run and policy is not None:
                    return _recorded(stored[1], policy.terms.work.estimate)
                return stored[1]
            if policy is None:
                raise ContractError(ErrorCode.NOT_FOUND)
            result, updated = self._evaluate(tx, scope, policy, event, dry_run)
            if isinstance(result, AdmissionPreview):
                return result
            tx.record_decision(scope, origin_key, digest, result)
            if updated != policy and not tx.put_policy(scope, updated, policy):
                raise _reject(AdmissionRejection.STALE_REVISION, "policy changed")
            tx.log(
                scope,
                self._mission_id(result),
                f"admission.{result.outcome}",
                {"policy_id": policy.policy_id, "reason": result.reason},
            )
            return result

    def _evaluate(
        self,
        tx: AdmissionTransaction,
        scope: MissionScope,
        policy: Policy,
        event: Occurrence,
        dry_run: bool,
    ) -> tuple[AdmissionResult | AdmissionPreview, Policy]:
        now = self.clock()
        terms = policy.terms
        owner = tx.membership(policy.owner_id, UUID(scope.organization_id)) == Role.OWNER
        active, spend = tx.policy_activity(scope, policy.policy_id, now - terms.spend_window)
        evaluation = evaluate_occurrence(policy, event, now, owner, active, spend)
        granted = terms.granted_actions
        work_print = work_fingerprint(
            UUID(scope.organization_id), UUID(scope.product_id), terms.work, granted
        )
        reason = None if evaluation.reason is None else evaluation.reason.value
        updated = policy
        if evaluation.next_evaluation_at is not None:
            updated = replace(updated, next_evaluation_at=evaluation.next_evaluation_at)
        if evaluation.verdict is Verdict.ADMIT:
            try:
                self._environment(tx, scope, terms.work)
                self._structural_budget(tx, scope, terms.work)
            except AdmissionRejected as error:
                evaluation = replace(evaluation, verdict=Verdict.REJECT)
                reason = error.code.value
        if dry_run:
            existing = (
                tx.pending_equivalent(scope, work_print)
                if evaluation.verdict is Verdict.ADMIT
                else None
            )
            outcome = {
                Verdict.ADMIT: AdmissionOutcome.CREATED,
                Verdict.PROPOSE: AdmissionOutcome.PROPOSED,
                Verdict.DEFER: AdmissionOutcome.DEFERRED,
                Verdict.SUPPRESS: AdmissionOutcome.SUPPRESSED,
                Verdict.REJECT: AdmissionOutcome.REJECTED,
            }[evaluation.verdict]
            if existing is not None:
                outcome = AdmissionOutcome.COALESCED
            preview = AdmissionPreview(
                outcome,
                reason,
                work_print,
                existing,
                terms.work.estimate,
                self._prerequisites(tx, scope, terms.work, now),
            )
            return preview, policy
        if evaluation.verdict is not Verdict.ADMIT:
            outcome = {
                Verdict.PROPOSE: AdmissionOutcome.PROPOSED,
                Verdict.DEFER: AdmissionOutcome.DEFERRED,
                Verdict.SUPPRESS: AdmissionOutcome.SUPPRESSED,
                Verdict.REJECT: AdmissionOutcome.REJECTED,
            }[evaluation.verdict]
            return AdmissionResult(outcome, reason, work_print, None, None), updated
        origin = PolicyOrigin(
            policy.policy_id, policy.revision, event.occurrence_id, policy.owner_id
        )
        source = f"policy:{policy.policy_id}:{policy.revision}"
        actor = (ActorKind.SOURCE, source, event.occurrence_id)
        result = self._admit_work(tx, scope, terms.work, work_print, origin, False, actor, policy)
        if result.outcome is AdmissionOutcome.CREATED:
            updated = replace(updated, last_admitted_at=now)
        return result, updated

    @staticmethod
    def _mission_id(result: AdmissionResult) -> str | None:
        return None if result.mission is None else result.mission.ref.mission_id

    # -- authority ------------------------------------------------------------------------

    def _authority_problem(
        self, tx: AdmissionTransaction, mission: Mission, now: datetime
    ) -> str | None:
        """Recheck current authority: one origin must still authorize, approval included."""

        organization = UUID(mission.ref.scope.organization_id)
        if mission.approval is not None and (
            tx.membership(mission.approval.approver_id, organization) != Role.OWNER
        ):
            return "approver_unauthorized"
        if mission.approval is not None and now >= mission.approval.expires_at:
            return "approval_expired"
        for origin in mission.origins:
            if isinstance(origin, ExplicitOrigin):
                if tx.membership(origin.principal_id, organization) == Role.OWNER:
                    return None
                continue
            policy = tx.policy(mission.ref.scope, origin.policy_id)
            if (
                policy is not None
                and policy.status in (PolicyStatus.ENABLED, PolicyStatus.SUSPENDED)
                and policy.revision == origin.policy_revision
                and now < policy.terms.expires_at
                and tx.membership(policy.owner_id, organization) == Role.OWNER
            ):
                return None
        return "authority_revoked"

    def _fence_if_unauthorized(self, tx: AdmissionTransaction, ref: MissionRef) -> int:
        """Stop work no origin authorizes any more and cancel its mission; count stops."""

        mission = tx.load(ref)
        if mission is None or mission.terminal:
            return 0
        problem = self._authority_problem(tx, mission, self.clock())
        if problem is None:
            return 0
        stopped = self._stop_assignments(tx, ref, problem)
        if mission.state is not MissionState.CANCELLING:
            reason = Reason(ReasonCode.POLICY_REVOKED, problem)
            self._mission_command(
                tx, ref, Command.CANCEL, lambda m, r, _: m.cancel(r, reason), f"fence:{problem}"
            )
        return stopped

    def _mission_command(
        self, tx: AdmissionTransaction, ref: MissionRef, command: Command, apply: Apply, cause: str
    ) -> Mission:
        mission = tx.load(ref)
        assert mission is not None
        actor = (ActorKind.SOURCE, SCHEDULER, cause)
        return self.missions.perform_in(tx, ref, command, apply, mission.revision, actor).mission

    # -- assignments ---------------------------------------------------------------------------

    def enqueue(self, organization_id: UUID, product_id: UUID, mission_id: UUID) -> list[str]:
        """Create eligible assignments for ready tasks of the current authorized plan.

        Idempotent per mission, plan revision and task. Called by the mission event
        consumer after queueing and internally after a task completes.
        """

        scope = MissionScope(str(organization_id), str(product_id))
        with self.store.transaction() as tx:
            if not tx.product_exists(organization_id, product_id):
                raise ContractError(ErrorCode.NOT_FOUND)
            return self._enqueue(tx, MissionRef(scope, str(mission_id)))

    def _enqueue(self, tx: AdmissionTransaction, ref: MissionRef) -> list[str]:
        mission = tx.load(ref)
        record = tx.admission(ref)
        if mission is None or record is None:
            raise ContractError(ErrorCode.NOT_FOUND)
        plan = mission.plan
        if (
            mission.state not in DISPATCHABLE
            or plan is None
            or mission.authorized_plan != plan.revision
        ):
            return []
        conditional = sorted(
            f"{e.before}->{e.after}" for e in plan.edges if e.kind is EdgeKind.CONDITIONAL
        )
        if conditional:
            # No trusted predicate evaluator exists yet, so an unresolved branch must never
            # run. Refuse the plan before any assignment, reservation or target contact.
            refusal = PlanRefusal.CONDITIONAL_EDGE_UNSUPPORTED
            tx.log(
                ref.scope,
                ref.mission_id,
                "plan.refused",
                {"plan_revision": plan.revision, "reason": refusal.value, "edges": conditional},
            )
            reason = Reason(ReasonCode.UNRESOLVED_REQUIREMENT, refusal.value)
            self._mission_command(
                tx, ref, Command.CANCEL, lambda m, r, _: m.cancel(r, reason), f"plan:{refusal}"
            )
            return []
        existing = {
            a.task_id: a for a in tx.mission_assignments(ref) if a.plan_revision == plan.revision
        }
        done = {t for t, a in existing.items() if a.status is AssignmentStatus.COMPLETED}
        created = []
        now = self.clock()
        for task in plan.tasks:
            before = {e.before for e in plan.edges if e.after == task.task_id}
            if task.task_id in existing or not before <= done:
                continue
            assignment = Assignment(
                assignment_id=str(self.new_id()),
                mission_id=ref.mission_id,
                plan_revision=plan.revision,
                task_id=task.task_id,
                kind=record.work.kind,
                priority=record.work.priority,
                capabilities=record.work.capabilities,
                environment_id=record.work.environment_id,
                estimate=record.work.estimate,
                max_attempts=task.max_attempts,
                deadline=mission.created_at + mission.limits.max_elapsed,
                enqueued_at=now,
            )
            if tx.add_assignment(ref.scope, assignment):
                created.append(assignment.assignment_id)
        return created

    def claim(self, organization_id: UUID, worker_id: str) -> Lease | None:
        """Claim the scheduler's next eligible assignment for an authenticated worker."""

        now = self.clock()
        organization = str(organization_id)
        with self.store.transaction() as tx:
            worker = tx.worker(organization, worker_id)
            if worker is None or not worker.enabled:
                raise ContractError(ErrorCode.FORBIDDEN)
            eligible = self._eligible(tx, organization, worker, now)
            if not eligible:
                return None
            by_key = {item.value.assignment_id: item for item in eligible}
            candidates = [
                Candidate(
                    item.value.assignment_id,
                    item.scope.product_id,
                    item.value.kind,
                    item.value.priority,
                    item.value.enqueued_at,
                )
                for item in eligible
            ]
            recent = tx.recent_served(organization, self.settings.scheduler.fairness_window)
            for pick in order(candidates, recent, self.settings.scheduler, now):
                item = by_key[pick.candidate.key]
                try:
                    with tx.savepoint():
                        return self._claim_one(tx, item, worker, pick, now)
                except (AssignmentRejected, ResourceRejected, MissionRejected, _Skip):
                    continue  # Lost a race or a recheck; the savepoint undid this attempt.
            return None

    def _eligible(
        self, tx: AdmissionTransaction, organization: str, worker: Worker, now: datetime
    ) -> list[Scoped[Assignment]]:
        """Filter permission, capability, bounds, readiness and budget before ordering.

        Every product, kind and priority group is paged separately by keyset, so a
        flood in one group cannot hide another group. Each group keeps at most
        ``candidate_limit`` items and examines at most ``candidate_scan_limit`` rows per
        claim. A per-worker cursor makes progress across claims: a scan that runs out
        of budget continues after the inadmissible rows it examined, and a scan that
        reaches the end of its group wraps to the head, up to where it started.
        """

        readiness: dict[tuple[str, str, str | None], bool] = {}
        cursors = tx.scan_cursors(organization, worker.worker_id)
        eligible: list[Scoped[Assignment]] = []
        for product in sorted(worker.products):
            scope = MissionScope(organization, product)
            for group in GROUPS:
                start = cursors.get((product, group))
                kept, cursor = self._scan_group(tx, scope, group, worker, start, readiness, now)
                eligible.extend(kept)
                if cursor != start:
                    tx.put_scan_cursor(organization, worker.worker_id, product, group, cursor)
        return eligible

    def _scan_group(
        self,
        tx: AdmissionTransaction,
        scope: MissionScope,
        group: CandidateGroup,
        worker: Worker,
        start: Cursor | None,
        readiness: dict[tuple[str, str, str | None], bool],
        now: datetime,
    ) -> tuple[list[Scoped[Assignment]], Cursor | None]:
        """Examine one group from ``start``, then from its head up to ``start``.

        The returned cursor moves only past rows found inadmissible before the first
        admissible row, so no row is skipped unexamined and the oldest admissible row
        stays first in line. Rows behind the cursor are examined again on the next wrap.
        """

        settings = self.settings
        kept: list[Scoped[Assignment]] = []
        scanned = 0
        cursor, advancing = start, True
        passes: list[tuple[Cursor | None, Cursor | None]] = [(start, None)]
        for after, stop in passes:
            while True:
                limit = min(settings.candidate_page, settings.candidate_scan_limit - scanned)
                if limit <= 0 or len(kept) >= settings.candidate_limit:
                    return kept, cursor  # Truncated: the cursor says where to continue.
                page = tx.candidates(scope, group, after, limit)
                rows = [i for i in page if stop is None or _position(i) <= stop]
                keys = {
                    AccountKey(BudgetLevel.ORGANIZATION, scope.organization_id),
                    AccountKey(BudgetLevel.PRODUCT, scope.product_id),
                    *(AccountKey(BudgetLevel.MISSION, i.value.mission_id) for i in rows),
                }
                accounts = tx.accounts(scope.organization_id, sorted(keys, key=_order), lock=False)
                for item in rows:
                    if len(kept) >= settings.candidate_limit:
                        return kept, cursor
                    scanned += 1
                    if self._admissible(tx, item, worker, accounts, readiness, now):
                        kept.append(item)
                        advancing = False
                    elif advancing:
                        cursor = _position(item)
                if len(rows) < limit:
                    break  # This pass reached its end.
                after = _position(rows[-1])
            if start is not None and len(passes) == 1:
                if advancing:
                    cursor = None  # Nothing admissible after start: continue from the head.
                passes.append((None, start))
        # The whole group was examined.
        return kept, None if advancing else cursor

    def _admissible(
        self,
        tx: AdmissionTransaction,
        item: Scoped[Assignment],
        worker: Worker,
        accounts: dict[AccountKey, BudgetAccount],
        readiness: dict[tuple[str, str, str | None], bool],
        now: datetime,
    ) -> bool:
        assignment = item.value
        if assignment.claimable(worker.capabilities, now) is not None:
            return False
        ready_key = (item.scope.product_id, assignment.mission_id, assignment.expected_fingerprint)
        if ready_key not in readiness:
            readiness[ready_key] = self._readiness_problem(tx, item, now) is None
        if not readiness[ready_key]:
            return False
        levels = [
            AccountKey(BudgetLevel.ORGANIZATION, item.scope.organization_id),
            AccountKey(BudgetLevel.PRODUCT, item.scope.product_id),
            AccountKey(BudgetLevel.MISSION, assignment.mission_id),
        ]
        return all(
            k in accounts and not accounts[k].shortfall(assignment.estimate, Purpose.WORK)
            for k in levels
        )

    def _readiness_problem(
        self, tx: AdmissionTransaction, item: Scoped[Assignment], now: datetime
    ) -> str | None:
        assignment = item.value
        record = tx.admission(MissionRef(item.scope, assignment.mission_id))
        ready = tx.readiness(item.scope, assignment.environment_id)
        if record is None or ready is None or not ready.ready or now >= ready.valid_until:
            return "environment_not_ready"
        if ready.target_revision != record.work.target_revision:
            return "target_revision_mismatch"
        if (
            assignment.expected_fingerprint is not None
            and ready.fingerprint != assignment.expected_fingerprint
        ):
            return "fingerprint_changed"
        holder = self.readiness_holder
        if holder is not None and not holder.holds(
            item.scope, assignment.environment_id, assignment.mission_id, now
        ):
            return "environment_not_held"
        return None

    def _claim_one(
        self,
        tx: AdmissionTransaction,
        item: Scoped[Assignment],
        worker: Worker,
        pick: Pick,
        now: datetime,
    ) -> Lease:
        scope = item.scope
        current = tx.assignment(scope, item.value.assignment_id, lock=True)
        if current is None:
            raise _Skip()
        ref = MissionRef(scope, current.mission_id)
        mission = tx.load(ref)
        if mission is None or mission.state not in DISPATCHABLE:
            raise _Skip()
        if self._authority_problem(tx, mission, now) is not None:
            raise _Skip()
        problem = self._readiness_problem(tx, Scoped(scope, current), now)
        ready = tx.readiness(scope, current.environment_id)
        if problem is not None or ready is None:
            raise _Skip()
        claimed = current.claim(
            worker.worker_id, worker.capabilities, ready.fingerprint, now, self.settings.lease_for
        )
        if not tx.save_assignment(scope, claimed, current):
            raise _Skip()
        assert claimed.lease_expires_at is not None
        reservation = self._reserve(
            tx,
            scope,
            current.mission_id,
            claimed.assignment_id,
            claimed.estimate,
            Purpose.WORK,
            claimed.lease_expires_at,
        )
        if mission.state is MissionState.QUEUED:
            # Rechecks plan authorization, approval expiry and the elapsed bound.
            self._mission_command(
                tx,
                ref,
                Command.START,
                lambda m, r, at: m.start(r, at),
                f"claim:{claimed.assignment_id}",
            )
        tx.log(
            scope,
            current.mission_id,
            "assignment.claimed",
            {
                "assignment_id": claimed.assignment_id,
                "generation": claimed.generation,
                "worker_id": worker.worker_id,
                "rule": pick.rule.value,
                "effective_priority": pick.effective_priority.value,
                "queue_delay_s": pick.queue_delay.total_seconds(),
                "product_served": pick.product_served,
                "product_weight": pick.product_weight,
                "kind": claimed.kind.value,
            },
        )
        return Lease(
            scope,
            claimed.assignment_id,
            claimed.mission_id,
            claimed.operation_key,
            claimed.generation,
            worker.worker_id,
            claimed.lease_expires_at,
            reservation,
            pick,
        )

    # -- reservations --------------------------------------------------------------------------

    def _reserve(
        self,
        tx: AdmissionTransaction,
        scope: MissionScope,
        mission_id: str,
        assignment_id: str | None,
        amount: Resources,
        purpose: Purpose,
        expires_at: datetime,
    ) -> str:
        record = ReservationRecord(
            str(self.new_id()),
            scope.organization_id,
            scope.product_id,
            mission_id,
            assignment_id,
            Reservation(amount, purpose, expires_at),
        )
        keys = sorted(record.keys, key=_order)
        accounts = tx.accounts(scope.organization_id, keys, lock=True)
        for key in keys:
            account = accounts.get(key)
            if account is None:
                raise ResourceRejected(ResourceRejection.INSUFFICIENT, f"{key.level} missing")
            tx.put_account(
                scope.organization_id, _product(key, scope), key, account.reserve(amount, purpose)
            )
        tx.put_reservation(record, new=True)
        tx.log(
            scope,
            mission_id,
            "reservation.created",
            {
                "reservation_id": record.reservation_id,
                "purpose": purpose.value,
                "held": encode_resources(amount),
            },
        )
        return record.reservation_id

    def _release(self, tx: AdmissionTransaction, record: ReservationRecord, cause: str) -> None:
        released, returned = record.reservation.release()
        if released == record.reservation:
            return
        scope = MissionScope(record.organization_id, record.product_id)
        keys = sorted(record.keys, key=_order)
        accounts = tx.accounts(record.organization_id, keys, lock=True)
        for key in keys:
            tx.put_account(
                record.organization_id, _product(key, scope), key, accounts[key].release(returned)
            )
        tx.put_reservation(replace(record, reservation=released), new=False)
        tx.log(
            scope,
            record.mission_id,
            "reservation.released",
            {
                "reservation_id": record.reservation_id,
                "returned": encode_resources(returned),
                "cause": cause,
            },
        )

    def reserve_cleanup(
        self,
        organization_id: UUID,
        product_id: UUID,
        mission_id: UUID,
        amount: Resources,
        until: datetime,
    ) -> str:
        """Reserve protected cleanup capacity; allowed in any mission state.

        A system use case standing in for BC11 cleanup (#49). Holds are bounded by
        ``cleanup_hold_max``, so an abandoned hold returns to the reserve.
        """

        if until > self.clock() + self.settings.cleanup_hold_max:
            raise ResourceRejected(
                ResourceRejection.INVALID_INPUT, "cleanup hold exceeds cleanup_hold_max"
            )
        scope = MissionScope(str(organization_id), str(product_id))
        with self.store.transaction() as tx:
            if tx.load(MissionRef(scope, str(mission_id))) is None:
                raise ContractError(ErrorCode.NOT_FOUND)
            return self._reserve(tx, scope, str(mission_id), None, amount, Purpose.CLEANUP, until)

    def release(self, organization_id: UUID, product_id: UUID, reservation_id: str) -> None:
        """Release a cleanup hold early.

        Work holds are released only by settlement, cancellation or expiry, which know
        whether the work may have started.
        """

        scope = MissionScope(str(organization_id), str(product_id))
        with self.store.transaction() as tx:
            record = tx.reservation(scope, reservation_id, lock=True)
            if record is None:
                raise ContractError(ErrorCode.NOT_FOUND)
            if record.reservation.purpose is not Purpose.CLEANUP:
                raise ContractError(ErrorCode.FORBIDDEN)
            self._release(tx, record, "requested")

    def record_usage(
        self,
        organization_id: UUID,
        product_id: UUID,
        worker_id: str,
        reservation_id: str,
        usage_event_id: str,
        amount: Resources,
    ) -> CallbackResult:
        """Charge actual usage exactly once per scoped usage event identity.

        Usage from a stale generation is still charged: it is a fact about consumption.
        """

        _key(usage_event_id, "usage_event_id")
        scope = MissionScope(str(organization_id), str(product_id))
        with self.store.transaction() as tx:
            _worker_in(tx, scope, worker_id)
            record = tx.reservation(scope, reservation_id, lock=True)
            if record is None:
                raise ContractError(ErrorCode.NOT_FOUND)
            # Cleanup holds have no claim holder; their usage is a system path (#49).
            if record.assignment_id is None or not tx.held_claim(
                scope, record.assignment_id, worker_id
            ):
                raise ContractError(ErrorCode.FORBIDDEN)
            if not tx.record_usage(scope, usage_event_id, reservation_id, amount):
                return CallbackResult.DUPLICATE
            updated, usage = record.reservation.record_usage(amount)
            keys = sorted(record.keys, key=_order)
            accounts = tx.accounts(scope.organization_id, keys, lock=True)
            for key in keys:
                tx.put_account(
                    scope.organization_id, _product(key, scope), key, accounts[key].charge(usage)
                )
            tx.put_reservation(replace(record, reservation=updated), new=False)
            if usage.overrun:
                tx.log(
                    scope,
                    record.mission_id,
                    "usage.overrun",
                    {"reservation_id": reservation_id, "overrun": encode_resources(usage.overrun)},
                )
            return CallbackResult.ACCEPTED

    # -- worker callbacks -----------------------------------------------------------------------

    def heartbeat(
        self,
        organization_id: UUID,
        product_id: UUID,
        worker_id: str,
        assignment_id: str,
        generation: int,
    ) -> datetime:
        """Renew a live lease and its reservation; an expired lease is never revived."""

        now = self.clock()
        scope = MissionScope(str(organization_id), str(product_id))
        with self.store.transaction() as tx:
            _worker_in(tx, scope, worker_id)
            current = tx.assignment(scope, assignment_id, lock=True)
            if current is None:
                raise ContractError(ErrorCode.NOT_FOUND)
            renewed = current.heartbeat(generation, worker_id, now, self.settings.lease_for)
            assert renewed.lease_expires_at is not None
            if not tx.save_assignment(scope, renewed, current):
                raise _stale()
            record = tx.active_reservation(scope, assignment_id)
            if record is not None:
                held = record.reservation.renew(now, renewed.lease_expires_at)
                tx.put_reservation(replace(record, reservation=held), new=False)
            return renewed.lease_expires_at

    def complete(
        self,
        organization_id: UUID,
        product_id: UUID,
        worker_id: str,
        assignment_id: str,
        generation: int,
        outcome: Outcome,
    ) -> CallbackResult:
        """Settle an attempt. Stale callbacks are logged as late observations only."""

        now = self.clock()
        outcome = Outcome(outcome)
        scope = MissionScope(str(organization_id), str(product_id))
        with self.store.transaction() as tx:
            _worker_in(tx, scope, worker_id)
            current = tx.assignment(scope, assignment_id, lock=True)
            if current is None:
                raise ContractError(ErrorCode.NOT_FOUND)
            try:
                settled = current.complete(generation, worker_id, outcome, now)
            except AssignmentRejected as error:
                tx.log(
                    scope,
                    current.mission_id,
                    "assignment.late_observation",
                    {
                        "assignment_id": assignment_id,
                        "generation": generation,
                        "current_generation": current.generation,
                        "worker_id": worker_id,
                        "outcome": outcome.value,
                        "rejected": error.code.value,
                    },
                )
                return CallbackResult.STALE
            if settled == current:
                return CallbackResult.DUPLICATE
            if not tx.save_assignment(scope, settled, current):
                raise _stale()
            self._after_settlement(tx, scope, settled, f"complete:{outcome.value}")
            return CallbackResult.ACCEPTED

    def _after_settlement(
        self, tx: AdmissionTransaction, scope: MissionScope, assignment: Assignment, cause: str
    ) -> None:
        """Release holds, interrupt on uncertainty, enqueue successors or evaluate."""

        ref = MissionRef(scope, assignment.mission_id)
        if assignment.status is not AssignmentStatus.UNCERTAIN:
            record = tx.active_reservation(scope, assignment.assignment_id)
            if record is not None:
                self._release(tx, record, cause)
        tx.log(
            scope,
            assignment.mission_id,
            f"assignment.{assignment.status.value}",
            {
                "assignment_id": assignment.assignment_id,
                "generation": assignment.generation,
                "cause": cause,
            },
        )
        mission = tx.load(ref)
        if mission is None:
            return
        if mission.state is not MissionState.RUNNING or assignment.status is (
            AssignmentStatus.UNCERTAIN
        ):
            present = assignment.status is AssignmentStatus.COMPLETED
            found = Reconciliation.PRESENT if present else Reconciliation.ABSENT
            self.track_effects(tx, ref, cause, found)
            return
        if assignment.status is AssignmentStatus.COMPLETED:
            self._enqueue(tx, ref)
        self._evaluate_if_settled(tx, ref, cause)

    def _evaluate_if_settled(self, tx: AdmissionTransaction, ref: MissionRef, cause: str) -> None:
        """Evaluate once nothing is open: every task ran, or a failure blocks the rest."""

        mission = tx.load(ref)
        assert mission is not None
        plan = mission.plan
        assert plan is not None
        current = [a for a in tx.mission_assignments(ref) if a.plan_revision == plan.revision]
        unfinished = any(a.status is not AssignmentStatus.COMPLETED for a in current)
        if all(a.settled for a in current) and (len(current) == len(plan.tasks) or unfinished):
            self._mission_command(
                tx, ref, Command.BEGIN_EVALUATION, lambda m, r, _: m.begin_evaluation(r), cause
            )

    # -- unknown effects (#46) -----------------------------------------------------------------

    def track_effects(
        self,
        tx: AdmissionTransaction,
        ref: MissionRef,
        cause: str,
        found: Reconciliation = Reconciliation.ABSENT,
    ) -> Mission | None:
        """Keep the mission's unknown-effect flag in step with its assignments.

        Work that may have committed without a settled outcome flags the mission:
        Running enters Recovering; a paused, blocked or cancelling mission records it
        and cannot resume or finish cancelling. Once no such work remains, the flag is
        cleared from the settled records with ``found`` describing the last one; a
        mission requeued by that is resumed. Runs in the caller's transaction.
        """

        # Concurrent settlements of different assignments of one mission take turns, so
        # the last one sees every other settlement committed and clears the flag.
        tx.serialize(effects_lock(ref))
        mission = tx.load(ref)
        if mission is None or mission.terminal:
            return mission
        unresolved = self.effects_unresolved(tx, ref)
        if unresolved and not mission.unknown_effect and mission.state in FLAGGABLE:
            return self._mission_command(
                tx, ref, Command.INTERRUPT, lambda m, r, _: m.interrupt(r, cause), cause
            )
        if unresolved or not mission.unknown_effect:
            return mission
        mission = self._mission_command(
            tx, ref, Command.RECONCILE, lambda m, r, now: m.reconcile(r, found, now), cause
        )
        if mission.state is MissionState.QUEUED:
            self._resume_after_recovery(tx, ref, cause)
        return tx.load(ref)

    def effects_unresolved(self, tx: MissionTransaction, ref: MissionRef) -> bool:
        """Mission port: an assignment may hold an effect that recovery has not settled."""

        if not isinstance(tx, AssignmentReader):
            return False
        return any(_unresolved(a) for a in tx.mission_assignments(ref))

    def block_unresolved(self, tx: AdmissionTransaction, ref: MissionRef, cause: str) -> None:
        """An inconclusive lookup blocks a recovering mission; elsewhere it changes nothing."""

        mission = tx.load(ref)
        if mission is not None and mission.state is MissionState.RECOVERING:
            self._mission_command(
                tx,
                ref,
                Command.RECONCILE,
                lambda m, r, now: m.reconcile(r, Reconciliation.INCONCLUSIVE, now),
                cause,
            )

    def recheck_authority(self, tx: AdmissionTransaction, ref: MissionRef) -> None:
        """Fence and cancel work that no origin authorizes any more, in this transaction."""

        self._fence_if_unauthorized(tx, ref)

    def release_hold(
        self, tx: AdmissionTransaction, scope: MissionScope, assignment_id: str, cause: str
    ) -> bool:
        """Release the assignment's active work hold once; False if none is active."""

        record = tx.active_reservation(scope, assignment_id)
        if record is None:
            return False
        self._release(tx, record, cause)
        return True

    def _resume_after_recovery(self, tx: AdmissionTransaction, ref: MissionRef, cause: str) -> None:
        """Enqueue successors of reconciled work; restart and evaluate if nothing is open.

        Otherwise the next claim starts the mission, as for any queued mission.
        """

        self._enqueue(tx, ref)
        mission = tx.load(ref)
        assert mission is not None and mission.plan is not None
        revision = mission.plan.revision
        current = [a for a in tx.mission_assignments(ref) if a.plan_revision == revision]
        if not current or not all(a.settled for a in current):
            return
        try:
            with tx.savepoint():
                self._mission_command(
                    tx, ref, Command.START, lambda m, r, at: m.start(r, at), cause
                )
        except MissionRejected as error:
            detail: Json = {"reason": error.code.value}
            tx.log(ref.scope, ref.mission_id, "recovery.restart_refused", detail)
            return
        self._evaluate_if_settled(tx, ref, cause)

    # -- relay and sweeper ----------------------------------------------------------------------

    def deliver_pending(self, runtime: RuntimeDelivery, limit: int = 50) -> list[str]:
        """Relay dispatch intents to the runtime port; no transaction spans the call.

        Before sending, authority, mission state, readiness, fingerprint, lease and
        reservation are rechecked; failing work is fenced instead of sent.
        """

        delivered = []
        with self.store.transaction() as tx:
            pending = tx.pending_deliveries(limit)
        for item in pending:
            request = self._begin_send(item)
            if request is None:
                continue
            try:
                ok = runtime.deliver(request)
            except Exception:  # noqa: BLE001 - any failure leaves the outcome unknown.
                ok = False
            with self.store.transaction() as tx:
                current = tx.assignment(item.scope, request.assignment_id, lock=True)
                if current is None:
                    continue
                try:
                    recorded = current.record_delivery(request.generation, ok)
                except AssignmentRejected:
                    tx.log(
                        item.scope,
                        current.mission_id,
                        "delivery.late_receipt",
                        {
                            "assignment_id": request.assignment_id,
                            "generation": request.generation,
                            "delivered": ok,
                        },
                    )
                    continue
                tx.save_assignment(item.scope, recorded, current)
                tx.log(
                    item.scope,
                    current.mission_id,
                    "delivery.delivered" if ok else "delivery.unknown",
                    {"assignment_id": request.assignment_id, "generation": request.generation},
                )
                if ok:
                    delivered.append(request.assignment_id)
        return delivered

    def _begin_send(self, item: Scoped[Assignment]) -> DispatchRequest | None:
        now = self.clock()
        scope = item.scope
        with self.store.transaction() as tx:
            current = tx.assignment(scope, item.value.assignment_id, lock=True)
            if current is None or current.status is not AssignmentStatus.CLAIMED:
                return None
            ref = MissionRef(scope, current.mission_id)
            mission = tx.load(ref)
            record = tx.active_reservation(scope, current.assignment_id)
            problem = (
                "mission_not_running"
                if mission is None or mission.state is not MissionState.RUNNING
                else self._authority_problem(tx, mission, now)
                or self._readiness_problem(tx, Scoped(scope, current), now)
                or (
                    "reservation_inactive"
                    if record is None or record.reservation.expired(now)
                    else None
                )
            )
            if problem is not None:
                self._stop_one(tx, scope, current, problem)
                return None
            try:
                sending = current.begin_send(current.generation, now)
            except AssignmentRejected as error:
                tx.log(
                    scope,
                    current.mission_id,
                    "delivery.refused",
                    {"assignment_id": current.assignment_id, "reason": error.code.value},
                )
                return None
            if not tx.save_assignment(scope, sending, current):
                return None
            assert sending.worker_id is not None
            return DispatchRequest(
                scope.organization_id,
                scope.product_id,
                sending.mission_id,
                sending.assignment_id,
                sending.operation_key,
                sending.attempts,
                sending.generation,
                sending.worker_id,
                sending.deadline,
            )

    def expire(self) -> int:
        """Fence expired leases and release expired holds of settled work."""

        now = self.clock()
        count = 0
        with self.store.transaction() as tx:
            for item in tx.expired_leases(now, self.settings.sweep_limit):
                current = tx.assignment(item.scope, item.value.assignment_id, lock=True)
                if current is None:
                    continue
                fenced = current.expire(now)
                if fenced is None or not tx.save_assignment(item.scope, fenced, current):
                    continue
                self._after_settlement(tx, item.scope, fenced, "lease_expired")
                count += 1
            for record in tx.expired_reservations(now, self.settings.sweep_limit):
                scope = MissionScope(record.organization_id, record.product_id)
                if record.assignment_id is not None:
                    assignment = tx.assignment(scope, record.assignment_id, lock=False)
                    if assignment is not None and (
                        assignment.status is AssignmentStatus.UNCERTAIN
                        or (
                            assignment.status is AssignmentStatus.CLAIMED
                            and assignment.delivery in MAY_HAVE_STARTED
                        )
                    ):
                        continue  # Possibly still consuming; #46 releases after reconciling.
                self._release(tx, record, "expired")
                count += 1
        return count

    # -- cancellation and revocation ------------------------------------------------------------

    def settle_mission(self, organization_id: UUID, product_id: UUID, mission_id: UUID) -> int:
        """Fence assignments of a cancelling, terminal or no-longer-authorized mission."""

        scope = MissionScope(str(organization_id), str(product_id))
        ref = MissionRef(scope, str(mission_id))
        with self.store.transaction() as tx:
            mission = tx.load(ref)
            if mission is None:
                raise ContractError(ErrorCode.NOT_FOUND)
            if mission.state is MissionState.CANCELLING or mission.terminal:
                stopped = self._stop_assignments(tx, ref, "mission_" + mission.state.value)
            else:
                stopped = self._fence_if_unauthorized(tx, ref)
            # Started work that was asked to stop may still commit: cancellation waits.
            self.track_effects(tx, ref, "stop_requested")
            return stopped

    def _stop_assignments(self, tx: AdmissionTransaction, ref: MissionRef, reason: str) -> int:
        count = 0
        for assignment in tx.mission_assignments(ref):
            if not assignment.settled:
                current = tx.assignment(ref.scope, assignment.assignment_id, lock=True)
                if current is not None and self._stop_one(tx, ref.scope, current, reason):
                    count += 1
        return count

    def _stop_one(
        self, tx: AdmissionTransaction, scope: MissionScope, current: Assignment, reason: str
    ) -> bool:
        stopped = current.stop(reason)
        if stopped == current or not tx.save_assignment(scope, stopped, current):
            return False
        if stopped.status is AssignmentStatus.CANCELLED:
            record = tx.active_reservation(scope, current.assignment_id)
            if record is not None:
                self._release(tx, record, reason)
        tx.log(
            scope,
            current.mission_id,
            "assignment.stopped",
            {
                "assignment_id": current.assignment_id,
                "status": stopped.status.value,
                "stop_requested": stopped.stop_requested,
                "reason": reason,
                "delivery": current.delivery.value,
            },
        )
        return True


# States that record an unknown effect: Running enters Recovering, the others keep
# their state (``Mission.interrupt``).
FLAGGABLE = frozenset(
    {MissionState.RUNNING, MissionState.PAUSED, MissionState.BLOCKED, MissionState.CANCELLING}
)


def _unresolved(assignment: Assignment) -> bool:
    """May have committed without a settled outcome, and no worker will continue it."""

    return assignment.status is AssignmentStatus.UNCERTAIN or (
        assignment.status is AssignmentStatus.CLAIMED
        and assignment.stop_requested
        and assignment.delivery in MAY_HAVE_STARTED
    )


def _position(item: Scoped[Assignment]) -> Cursor:
    return item.value.enqueued_at, item.value.assignment_id


def _worker_in(tx: AdmissionTransaction, scope: MissionScope, worker_id: str) -> Worker:
    """Require a registered, enabled worker that still serves the product."""

    worker = tx.worker(scope.organization_id, worker_id)
    if worker is None or not worker.enabled or scope.product_id not in worker.products:
        raise ContractError(ErrorCode.FORBIDDEN)
    return worker


class _Skip(Exception):
    """A candidate failed a recheck inside its savepoint."""


@runtime_checkable
class AssignmentReader(Protocol):
    def mission_assignments(self, ref: MissionRef) -> list[Assignment]: ...


@runtime_checkable
class GrantReader(Protocol):
    def admission(self, ref: MissionRef) -> AdmissionRecord | None: ...
    def policy(self, scope: MissionScope, policy_id: str) -> Policy | None: ...


def _recorded(result: AdmissionResult, estimate: Resources) -> AdmissionPreview:
    """Preview of a request or occurrence that was already decided."""

    mission = None if result.mission is None else result.mission.ref.mission_id
    return AdmissionPreview(
        result.outcome, result.reason, result.work_fingerprint, mission, estimate, ("decided",)
    )


def _order(key: AccountKey) -> tuple[int, str]:
    return (list(BudgetLevel).index(key.level), key.scope_id)


def _product(key: AccountKey, scope: MissionScope) -> str | None:
    return None if key.level is BudgetLevel.ORGANIZATION else scope.product_id


def _stale() -> AssignmentRejected:
    return AssignmentRejected(AssignmentRejection.STALE_GENERATION, "another change won")


def wire(
    store: AdmissionStore,
    settings: AdmissionSettings = AdmissionSettings(),
    clock: Callable[[], datetime] = utc_now,
    new_id: Callable[[], UUID] = uuid4,
) -> AdmissionService:
    """Compose mission and admission use cases over one store; policy grants preauthorize."""

    missions = MissionService(store, clock, new_id)
    service = AdmissionService(store, missions, settings, clock, new_id)
    missions.preauthorized = service.granted_actions
    missions.effects_unresolved = service.effects_unresolved
    return service


__all__ = [
    "AccountKey",
    "AdmissionPreview",
    "AdmissionRecord",
    "AdmissionService",
    "AdmissionSettings",
    "AdmissionStore",
    "AdmissionTransaction",
    "CallbackResult",
    "DispatchRequest",
    "Lease",
    "Readiness",
    "ReadinessHolder",
    "ReservationRecord",
    "RuntimeDelivery",
    "Scoped",
    "Worker",
    "wire",
]
