"""BC06 principal use cases shared by the REST and MCP transports (#47).

Every operation resolves the caller's organization and product membership before
any mission, request, replay or view lookup. Reads need membership and, for a
product-restricted reader, a grant for the product (ADR 0028); changes need the
owner role, which also stands in for BC18 approval authority. Worker and
runtime operations (claims, heartbeats, callbacks, plan submission, start and
evaluation) are not principal commands and are not offered here.

Reconciliation never takes a caller's assertion of presence, absence or fencing.
It runs recovery rounds for the mission's uncertain assignments through
``RecoveryService``, which asks the configured target outside any database lock
and settles from that evidence. Without a configured target it fails closed.

A policy can be paused (suspended) without touching its missions. Cancelling a
mission is a separate, mission-scoped command.
"""

from collections.abc import Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from typing import Protocol
from uuid import UUID

from passish_api.application.admission import (
    AccountKey,
    AdmissionPreview,
    AdmissionRecord,
    AdmissionService,
    Readiness,
    ReservationRecord,
    Worker,
)
from passish_api.application.admission_contract import AdmissionResult, decode_terms
from passish_api.application.mission import (
    MissionService,
    MissionTransaction,
    PrincipalRequest,
    RequestKey,
    StoredRequest,
    invalid,
)
from passish_api.application.mission_contract import (
    ContractViolation,
    Json,
    MissionEventRecord,
    MissionResult,
    encode_time,
    fingerprint,
)
from passish_api.application.recovery import RecoveryReport, RecoveryService
from passish_api.application.registration_contract import ContractError
from passish_api.application.registry import Principal
from passish_api.domain.admission import Policy, PolicyStatus
from passish_api.domain.assignment import Assignment, AssignmentStatus
from passish_api.domain.mission import (
    MAX_TEXT,
    Command,
    Mission,
    MissionRef,
    MissionRejected,
    MissionScope,
    MissionState,
    ReasonCode,
    RejectionCode,
)
from passish_api.domain.registry import ErrorCode
from passish_api.domain.resources import BudgetAccount, BudgetLevel

RECONCILE = Command.RECONCILE.value
PAGE_LIMIT = 100
RACES = frozenset({ErrorCode.NOT_FOUND, ErrorCode.STALE_REVISION})


class PrincipalCommand(StrEnum):
    """Mission commands a principal may issue; all others belong to workers or runtimes."""

    PAUSE = Command.PAUSE.value
    RESUME = Command.RESUME.value
    CANCEL = Command.CANCEL.value
    APPROVE = Command.APPROVE.value
    DENY = Command.DENY.value


class Unavailable(StrEnum):
    """Why a requested capability is honestly unavailable rather than empty."""

    RECOVERY_TARGET_UNCONFIGURED = "recovery_target_unconfigured"
    WORKER_LIVENESS_UNTRACKED = "worker_liveness_untracked"
    ORGANIZATION_BUDGET_RESTRICTED = "organization_budget_restricted"


@dataclass(frozen=True)
class RoundView:
    """One recorded recovery round: what the target said, the proof and the decision."""

    round_id: str
    assignment_id: str
    generation: int
    operation_key: str
    reconciler: str
    started_at: datetime
    finished_at: datetime | None
    result: str | None
    fenced_through: int | None
    proof: str | None
    decision: str | None
    detail: str | None


@dataclass(frozen=True)
class ActivityEntry:
    """Append-only admission, dispatch and recovery log entry of one mission."""

    position: int
    event_type: str
    detail: Json
    recorded_at: datetime


@dataclass(frozen=True)
class QueueItem:
    assignment: Assignment
    mission_state: MissionState


@dataclass(frozen=True)
class Page[T]:
    items: list[T]
    next_cursor: str | None


@dataclass(frozen=True)
class MissionView:
    """Everything a scoped reader may see about one mission, for inspection and the UI."""

    mission: Mission
    admission: AdmissionRecord | None
    assignments: list[Assignment]
    holds: list[ReservationRecord]
    budget: BudgetAccount | None
    rounds: list[RoundView]


@dataclass(frozen=True)
class ProductStatus:
    """Budget, worker and environment state; liveness is reported as unavailable."""

    accounts: dict[BudgetLevel, BudgetAccount | None]
    workers: list[Worker]
    environments: list[Readiness]
    unavailable: tuple[Unavailable, ...]


class MissionViewTransaction(MissionTransaction, Protocol):
    """Read-only query port for scoped mission projections. Callers authorize first."""

    def admission(self, ref: MissionRef) -> AdmissionRecord | None: ...
    def mission_assignments(self, ref: MissionRef) -> list[Assignment]: ...
    def accounts(
        self, organization_id: str, keys: Sequence[AccountKey], lock: bool
    ) -> dict[AccountKey, BudgetAccount]: ...
    def policy(self, scope: MissionScope, policy_id: str) -> Policy | None: ...
    def workers(self, organization_id: str) -> list[Worker]: ...
    def missions(
        self,
        scope: MissionScope,
        states: frozenset[MissionState],
        after: tuple[datetime, str] | None,
        limit: int,
    ) -> list[Mission]:
        """Missions in creation order, optionally filtered by state."""
        ...

    def open_assignments(
        self, scope: MissionScope, after: tuple[datetime, str] | None, limit: int
    ) -> list[QueueItem]:
        """Eligible, claimed and uncertain work of the product in enqueue order."""
        ...

    def mission_reservations(self, ref: MissionRef) -> list[ReservationRecord]:
        """Active holds of the mission, work and cleanup."""
        ...

    def recovery_rounds(self, ref: MissionRef) -> list[RoundView]: ...
    def activity(self, ref: MissionRef, after: int, limit: int) -> list[ActivityEntry]: ...
    def policies(self, scope: MissionScope) -> list[Policy]: ...
    def readiness_all(self, scope: MissionScope) -> list[Readiness]: ...


class MissionViewStore(Protocol):
    def transaction(
        self, read_only: bool = False
    ) -> AbstractContextManager[MissionViewTransaction]: ...


def _limit(value: int) -> int:
    if type(value) is not int or not 1 <= value <= PAGE_LIMIT:
        raise MissionRejected(RejectionCode.INVALID_INPUT, f"limit must be 1-{PAGE_LIMIT}")
    return value


def _cursor(value: str | None) -> tuple[datetime, str] | None:
    """Cursors are ``<RFC 3339 time>|<id>``; anything else is invalid input."""

    if value is None:
        return None
    try:
        at, identity = value.split("|")
        parsed = datetime.fromisoformat(at)
        if parsed.tzinfo is None:
            raise ValueError
        return parsed, str(UUID(identity))
    except ValueError:
        raise invalid(ContractViolation("/cursor", "invalid_format")) from None


def _next(items: Sequence[object], limit: int, last: tuple[datetime, str] | None) -> str | None:
    if len(items) < limit or last is None:
        return None
    return f"{encode_time(last[0])}|{last[1]}"


class MissionApi:
    """Scoped principal use cases over admission, mission, recovery and view ports."""

    def __init__(
        self,
        admission: AdmissionService,
        views: MissionViewStore,
        recovery: RecoveryService | None = None,
    ) -> None:
        self.admission = admission
        self.missions: MissionService = admission.missions
        self.views = views
        self.recovery = recovery

    # -- authority ---------------------------------------------------------------------

    @staticmethod
    def _scope(
        tx: MissionTransaction,
        principal: Principal,
        organization_id: UUID,
        product_id: UUID,
        write: bool = False,
    ) -> MissionScope:
        return MissionService.authorize(tx, principal, organization_id, product_id, write)

    # -- admission ---------------------------------------------------------------------

    def preview(
        self,
        principal: Principal,
        organization_id: UUID,
        product_id: UUID,
        request_key: str,
        arguments: Json,
    ) -> AdmissionPreview:
        """Dry run in a read-only transaction: no mission, hold, dispatch or target contact."""

        return self.admission.preview(
            principal, organization_id, product_id, request_key, arguments
        )

    def create(
        self,
        principal: Principal,
        organization_id: UUID,
        product_id: UUID,
        request_key: str,
        arguments: Json,
    ) -> AdmissionResult:
        return self.admission.admit(principal, organization_id, product_id, request_key, arguments)

    # -- principal mission commands ----------------------------------------------------

    def command(
        self,
        principal: Principal,
        organization_id: UUID,
        product_id: UUID,
        mission_id: UUID,
        request_key: str,
        command: PrincipalCommand,
        expected_revision: int,
        arguments: Json,
    ) -> MissionResult:
        """Pause, resume, cancel, approve or deny with replay by request key.

        Cancel and deny reasons are recorded as operator requests and approval
        denials; a caller cannot claim a system reason such as policy revocation.
        """

        try:
            command = PrincipalCommand(command)
        except ValueError:
            raise invalid(ContractViolation("/command", "unknown value")) from None
        if command is PrincipalCommand.CANCEL:
            arguments = _operator_reason(arguments)
        return self.missions.command(
            principal,
            organization_id,
            product_id,
            mission_id,
            request_key,
            Command(command.value),
            expected_revision,
            arguments,
        )

    def reconcile(
        self,
        principal: Principal,
        organization_id: UUID,
        product_id: UUID,
        mission_id: UUID,
        request_key: str,
        expected_revision: int,
    ) -> MissionResult:
        """Run recovery rounds for the mission's uncertain work from target evidence.

        The first transaction authorizes, replays a recorded outcome and otherwise
        reserves the request key with its input fingerprint, durably and before any
        round: a different input under the same key conflicts from then on, before it
        can touch any mission. Only an unreserved request checks the mission revision
        and needs uncertain work; a same-key duplicate or a retry after an interruption
        finds the reservation and continues instead. Target lookups run with no open
        transaction or lock, one round per assignment that is uncertain at the time of
        the call. A last transaction rechecks authority and records the mission as it
        then stands; whichever duplicate records first defines the outcome the others
        replay. Rounds themselves are attributed to the reconciler.
        """

        if not isinstance(request_key, str) or not request_key.strip():
            raise invalid(ContractViolation("/request_key", "required"))
        if len(request_key) > MAX_TEXT:
            raise invalid(ContractViolation("/request_key", "out_of_range"))
        if type(expected_revision) is not int or expected_revision < 1:
            raise invalid(ContractViolation("/expected_revision", "out_of_range"))
        digest = fingerprint(
            {
                "command": RECONCILE,
                "mission_id": str(mission_id),
                "expected_revision": expected_revision,
                "arguments": {},
            }
        )
        key = RequestKey(
            organization_id, product_id, principal.principal_id, RECONCILE, request_key
        )
        with self.views.transaction() as tx:
            scope = self._scope(tx, principal, organization_id, product_id, write=True)
            replayed = MissionService.replay(tx, key, digest)  # Holds the key's lock.
            if replayed is not None:
                return replayed
            reserved = tx.principal_request(key)
            if reserved is not None and reserved.fingerprint != digest:
                raise MissionRejected(
                    RejectionCode.REQUEST_CONFLICT, "request key reused for new input"
                )
            ref = MissionRef(scope, str(mission_id))
            mission = tx.load(ref)
            if mission is None:
                raise ContractError(ErrorCode.NOT_FOUND)
            uncertain = [
                a.assignment_id
                for a in tx.mission_assignments(ref)
                if a.status is AssignmentStatus.UNCERTAIN
            ]
            if reserved is None:
                self._reconcilable(mission, expected_revision, bool(uncertain))
                tx.reserve_principal_request(key, PrincipalRequest(digest, None))
            elif uncertain and self.recovery is None:
                raise _recovery_unconfigured()
        for assignment_id in uncertain:
            assert self.recovery is not None
            try:
                self.recovery.reconcile(organization_id, product_id, assignment_id)
            except ContractError as error:
                if error.code not in RACES:
                    raise  # Unavailable storage must not be recorded as an outcome.
                continue  # Another round settled it first; its record is kept.
        with self.views.transaction() as tx:
            self._scope(tx, principal, organization_id, product_id, write=True)
            replayed = MissionService.replay(tx, key, digest)
            if replayed is not None:
                return replayed  # A duplicate recorded first: converge on its outcome.
            current = tx.load(ref)
            assert current is not None
            result = MissionResult(current, None)
            tx.record_request(key, StoredRequest(digest, result))
            return result

    def _reconcilable(self, mission: Mission, expected_revision: int, uncertain: bool) -> None:
        """Preconditions of a new reconcile request; a rejection reserves nothing."""

        if mission.revision != expected_revision:
            raise MissionRejected(RejectionCode.STALE_REVISION, "mission changed")
        if not uncertain:
            if mission.unknown_effect:
                raise MissionRejected(
                    RejectionCode.UNRESOLVED_EFFECT,
                    "no uncertain assignment can be reconciled yet; "
                    "in-flight or untracked effects settle through their source",
                )
            raise MissionRejected(RejectionCode.ILLEGAL_TRANSITION, "nothing to reconcile")
        if self.recovery is None:
            raise _recovery_unconfigured()

    # -- policies ----------------------------------------------------------------------

    def put_policy(
        self,
        principal: Principal,
        organization_id: UUID,
        product_id: UUID,
        policy_id: str,
        terms: Json,
        expected_version: int | None,
        request_key: str,
    ) -> Policy:
        """Create a disabled policy, or revise it; expanding a grant suspends it."""

        try:
            decoded = decode_terms(terms, "/terms")
        except ContractViolation as error:
            raise invalid(error) from None
        return self.admission.put_policy(
            principal,
            organization_id,
            product_id,
            policy_id,
            decoded,
            expected_version,
            request_key,
        )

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
        """Enable, pause (suspend) or revoke. Pausing never changes existing missions."""

        return self.admission.set_policy_status(
            principal, organization_id, product_id, policy_id, status, expected_version, request_key
        )

    def list_policies(
        self, principal: Principal, organization_id: UUID, product_id: UUID
    ) -> list[Policy]:
        with self.views.transaction(read_only=True) as tx:
            scope = self._scope(tx, principal, organization_id, product_id)
            return tx.policies(scope)

    def get_policy(
        self, principal: Principal, organization_id: UUID, product_id: UUID, policy_id: str
    ) -> Policy:
        with self.views.transaction(read_only=True) as tx:
            scope = self._scope(tx, principal, organization_id, product_id)
            policy = tx.policy(scope, policy_id)
        if policy is None:
            raise ContractError(ErrorCode.NOT_FOUND)
        return policy

    # -- reads -------------------------------------------------------------------------

    def get(
        self, principal: Principal, organization_id: UUID, product_id: UUID, mission_id: UUID
    ) -> MissionView:
        with self.views.transaction(read_only=True) as tx:
            scope = self._scope(tx, principal, organization_id, product_id)
            ref = MissionRef(scope, str(mission_id))
            mission = tx.load(ref)
            if mission is None:
                raise ContractError(ErrorCode.NOT_FOUND)
            key = AccountKey(BudgetLevel.MISSION, ref.mission_id)
            return MissionView(
                mission,
                tx.admission(ref),
                tx.mission_assignments(ref),
                tx.mission_reservations(ref),
                tx.accounts(scope.organization_id, [key], lock=False).get(key),
                tx.recovery_rounds(ref),
            )

    def list_missions(
        self,
        principal: Principal,
        organization_id: UUID,
        product_id: UUID,
        states: Sequence[MissionState],
        limit: int,
        cursor: str | None,
    ) -> Page[Mission]:
        limit, after = _limit(limit), _cursor(cursor)
        try:
            wanted = frozenset(MissionState(state) for state in states)
        except ValueError:
            raise invalid(ContractViolation("/state", "unknown value")) from None
        with self.views.transaction(read_only=True) as tx:
            scope = self._scope(tx, principal, organization_id, product_id)
            items = tx.missions(scope, wanted, after, limit)
        last = (items[-1].created_at, items[-1].ref.mission_id) if items else None
        return Page(items, _next(items, limit, last))

    def queue(
        self,
        principal: Principal,
        organization_id: UUID,
        product_id: UUID,
        limit: int,
        cursor: str | None,
    ) -> Page[QueueItem]:
        limit, after = _limit(limit), _cursor(cursor)
        with self.views.transaction(read_only=True) as tx:
            scope = self._scope(tx, principal, organization_id, product_id)
            items = tx.open_assignments(scope, after, limit)
        last = (
            (items[-1].assignment.enqueued_at, items[-1].assignment.assignment_id)
            if items
            else None
        )
        return Page(items, _next(items, limit, last))

    def history(
        self,
        principal: Principal,
        organization_id: UUID,
        product_id: UUID,
        mission_id: UUID,
        after_revision: int,
        limit: int,
    ) -> list[MissionEventRecord]:
        return self.missions.history(
            principal, organization_id, product_id, mission_id, after_revision, _limit(limit)
        )

    def activity(
        self,
        principal: Principal,
        organization_id: UUID,
        product_id: UUID,
        mission_id: UUID,
        after: int,
        limit: int,
    ) -> list[ActivityEntry]:
        if type(after) is not int or after < 0:
            raise invalid(ContractViolation("/after", "out_of_range"))
        limit = _limit(limit)
        with self.views.transaction(read_only=True) as tx:
            scope = self._scope(tx, principal, organization_id, product_id)
            ref = MissionRef(scope, str(mission_id))
            if tx.load(ref) is None:
                raise ContractError(ErrorCode.NOT_FOUND)
            return tx.activity(ref, after, limit)

    def status(
        self, principal: Principal, organization_id: UUID, product_id: UUID
    ) -> ProductStatus:
        with self.views.transaction(read_only=True) as tx:
            scope, access = MissionService.authorize_access(
                tx, principal, organization_id, product_id, False
            )
            keys = {
                BudgetLevel.ORGANIZATION: AccountKey(
                    BudgetLevel.ORGANIZATION, scope.organization_id
                ),
                BudgetLevel.PRODUCT: AccountKey(BudgetLevel.PRODUCT, scope.product_id),
            }
            accounts = tx.accounts(scope.organization_id, list(keys.values()), lock=False)
            workers = [
                w for w in tx.workers(scope.organization_id) if scope.product_id in w.products
            ]
            unavailable = (Unavailable.WORKER_LIVENESS_UNTRACKED,)
            if access.restricted:
                # The organization account aggregates sibling products' holds and usage,
                # and a worker's product list names siblings: withhold both (ADR 0028).
                del keys[BudgetLevel.ORGANIZATION]
                granted = frozenset(str(p) for p in access.products)
                workers = [replace(w, products=w.products & granted) for w in workers]
                unavailable = (*unavailable, Unavailable.ORGANIZATION_BUDGET_RESTRICTED)
            return ProductStatus(
                {
                    level: accounts.get(keys[level]) if level in keys else None
                    for level in (BudgetLevel.ORGANIZATION, BudgetLevel.PRODUCT)
                },
                sorted(workers, key=lambda w: w.worker_id),
                tx.readiness_all(scope),
                unavailable,
            )


def _operator_reason(arguments: Json) -> Json:
    """``{"detail": text}`` becomes an operator-request reason."""

    if not isinstance(arguments, dict):
        raise invalid(ContractViolation("/arguments", "must be an object"))
    for name in arguments:
        if name != "detail":
            raise invalid(ContractViolation(f"/arguments/{name}", "unknown field"))
    detail = arguments.get("detail")
    if not isinstance(detail, str) or len(detail) > MAX_TEXT:
        raise invalid(ContractViolation("/arguments/detail", f"must be a string of 0-{MAX_TEXT}"))
    return {"reason": {"code": ReasonCode.OPERATOR_REQUEST.value, "detail": detail}}


def _recovery_unconfigured() -> ContractError:
    return ContractError(
        ErrorCode.UNAVAILABLE,
        {"reason": Unavailable.RECOVERY_TARGET_UNCONFIGURED.value, "retryable": False},
    )


__all__ = [
    "ActivityEntry",
    "MissionApi",
    "MissionView",
    "MissionViewStore",
    "MissionViewTransaction",
    "Page",
    "PrincipalCommand",
    "ProductStatus",
    "QueueItem",
    "RecoveryReport",
    "RoundView",
    "Unavailable",
]
