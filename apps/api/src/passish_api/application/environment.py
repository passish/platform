"""BC11 environment management: leases, readiness, reset and cleanup accounting (#49).

``EnvironmentService`` replaces the #44 readiness stand-in. It acquires a scoped,
expiring lease for one holder, funds its cleanup from the protected cleanup reserve
before anything is provisioned, provisions through a ``Provisioner`` port and records
readiness for admission only after an observed probe. Admission's dispatch recheck
therefore fails closed on a missing, unready, expired or changed environment, without
contacting the target itself.

Release, expiry, a failed probe, a failed reset and cancellation all end in the same
cleanup: readiness is withdrawn first, the provisioner destroys what it created, and
then a separate ``Inventory`` port lists what still carries the lease's identity. Only
an empty inventory confirms release and returns the cleanup hold. Anything left is an
orphan with an owner, the remaining resource references and a retry deadline, and the
sweep retries it. No transaction stays open across a provisioner or inventory call.

Provisioning and reset are recorded on the lease as a writer, with a deadline, before
the provisioner is called. A release or expiry that overtakes a writer cannot confirm
cleanup or return the hold: the lease stays an orphan naming the writer until the
writer returns definitely, which makes cleanup run again, or until a ``WriterFence``
gives positive evidence that the target rejects the writer, after which a fresh
inventory decides. A deadline only schedules that check; it never proves a write
stopped. Without a fence, a lost or ambiguous writer stays an actionable orphan.

These are system use cases: like the stand-in they take no principal. Authenticating
the provisioning source and an owner-facing transport remain open.
"""

from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Protocol
from uuid import UUID, uuid4

from passish_api.application.admission import Readiness, Scoped
from passish_api.application.mission import utc_now
from passish_api.application.mission_contract import (
    ContractViolation,
    Json,
    _enum,
    _int,
    _object,
    _optional,
    _str,
    _time,
    encode_time,
)
from passish_api.application.registration_contract import ContractError
from passish_api.domain.environment import (
    NEEDS_CLEANUP,
    EnvironmentLease,
    EnvironmentRejected,
    EnvironmentRejection,
    Fingerprint,
    FingerprintField,
    LeaseState,
    Orphan,
    ReleaseCause,
    WriteOperation,
    Writer,
)
from passish_api.domain.mission import MissionScope
from passish_api.domain.registry import ErrorCode
from passish_api.domain.resources import Resources

SCHEMA_VERSION = 1
UNKNOWN = "unknown"


# -- ports --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ResourceIdentity:
    """What every provisioned resource carries, so an inventory can find it independently."""

    scope: MissionScope
    environment_id: str
    lease_id: str
    generation: int


@dataclass(frozen=True)
class Probe:
    """An observed application condition; a running container alone is not readiness."""

    ready: bool
    fingerprint: Mapping[str, str | None]
    reason: str | None = None


class ProvisioningFailed(Exception):
    """A definite failure: nothing this call started can still commit.

    Resources it created may exist and are cleaned up. Any other exception, a timeout
    included, is ambiguous: the write may still commit, so the writer stays unresolved.
    """


@dataclass(frozen=True)
class WriteTicket:
    """Identifies one write to the target, so a fence can reject exactly that writer."""

    writer_id: str
    deadline: datetime


class Provisioner(Protocol):
    """Writes take a ticket whose deadline the adapter should respect.

    The service never treats the deadline as proof that a write stopped; it is when
    cleanup next checks for a fence. Raise ``ProvisioningFailed`` only for definite
    failures.
    """

    def provision(self, identity: ResourceIdentity, ticket: WriteTicket) -> None:
        """Create or attach the environment. Repeating it for one identity is safe."""
        ...

    def probe(self, identity: ResourceIdentity) -> Probe: ...
    def reset(self, identity: ResourceIdentity, ticket: WriteTicket) -> None:
        """Restore the seeded starting state; raise ``ProvisioningFailed`` on failure."""
        ...

    def destroy(self, identity: ResourceIdentity) -> None:
        """Remove what this identity owns; success is confirmed only by the inventory."""
        ...


class WriterFence(Protocol):
    def fence(self, identity: ResourceIdentity, writer_id: str) -> bool:
        """True only with positive evidence that the target now rejects every write of
        ``writer_id`` for ``identity``, for example a revoked credential or a fencing
        token the target checks. False or an error means unknown, never fenced."""
        ...


class Inventory(Protocol):
    def owned(self, identity: ResourceIdentity) -> frozenset[str]:
        """References of resources still carrying ``identity``, observed independently."""
        ...


class AdmissionGate(Protocol):
    """The #44 admission use cases this context calls; ``AdmissionService`` satisfies it."""

    def record_readiness(
        self, organization_id: UUID, product_id: UUID, readiness: Readiness
    ) -> None: ...
    def reserve_cleanup(
        self,
        organization_id: UUID,
        product_id: UUID,
        mission_id: UUID,
        amount: Resources,
        until: datetime,
    ) -> str: ...
    def release(self, organization_id: UUID, product_id: UUID, reservation_id: str) -> None: ...


class EnvironmentTransaction(Protocol):
    def environment_exists(self, scope: MissionScope, environment_id: str) -> bool: ...
    def current_lease(
        self, scope: MissionScope, environment_id: str, lock: bool
    ) -> EnvironmentLease | None:
        """The environment's latest generation, if any."""
        ...

    def lease(self, scope: MissionScope, lease_id: str, lock: bool) -> EnvironmentLease | None: ...
    def mission_leases(
        self, scope: MissionScope, environment_id: str, mission_id: str
    ) -> list[EnvironmentLease]:
        """Retained leases a mission held on one environment, newest generation first."""
        ...

    def put_lease(
        self, scope: MissionScope, lease: EnvironmentLease, previous: EnvironmentLease | None
    ) -> bool:
        """Insert, or compare-and-swap on ``previous``; False when another writer won."""
        ...

    def due(self, now: datetime, limit: int) -> list[Scoped[EnvironmentLease]]:
        """System sweep across organizations: expired live leases and due cleanups."""
        ...

    def orphans(self, scope: MissionScope) -> list[EnvironmentLease]: ...
    def log(
        self, scope: MissionScope, lease: EnvironmentLease, event_type: str, detail: Json
    ) -> None: ...


class EnvironmentStore(Protocol):
    def transaction(self) -> AbstractContextManager[EnvironmentTransaction]: ...


# -- v1 lease documents -----------------------------------------------------------------------

LEASE_FIELDS = (
    "schema_version",
    "lease_id",
    "environment_id",
    "mission_id",
    "operation_key",
    "holder",
    "generation",
    "state",
    "acquired_at",
    "expires_at",
    "cleanup_reservation_id",
    "fingerprint",
    "ready_at",
    "cause",
    "diagnostics",
    "orphan",
    "released_at",
    "writer",
)


def _opt_time(value: datetime | None) -> str | None:
    return None if value is None else encode_time(value)


def encode_lease(lease: EnvironmentLease) -> dict[str, Json]:
    orphan: Json = None
    if lease.orphan is not None:
        orphan = {
            "remaining": sorted(lease.orphan.remaining),
            "owner": lease.orphan.owner,
            "retry_at": encode_time(lease.orphan.retry_at),
            "attempts": lease.orphan.attempts,
        }
    fingerprint: Json = None
    if lease.fingerprint is not None:
        fingerprint = dict(lease.fingerprint.as_dict())
    return {
        "schema_version": SCHEMA_VERSION,
        "lease_id": lease.lease_id,
        "environment_id": lease.environment_id,
        "mission_id": lease.mission_id,
        "operation_key": lease.operation_key,
        "holder": lease.holder,
        "generation": lease.generation,
        "state": lease.state.value,
        "acquired_at": encode_time(lease.acquired_at),
        "expires_at": encode_time(lease.expires_at),
        "cleanup_reservation_id": lease.cleanup_reservation_id,
        "fingerprint": fingerprint,
        "ready_at": _opt_time(lease.ready_at),
        "cause": None if lease.cause is None else lease.cause.value,
        "diagnostics": lease.diagnostics,
        "orphan": orphan,
        "released_at": _opt_time(lease.released_at),
        "writer": None
        if lease.writer is None
        else {
            "writer_id": lease.writer.writer_id,
            "operation": lease.writer.operation.value,
            "deadline": encode_time(lease.writer.deadline),
            "recheck_at": encode_time(lease.writer.recheck_at),
            "fenced_at": _opt_time(lease.writer.fenced_at),
            "outcome": lease.writer.outcome,
        },
    }


def _fingerprint(value: Json, path: str) -> Fingerprint:
    data = _object(value, path, [field.value for field in FingerprintField])
    try:
        return Fingerprint.of(
            {key: _optional(item, _str, f"{path}/{key}") for key, item in data.items()}
        )
    except EnvironmentRejected as error:
        raise ContractViolation(path, error.detail) from None


def _orphan(value: Json, path: str) -> Orphan:
    data = _object(value, path, ["remaining", "owner", "retry_at", "attempts"])
    remaining = data["remaining"]
    if not isinstance(remaining, list):
        raise ContractViolation(f"{path}/remaining", "must be a list")
    return Orphan(
        frozenset(_str(item, f"{path}/remaining") for item in remaining),
        _str(data["owner"], f"{path}/owner"),
        _time(data["retry_at"], f"{path}/retry_at"),
        _int(data["attempts"], f"{path}/attempts", 1),
    )


def _writer(value: Json, path: str) -> Writer:
    data = _object(
        value, path, ["writer_id", "operation", "deadline", "recheck_at", "fenced_at", "outcome"]
    )
    return Writer(
        _str(data["writer_id"], f"{path}/writer_id"),
        _enum(WriteOperation, data["operation"], f"{path}/operation"),
        _time(data["deadline"], f"{path}/deadline"),
        _time(data["recheck_at"], f"{path}/recheck_at"),
        _optional(data["fenced_at"], _time, f"{path}/fenced_at"),
        _optional(data["outcome"], _str, f"{path}/outcome"),
    )


def decode_lease(value: Json) -> EnvironmentLease:
    data = _object(value, "", LEASE_FIELDS)
    if data["schema_version"] != SCHEMA_VERSION:
        raise ContractViolation("/schema_version", "unsupported")
    try:
        return EnvironmentLease(
            _str(data["lease_id"], "/lease_id"),
            _str(data["environment_id"], "/environment_id"),
            _str(data["mission_id"], "/mission_id"),
            _str(data["operation_key"], "/operation_key"),
            _str(data["holder"], "/holder"),
            _int(data["generation"], "/generation", 1),
            _enum(LeaseState, data["state"], "/state"),
            _time(data["acquired_at"], "/acquired_at"),
            _time(data["expires_at"], "/expires_at"),
            _optional(data["cleanup_reservation_id"], _str, "/cleanup_reservation_id"),
            _optional(data["fingerprint"], _fingerprint, "/fingerprint"),
            _optional(data["ready_at"], _time, "/ready_at"),
            _optional(data["cause"], lambda v, p: _enum(ReleaseCause, v, p), "/cause"),
            _optional(data["diagnostics"], _str, "/diagnostics"),
            _optional(data["orphan"], _orphan, "/orphan"),
            _optional(data["released_at"], _time, "/released_at"),
            _optional(data["writer"], _writer, "/writer"),
        )
    except EnvironmentRejected as error:
        raise ContractViolation("", error.detail) from None


# -- service ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class EnvironmentSettings:
    """Placeholders for tests and development, not measured values."""

    readiness_timeout: timedelta = timedelta(minutes=5)
    # A lease, including renewals, never outlives acquisition plus ``max_lease``; its
    # cleanup hold covers that plus ``cleanup_window`` and must fit the admission
    # ``cleanup_hold_max``.
    max_lease: timedelta = timedelta(minutes=15)
    cleanup_window: timedelta = timedelta(minutes=10)
    orphan_retry: timedelta = timedelta(minutes=5)
    orphan_owner: str = "environment-operations"
    sweep_limit: int = 50
    # A provisioning or reset write is asked to end by the earlier of this and the
    # lease expiry. Cleanup looks for fence evidence from ``writer_recheck`` after that.
    writer_timeout: timedelta = timedelta(minutes=5)
    writer_recheck: timedelta = timedelta(seconds=30)


@dataclass(frozen=True)
class OrphanReport:
    """Actionable: what remains, who owns it, why, and when cleanup is retried."""

    environment_id: str
    lease_id: str
    mission_id: str
    generation: int
    cause: ReleaseCause | None
    remaining: tuple[str, ...]
    owner: str
    retry_at: datetime
    attempts: int
    diagnostics: str | None


class EnvironmentBusy(Exception):
    """Another live or uncleaned lease holds the environment."""


def _contract(error: EnvironmentRejected) -> ContractError:
    if error.code is EnvironmentRejection.INVALID_INPUT:
        return ContractError(ErrorCode.INVALID_INPUT)
    if error.code is EnvironmentRejection.NOT_HOLDER:
        return ContractError(ErrorCode.FORBIDDEN)
    return ContractError(ErrorCode.STALE_REVISION)


class EnvironmentService:
    def __init__(
        self,
        store: EnvironmentStore,
        provisioner: Provisioner,
        inventory: Inventory,
        admission: AdmissionGate,
        settings: EnvironmentSettings = EnvironmentSettings(),
        clock: Callable[[], datetime] = utc_now,
        new_id: Callable[[], UUID] = uuid4,
        fence: WriterFence | None = None,
    ) -> None:
        self.store = store
        self.provisioner = provisioner
        self.inventory = inventory
        self.admission = admission
        self.settings = settings
        self.clock = clock
        self.new_id = new_id
        self.fence = fence

    @staticmethod
    def identity(scope: MissionScope, lease: EnvironmentLease) -> ResourceIdentity:
        return ResourceIdentity(scope, lease.environment_id, lease.lease_id, lease.generation)

    # -- acquisition -------------------------------------------------------------------------

    def acquire(
        self,
        organization_id: UUID,
        product_id: UUID,
        mission_id: UUID,
        environment_id: UUID,
        operation_key: str,
        holder: str,
        ttl: timedelta,
        cleanup_estimate: Resources,
    ) -> EnvironmentLease:
        """Lease the environment for one holder, funding cleanup first.

        Repeating the same operation key and holder returns the existing lease. Any
        other live lease, or one whose cleanup is unconfirmed, makes the environment
        busy. The cleanup hold is reserved before the lease exists; if the lease then
        loses a race, the hold is released, and if the process stops in between, the
        hold lapses at ``cleanup_hold_max``.
        """

        scope = MissionScope(str(organization_id), str(product_id))
        now = self.clock()
        if ttl > self.settings.max_lease:
            raise ContractError(ErrorCode.INVALID_INPUT)
        with self.store.transaction() as tx:
            if not tx.environment_exists(scope, str(environment_id)):
                raise ContractError(ErrorCode.NOT_FOUND)
            current = tx.current_lease(scope, str(environment_id), lock=False)
            if current is not None:
                replay = self._replay(current, operation_key, holder, now)
                if replay is not None:
                    return replay
        hold = self.admission.reserve_cleanup(
            organization_id,
            product_id,
            mission_id,
            cleanup_estimate,
            now + self.settings.max_lease + self.settings.cleanup_window,
        )
        try:
            with self.store.transaction() as tx:
                current = tx.current_lease(scope, str(environment_id), lock=True)
                if current is not None:
                    replay = self._replay(current, operation_key, holder, now)
                    if replay is not None:
                        raise _Replayed(replay)
                try:
                    lease = EnvironmentLease.acquire(
                        str(self.new_id()),
                        str(environment_id),
                        str(mission_id),
                        operation_key,
                        holder,
                        0 if current is None else current.generation,
                        now,
                        ttl,
                        hold,
                    )
                except EnvironmentRejected as error:
                    raise _contract(error) from None
                if not tx.put_lease(scope, lease, None):
                    raise EnvironmentBusy("another acquisition won")
                tx.log(scope, lease, "environment.acquired", {"ttl_s": int(ttl.total_seconds())})
        except _Replayed as replayed:
            self.admission.release(organization_id, product_id, hold)
            return replayed.lease
        except BaseException:
            self.admission.release(organization_id, product_id, hold)
            raise
        # Fail closed until a probe is observed: a previous generation may have been ready.
        self._withdraw(scope, lease)
        return lease

    def _replay(
        self, current: EnvironmentLease, operation_key: str, holder: str, now: datetime
    ) -> EnvironmentLease | None:
        if current.state is LeaseState.RELEASED:
            return None
        if (
            current.operation_key == operation_key
            and current.holder == holder
            and current.live(now)
        ):
            return current
        if current.live(now) or current.state in NEEDS_CLEANUP:
            raise EnvironmentBusy(current.state.value)
        # A live state past its expiry: the sweep has not fenced it yet.
        raise EnvironmentBusy("expired lease awaiting cleanup")

    # -- readiness ---------------------------------------------------------------------------

    def provision(self, organization_id: UUID, product_id: UUID, lease_id: str) -> EnvironmentLease:
        """Provision (idempotently) and probe once; a timed-out probe triggers cleanup."""

        scope = MissionScope(str(organization_id), str(product_id))
        lease = self._load(scope, lease_id)
        if lease.state is not LeaseState.PROVISIONING or not lease.live(self.clock()):
            return lease
        if lease.writer is not None:
            return lease  # Another write is unresolved; it settles the lease.
        writer = self._writer(lease, WriteOperation.PROVISION)
        with self.store.transaction() as tx:
            current = tx.lease(scope, lease_id, lock=True)
            if current is None:
                raise ContractError(ErrorCode.NOT_FOUND)
            try:
                started = current.begin_write(self.clock(), writer)
            except EnvironmentRejected:
                return current
            tx.put_lease(scope, started, current)
            tx.log(scope, started, "environment.write_started", {"operation": "provision"})
        ticket = WriteTicket(writer.writer_id, writer.deadline)
        try:
            self.provisioner.provision(self.identity(scope, started), ticket)
        except ProvisioningFailed as error:
            failure = _describe(error)
        except Exception as error:  # noqa: BLE001 - ambiguous: the write may still commit.
            return self._unresolved(
                scope, started, writer, ReleaseCause.PROVISIONING_FAILED, _describe(error)
            )
        else:
            failure = None
        return self._settle(scope, started, writer, ReleaseCause.PROVISIONING_FAILED, failure)

    def _writer(self, lease: EnvironmentLease, operation: WriteOperation) -> Writer:
        deadline = min(self.clock() + self.settings.writer_timeout, lease.expires_at)
        return Writer(
            str(self.new_id()), operation, deadline, deadline + self.settings.writer_recheck
        )

    def _unresolved(
        self,
        scope: MissionScope,
        lease: EnvironmentLease,
        writer: Writer,
        cause: ReleaseCause,
        detail: str,
    ) -> EnvironmentLease:
        """An ambiguous error: keep the writer recorded, end the lease and clean up."""

        with self.store.transaction() as tx:
            current = tx.lease(scope, lease.lease_id, lock=True)
            if current is None:
                raise ContractError(ErrorCode.NOT_FOUND)
            marked = current.write_unresolved(writer.writer_id, detail)
            releasing = marked.release(
                marked.generation, marked.holder, cause, f"write outcome unknown: {detail}"
            )
            if releasing is not current:
                tx.put_lease(scope, releasing, current)
                tx.log(
                    scope,
                    releasing,
                    "environment.write_unresolved",
                    {"operation": writer.operation.value, "cause": cause.value},
                )
        return self.cleanup(scope, releasing)

    def _settle(
        self,
        scope: MissionScope,
        lease: EnvironmentLease,
        writer: Writer,
        cause: ReleaseCause,
        failure: str | None,
    ) -> EnvironmentLease:
        """Clear this writer; if cleanup overtook it, clean again now that it stopped."""

        with self.store.transaction() as tx:
            current = tx.lease(scope, lease.lease_id, lock=True)
            if current is None:
                raise ContractError(ErrorCode.NOT_FOUND)
            settled = current.settle_write(writer.writer_id, self.clock())
            if settled is not current:
                tx.put_lease(scope, settled, current)
                tx.log(
                    scope,
                    settled,
                    "environment.write_settled",
                    {"operation": writer.operation.value, "failed": failure is not None},
                )
        if settled.state in NEEDS_CLEANUP:
            return self.cleanup(scope, settled)
        if settled is current:
            return current  # Fenced or replaced meanwhile: the newer state decides.
        if failure is not None:
            return self._fail(scope, settled, cause, failure)
        return self.check_readiness(
            UUID(scope.organization_id), UUID(scope.product_id), lease.lease_id
        )

    def check_readiness(
        self, organization_id: UUID, product_id: UUID, lease_id: str
    ) -> EnvironmentLease:
        scope = MissionScope(str(organization_id), str(product_id))
        lease = self._load(scope, lease_id)
        now = self.clock()
        if lease.state is not LeaseState.PROVISIONING or not lease.live(now):
            return lease
        if lease.writer is not None:
            return lease  # Not observable while a write may still change it.
        try:
            probe = self.provisioner.probe(self.identity(scope, lease))
        except Exception as error:  # noqa: BLE001 - an unanswered probe is not readiness.
            probe = Probe(False, {}, _describe(error))
        now = self.clock()
        if not probe.ready:
            if now >= lease.acquired_at + self.settings.readiness_timeout:
                return self._fail(
                    scope, lease, ReleaseCause.READINESS_FAILED, probe.reason or "not ready"
                )
            return lease
        try:
            fingerprint = Fingerprint.of(probe.fingerprint)
        except EnvironmentRejected as error:
            return self._fail(scope, lease, ReleaseCause.READINESS_FAILED, error.detail)
        with self.store.transaction() as tx:
            current = tx.lease(scope, lease_id, lock=True)
            if current is None or current != lease:
                return current or lease  # Changed meanwhile; the newer state decides.
            try:
                ready = lease.mark_ready(lease.generation, lease.holder, fingerprint, now)
            except EnvironmentRejected:
                return lease
            tx.put_lease(scope, ready, lease)
            tx.log(
                scope,
                ready,
                "environment.ready",
                {
                    "fingerprint": fingerprint.digest,
                    "unknown": [field.value for field in fingerprint.unknown],
                },
            )
        self._publish(scope, ready)
        return ready

    def reset(
        self, organization_id: UUID, product_id: UUID, lease_id: str, generation: int, holder: str
    ) -> EnvironmentLease:
        """Restore seeded state, then observe readiness again; a failed reset cleans up."""

        scope = MissionScope(str(organization_id), str(product_id))
        now = self.clock()
        with self.store.transaction() as tx:
            lease = tx.lease(scope, lease_id, lock=True)
            if lease is None:
                raise ContractError(ErrorCode.NOT_FOUND)
            writer = self._writer(lease, WriteOperation.RESET)
            try:
                resetting = lease.reset_started(generation, holder, now, writer)
            except EnvironmentRejected as error:
                raise _contract(error) from None
            if not tx.put_lease(scope, resetting, lease):
                raise ContractError(ErrorCode.STALE_REVISION)
            tx.log(scope, resetting, "environment.reset_started", {})
        self._withdraw(scope, resetting)
        ticket = WriteTicket(writer.writer_id, writer.deadline)
        try:
            self.provisioner.reset(self.identity(scope, resetting), ticket)
        except ProvisioningFailed as error:
            failure = _describe(error)
        except Exception as error:  # noqa: BLE001 - ambiguous: the reset may still commit.
            return self._unresolved(
                scope, resetting, writer, ReleaseCause.RESET_FAILED, _describe(error)
            )
        else:
            failure = None
        return self._settle(scope, resetting, writer, ReleaseCause.RESET_FAILED, failure)

    def renew(
        self,
        organization_id: UUID,
        product_id: UUID,
        lease_id: str,
        generation: int,
        holder: str,
        until: datetime,
    ) -> EnvironmentLease:
        scope = MissionScope(str(organization_id), str(product_id))
        now = self.clock()
        with self.store.transaction() as tx:
            lease = tx.lease(scope, lease_id, lock=True)
            if lease is None:
                raise ContractError(ErrorCode.NOT_FOUND)
            if until > lease.acquired_at + self.settings.max_lease:
                raise ContractError(ErrorCode.INVALID_INPUT)  # Beyond the funded cleanup.
            try:
                renewed = lease.renew(generation, holder, now, until)
            except EnvironmentRejected as error:
                raise _contract(error) from None
            if not tx.put_lease(scope, renewed, lease):
                raise ContractError(ErrorCode.STALE_REVISION)
        if renewed.state is LeaseState.READY:
            self._publish(scope, renewed)
        return renewed

    # -- release and cleanup -------------------------------------------------------------------

    def release(
        self,
        organization_id: UUID,
        product_id: UUID,
        lease_id: str,
        generation: int,
        holder: str,
        cause: ReleaseCause = ReleaseCause.RELEASED,
    ) -> EnvironmentLease:
        scope = MissionScope(str(organization_id), str(product_id))
        with self.store.transaction() as tx:
            lease = tx.lease(scope, lease_id, lock=True)
            if lease is None:
                raise ContractError(ErrorCode.NOT_FOUND)
            try:
                releasing = lease.release(generation, holder, cause)
            except EnvironmentRejected as error:
                raise _contract(error) from None
            if releasing is not lease:
                if not tx.put_lease(scope, releasing, lease):
                    raise ContractError(ErrorCode.STALE_REVISION)
                tx.log(scope, releasing, "environment.releasing", {"cause": cause.value})
        return self.cleanup(scope, releasing)

    def cleanup(self, scope: MissionScope, lease: EnvironmentLease) -> EnvironmentLease:
        """Destroy, then confirm from the independent inventory; never assume release."""

        if lease.state not in NEEDS_CLEANUP:
            return lease
        # The snapshot this attempt relies on; no writer can start in a cleanup state.
        lease = self._load(scope, lease.lease_id)
        if lease.state not in NEEDS_CLEANUP:
            return lease
        identity = self.identity(scope, lease)
        unresolved: str | None = None
        writer = lease.writer
        if writer is not None and writer.fenced_at is None and self.clock() >= writer.recheck_at:
            lease, unresolved = self._try_fence(scope, lease, writer)
            if lease.state not in NEEDS_CLEANUP:
                return lease
        # Taken after any fence evidence was recorded, so the inventory below is fresh.
        observed_from = self.clock()
        self._withdraw(scope, lease)
        destroy_error: str | None = None
        try:
            self.provisioner.destroy(identity)
        except Exception as error:  # noqa: BLE001 - recorded; the inventory decides.
            destroy_error = _describe(error)
        try:
            remaining = self.inventory.owned(identity)
        except Exception as error:  # noqa: BLE001 - unobserved is not removed.
            remaining = frozenset({f"inventory-unavailable:{_describe(error)}"})
        now = self.clock()
        with self.store.transaction() as tx:
            current = tx.lease(scope, lease.lease_id, lock=True)
            if current is None or current.state not in NEEDS_CLEANUP:
                return current or lease
            if current.writer != lease.writer:
                # The writer settled during this attempt: its settler cleans again.
                return current
            observed = current.cleanup_observed(
                remaining,
                observed_from,
                now,
                self.settings.orphan_owner,
                self.settings.orphan_retry,
            )
            note = unresolved or destroy_error
            if note is not None and observed.state is LeaseState.ORPHANED:
                observed = replace(observed, diagnostics=note[:500])
            if not tx.put_lease(scope, observed, current):
                return current
            if current.writer is not None and observed.writer is None:
                tx.log(
                    scope,
                    observed,
                    "environment.writer_resolved",
                    {"operation": current.writer.operation.value},
                )
            if observed.state is LeaseState.RELEASED:
                tx.log(scope, observed, "environment.cleanup_confirmed", {})
            else:
                assert observed.orphan is not None
                tx.log(
                    scope,
                    observed,
                    "environment.cleanup_failed",
                    {
                        "remaining": sorted(observed.orphan.remaining),
                        "owner": observed.orphan.owner,
                        "retry_at": encode_time(observed.orphan.retry_at),
                        "attempts": observed.orphan.attempts,
                    },
                )
        if observed.state is LeaseState.RELEASED and observed.cleanup_reservation_id is not None:
            try:
                self.admission.release(
                    UUID(scope.organization_id),
                    UUID(scope.product_id),
                    observed.cleanup_reservation_id,
                )
            except ContractError:
                pass  # Already released or lapsed: the hold returns at most once.
        return observed

    def _try_fence(
        self, scope: MissionScope, lease: EnvironmentLease, writer: Writer
    ) -> tuple[EnvironmentLease, str | None]:
        """Ask for positive fence evidence; record it, or say why the writer is unresolved."""

        if self.fence is None:
            return lease, "write unresolved: no writer fence is available"
        try:
            fenced = self.fence.fence(self.identity(scope, lease), writer.writer_id)
        except Exception as error:  # noqa: BLE001 - an unanswered fence is not a fence.
            return lease, f"write unresolved: fence failed: {_describe(error)}"
        if fenced is not True:
            return lease, "write unresolved: the target did not confirm a fence"
        with self.store.transaction() as tx:
            current = tx.lease(scope, lease.lease_id, lock=True)
            if current is None:
                raise ContractError(ErrorCode.NOT_FOUND)
            if current.state not in NEEDS_CLEANUP or current.writer != writer:
                return current, None  # Settled or resolved meanwhile.
            recorded = current.writer_fenced(writer.writer_id, self.clock())
            tx.put_lease(scope, recorded, current)
            tx.log(
                scope, recorded, "environment.writer_fenced", {"operation": writer.operation.value}
            )
        return recorded, None

    def sweep(self) -> list[EnvironmentLease]:
        """Fence expired leases and retry due cleanups, within ``sweep_limit``."""

        now = self.clock()
        with self.store.transaction() as tx:
            due = tx.due(now, self.settings.sweep_limit)
        results = []
        for item in due:
            lease = item.value
            if lease.state not in NEEDS_CLEANUP:
                with self.store.transaction() as tx:
                    current = tx.lease(item.scope, lease.lease_id, lock=True)
                    if current is None:
                        continue
                    expired = current.expire(now)
                    if expired is current:
                        continue
                    if not tx.put_lease(item.scope, expired, current):
                        continue
                    tx.log(item.scope, expired, "environment.expired", {})
                lease = expired
            results.append(self.cleanup(item.scope, lease))
        return results

    def orphans(self, organization_id: UUID, product_id: UUID) -> list[OrphanReport]:
        scope = MissionScope(str(organization_id), str(product_id))
        with self.store.transaction() as tx:
            leases = tx.orphans(scope)
        reports = []
        for lease in leases:
            assert lease.orphan is not None
            reports.append(
                OrphanReport(
                    lease.environment_id,
                    lease.lease_id,
                    lease.mission_id,
                    lease.generation,
                    lease.cause,
                    tuple(sorted(lease.orphan.remaining)),
                    lease.orphan.owner,
                    lease.orphan.retry_at,
                    lease.orphan.attempts,
                    lease.diagnostics,
                )
            )
        return reports

    # -- helpers -------------------------------------------------------------------------------

    def _load(self, scope: MissionScope, lease_id: str) -> EnvironmentLease:
        with self.store.transaction() as tx:
            lease = tx.lease(scope, lease_id, lock=False)
        if lease is None:
            raise ContractError(ErrorCode.NOT_FOUND)
        return lease

    def _fail(
        self, scope: MissionScope, lease: EnvironmentLease, cause: ReleaseCause, detail: str
    ) -> EnvironmentLease:
        with self.store.transaction() as tx:
            current = tx.lease(scope, lease.lease_id, lock=True)
            if current is None:
                raise ContractError(ErrorCode.NOT_FOUND)
            releasing = current.release(current.generation, current.holder, cause, detail)
            if releasing is not current:
                tx.put_lease(scope, releasing, current)
                tx.log(scope, releasing, "environment.releasing", {"cause": cause.value})
        return self.cleanup(scope, releasing)

    def _publish(self, scope: MissionScope, lease: EnvironmentLease) -> None:
        """Record readiness for admission, fenced by the lease that observed it.

        Admission stores readiness per environment, outside this transaction. After
        writing, the lease is read again: if it is no longer the same ready generation
        (a release, expiry or reset raced the write), readiness is withdrawn, so a late
        writer cannot leave a stale environment ready.
        """

        fingerprint = lease.fingerprint
        assert fingerprint is not None
        self.admission.record_readiness(
            UUID(scope.organization_id),
            UUID(scope.product_id),
            Readiness(
                lease.environment_id,
                fingerprint.get(FingerprintField.TARGET_REVISION) or UNKNOWN,
                fingerprint.digest,
                True,
                lease.expires_at,
            ),
        )
        with self.store.transaction() as tx:
            current = tx.current_lease(scope, lease.environment_id, lock=False)
        if (
            current is None
            or current.lease_id != lease.lease_id
            or current.state is not LeaseState.READY
            or current.fingerprint != fingerprint
        ):
            self._withdraw(scope, lease)

    def _withdraw(self, scope: MissionScope, lease: EnvironmentLease) -> None:
        """Mark the environment unready for admission before any destructive step."""

        self.admission.record_readiness(
            UUID(scope.organization_id),
            UUID(scope.product_id),
            Readiness(lease.environment_id, UNKNOWN, UNKNOWN, False, lease.acquired_at),
        )


class _Replayed(Exception):
    def __init__(self, lease: EnvironmentLease) -> None:
        super().__init__("replayed")
        self.lease = lease


def _describe(error: BaseException) -> str:
    """Bounded diagnostics: the error type and a short message, never raw tool output."""

    text = f"{type(error).__name__}: {error}"
    return text[:200]
