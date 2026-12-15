"""BC11 environment leases: ownership, expiry, readiness, fingerprints and cleanup (#49).

Framework-free and immutable. A lease gives one holder exclusive use of a scoped
environment until it expires. Every acquisition of an environment advances its
generation, so a command from an older holder is stale. Readiness is an observed
application condition recorded with a fingerprint; a fingerprint field that was not
observed stays unknown and is never guessed. An expired lease is never renewed.

Cleanup is accounted separately from the work. Only an independent inventory of what
remains can confirm release: a destroy call that returned without error proves
nothing. While resources remain, the lease is an orphan with a responsible owner,
the remaining resource references and a retry deadline, until a later inventory finds
them gone. Storage, clocks and the provisioning and inventory adapters stay outside.

An external write (provisioning or reset) is recorded on the lease as a ``Writer``
before it starts. A release or expiry may overtake it, but an inventory confirms
cleanup only if it was observed with no writer recorded, or began after positive,
independent evidence that the target rejects every further write of that writer. Time
alone proves nothing: a delayed request or a paused process can still commit after any
client deadline, so ``recheck_at`` only says when to look again. Until a writer
returns or is fenced, it is part of what remains.
"""

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum


class LeaseState(StrEnum):
    PROVISIONING = "provisioning"
    READY = "ready"
    RELEASING = "releasing"
    RELEASED = "released"
    ORPHANED = "orphaned"


# States in which the lease still holds the environment.
LIVE = frozenset({LeaseState.PROVISIONING, LeaseState.READY})
# States whose resources may still exist and must be accounted for.
NEEDS_CLEANUP = frozenset({LeaseState.RELEASING, LeaseState.ORPHANED})


class ReleaseCause(StrEnum):
    RELEASED = "released"
    EXPIRED = "expired"
    READINESS_FAILED = "readiness_failed"
    PROVISIONING_FAILED = "provisioning_failed"
    RESET_FAILED = "reset_failed"
    CANCELLED = "cancelled"


class WriteOperation(StrEnum):
    PROVISION = "provision"
    RESET = "reset"


class EnvironmentRejection(StrEnum):
    INVALID_INPUT = "invalid_input"
    STALE_GENERATION = "stale_generation"
    NOT_HOLDER = "not_holder"
    LEASE_EXPIRED = "lease_expired"
    ILLEGAL_TRANSITION = "illegal_transition"


class EnvironmentRejected(Exception):
    def __init__(self, code: EnvironmentRejection, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


def _reject(code: EnvironmentRejection, detail: str) -> EnvironmentRejected:
    return EnvironmentRejected(code, detail)


def _aware(value: datetime, name: str) -> None:
    if value.tzinfo is None:
        raise _reject(EnvironmentRejection.INVALID_INPUT, f"{name} must be timezone aware")


class FingerprintField(StrEnum):
    """What an environment fingerprint records (architecture-detail, environment contract)."""

    TARGET_REVISION = "target_revision"
    ARTIFACT_DIGEST = "artifact_digest"
    SOURCE_REVISION = "source_revision"
    PROFILE_REVISION = "profile_revision"
    CONFIGURATION_REVISION = "configuration_revision"
    DATASET_REVISION = "dataset_revision"
    MIGRATION_REVISION = "migration_revision"
    SIMULATION_REVISION = "simulation_revision"


_VALUE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:@/+=-]{0,199}$")
_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")


@dataclass(frozen=True)
class Fingerprint:
    """Observed environment inputs; fields that were not observed are unknown, not empty."""

    known: tuple[tuple[FingerprintField, str], ...] = ()

    @classmethod
    def of(cls, values: Mapping[str, str | None]) -> "Fingerprint":
        normalized: dict[FingerprintField, str] = {}
        for raw, value in values.items():
            try:
                field = FingerprintField(raw)
            except ValueError:
                raise _reject(
                    EnvironmentRejection.INVALID_INPUT, "unknown fingerprint field"
                ) from None
            if value is None:
                continue
            if not isinstance(value, str) or not _VALUE.match(value):
                raise _reject(EnvironmentRejection.INVALID_INPUT, f"invalid {field.value}")
            if field is FingerprintField.ARTIFACT_DIGEST and not _DIGEST.match(value):
                raise _reject(
                    EnvironmentRejection.INVALID_INPUT, "artifact_digest must be sha256:<64 hex>"
                )
            normalized[field] = value
        return cls(tuple(sorted(normalized.items())))

    def __post_init__(self) -> None:
        fields = [field for field, _ in self.known]
        if fields != sorted(set(fields)):
            raise _reject(EnvironmentRejection.INVALID_INPUT, "use Fingerprint.of")

    def get(self, field: FingerprintField) -> str | None:
        return dict(self.known).get(field)

    @property
    def unknown(self) -> tuple[FingerprintField, ...]:
        present = {field for field, _ in self.known}
        return tuple(field for field in FingerprintField if field not in present)

    def as_dict(self) -> dict[str, str | None]:
        """Every field, with ``None`` for unknown, so unknown is never read as empty."""

        values = dict(self.known)
        return {field.value: values.get(field) for field in FingerprintField}

    @property
    def digest(self) -> str:
        """Stable over all fields; an unknown field differs from any observed value."""

        canonical = json.dumps(self.as_dict(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode()).hexdigest()


@dataclass(frozen=True)
class Orphan:
    """Resources that an independent inventory still found after cleanup."""

    remaining: frozenset[str]
    owner: str
    retry_at: datetime
    attempts: int


@dataclass(frozen=True)
class Writer:
    """An external write that may still commit until it returns or is fenced.

    ``deadline`` is what the provisioner was asked to finish by, and ``recheck_at`` when
    cleanup next looks for evidence; neither proves the write stopped. ``fenced_at`` is
    set only from positive evidence that the target rejects the writer, and ``outcome``
    records an ambiguous error, such as a timeout, after which the write may commit.
    """

    writer_id: str
    operation: WriteOperation
    deadline: datetime
    recheck_at: datetime
    fenced_at: datetime | None = None
    outcome: str | None = None

    def __post_init__(self) -> None:
        _aware(self.deadline, "deadline")
        _aware(self.recheck_at, "recheck_at")
        if self.fenced_at is not None:
            _aware(self.fenced_at, "fenced_at")
        if self.recheck_at < self.deadline:
            raise _reject(EnvironmentRejection.INVALID_INPUT, "recheck precedes the deadline")

    def fenced_before(self, observed_from: datetime) -> bool:
        """Positive fence evidence was recorded before this observation began."""

        return self.fenced_at is not None and observed_from >= self.fenced_at

    @property
    def reference(self) -> str:
        return f"writer:{self.operation.value}:{self.writer_id}"


@dataclass(frozen=True)
class EnvironmentLease:
    """One holder's exclusive, expiring use of a scoped environment."""

    lease_id: str
    environment_id: str
    mission_id: str
    operation_key: str
    holder: str
    generation: int
    state: LeaseState
    acquired_at: datetime
    expires_at: datetime
    cleanup_reservation_id: str | None = None
    fingerprint: Fingerprint | None = None
    ready_at: datetime | None = None
    cause: ReleaseCause | None = None
    diagnostics: str | None = None
    orphan: Orphan | None = None
    released_at: datetime | None = None
    writer: Writer | None = None

    def __post_init__(self) -> None:
        _aware(self.acquired_at, "acquired_at")
        _aware(self.expires_at, "expires_at")
        if self.generation < 1:
            raise _reject(EnvironmentRejection.INVALID_INPUT, "generation starts at 1")
        if self.expires_at <= self.acquired_at:
            raise _reject(EnvironmentRejection.INVALID_INPUT, "lease must expire after it starts")
        if self.state is LeaseState.READY and (self.fingerprint is None or self.ready_at is None):
            raise _reject(EnvironmentRejection.INVALID_INPUT, "ready needs a fingerprint")
        if (self.state is LeaseState.ORPHANED) != (self.orphan is not None):
            raise _reject(EnvironmentRejection.INVALID_INPUT, "orphan record must match state")
        if self.writer is not None and self.state in (LeaseState.READY, LeaseState.RELEASED):
            raise _reject(
                EnvironmentRejection.INVALID_INPUT, f"{self.state} with a write in flight"
            )

    @classmethod
    def acquire(
        cls,
        lease_id: str,
        environment_id: str,
        mission_id: str,
        operation_key: str,
        holder: str,
        previous_generation: int,
        now: datetime,
        ttl: timedelta,
        cleanup_reservation_id: str | None,
    ) -> "EnvironmentLease":
        """A new lease fences every older holder of the environment."""

        for value, name in ((operation_key, "operation_key"), (holder, "holder")):
            if not isinstance(value, str) or not value.strip() or len(value) > 200:
                raise _reject(
                    EnvironmentRejection.INVALID_INPUT, f"{name} must be 1-200 characters"
                )
        if ttl <= timedelta(0):
            raise _reject(EnvironmentRejection.INVALID_INPUT, "ttl must be positive")
        return cls(
            lease_id,
            environment_id,
            mission_id,
            operation_key,
            holder,
            previous_generation + 1,
            LeaseState.PROVISIONING,
            now,
            now + ttl,
            cleanup_reservation_id,
        )

    # -- queries ----------------------------------------------------------------------------

    def expired(self, now: datetime) -> bool:
        return now >= self.expires_at

    def live(self, now: datetime) -> bool:
        return self.state in LIVE and not self.expired(now)

    def usable(self, now: datetime) -> bool:
        """Dispatch may use the environment only while the lease is ready and unexpired."""

        return self.state is LeaseState.READY and not self.expired(now)

    # -- holder commands ----------------------------------------------------------------------

    def _check(self, generation: int, holder: str) -> None:
        if generation != self.generation:
            raise _reject(EnvironmentRejection.STALE_GENERATION, "lease generation changed")
        if holder != self.holder:
            raise _reject(EnvironmentRejection.NOT_HOLDER, "lease held by another holder")

    def _live(self, generation: int, holder: str, now: datetime) -> None:
        self._check(generation, holder)
        if self.state not in LIVE:
            raise _reject(EnvironmentRejection.ILLEGAL_TRANSITION, f"lease is {self.state}")
        if self.expired(now):
            raise _reject(EnvironmentRejection.LEASE_EXPIRED, "an expired lease cannot be used")

    def mark_ready(
        self, generation: int, holder: str, fingerprint: Fingerprint, now: datetime
    ) -> "EnvironmentLease":
        self._live(generation, holder, now)
        if self.writer is not None:
            raise _reject(EnvironmentRejection.ILLEGAL_TRANSITION, "a write is in flight")
        if self.state is LeaseState.READY:
            if fingerprint != self.fingerprint:
                raise _reject(EnvironmentRejection.ILLEGAL_TRANSITION, "fingerprint changed")
            return self
        return replace(self, state=LeaseState.READY, fingerprint=fingerprint, ready_at=now)

    def reset_started(
        self, generation: int, holder: str, now: datetime, writer: Writer
    ) -> "EnvironmentLease":
        """A reset invalidates readiness until the environment is observed again."""

        self._live(generation, holder, now)
        if writer.operation is not WriteOperation.RESET:
            raise _reject(EnvironmentRejection.INVALID_INPUT, "a reset needs a reset writer")
        unready = replace(self, state=LeaseState.PROVISIONING, fingerprint=None, ready_at=None)
        return unready._start_write(now, writer)

    def begin_write(self, now: datetime, writer: Writer) -> "EnvironmentLease":
        """Record a provisioning write before it starts; one writer at a time."""

        if self.state is not LeaseState.PROVISIONING or self.expired(now):
            raise _reject(EnvironmentRejection.ILLEGAL_TRANSITION, f"lease is {self.state}")
        return self._start_write(now, writer)

    def _start_write(self, now: datetime, writer: Writer) -> "EnvironmentLease":
        if self.writer is not None:
            raise _reject(EnvironmentRejection.ILLEGAL_TRANSITION, "a write is unresolved")
        if writer.fenced_at is not None or writer.outcome is not None:
            raise _reject(EnvironmentRejection.INVALID_INPUT, "a new writer is unresolved")
        if writer.deadline > self.expires_at or writer.deadline <= now:
            raise _reject(EnvironmentRejection.INVALID_INPUT, "write must end by lease expiry")
        return replace(self, writer=writer)

    def settle_write(self, writer_id: str, now: datetime) -> "EnvironmentLease":
        """The writer returned definitely. If cleanup overtook it, make cleanup due now."""

        if self.writer is None or self.writer.writer_id != writer_id:
            return self
        settled = replace(self, writer=None)
        if settled.orphan is not None:
            settled = replace(settled, orphan=replace(settled.orphan, retry_at=now))
        return settled

    def write_unresolved(self, writer_id: str, outcome: str) -> "EnvironmentLease":
        """The writer returned ambiguously (for example a timeout): it may still commit."""

        if self.writer is None or self.writer.writer_id != writer_id:
            return self
        return replace(self, writer=replace(self.writer, outcome=outcome[:200]))

    def writer_fenced(self, writer_id: str, now: datetime) -> "EnvironmentLease":
        """Record positive evidence that the target rejects every further write."""

        if self.state not in NEEDS_CLEANUP:
            raise _reject(EnvironmentRejection.ILLEGAL_TRANSITION, f"lease is {self.state}")
        if self.writer is None or self.writer.writer_id != writer_id:
            return self
        if self.writer.fenced_at is not None:
            return self
        return replace(self, writer=replace(self.writer, fenced_at=now))

    def renew(
        self, generation: int, holder: str, now: datetime, until: datetime
    ) -> "EnvironmentLease":
        self._live(generation, holder, now)
        _aware(until, "until")
        return replace(self, expires_at=max(self.expires_at, until))

    def release(
        self,
        generation: int,
        holder: str,
        cause: ReleaseCause,
        diagnostics: str | None = None,
    ) -> "EnvironmentLease":
        """Start cleanup. Repeating a release of the same generation is a no-op."""

        self._check(generation, holder)
        if self.state not in LIVE:
            return self
        return self._releasing(cause, diagnostics)

    def _releasing(self, cause: ReleaseCause, diagnostics: str | None) -> "EnvironmentLease":
        if diagnostics is not None:
            diagnostics = diagnostics[:500]
        return replace(
            self, state=LeaseState.RELEASING, cause=cause, diagnostics=diagnostics, released_at=None
        )

    # -- system commands ----------------------------------------------------------------------

    def expire(self, now: datetime) -> "EnvironmentLease":
        """Fence an expired live lease into cleanup; anything else is unchanged."""

        if self.state in LIVE and self.expired(now):
            return self._releasing(ReleaseCause.EXPIRED, None)
        return self

    def cleanup_observed(
        self,
        remaining: frozenset[str],
        observed_from: datetime,
        now: datetime,
        owner: str,
        retry_after: timedelta,
    ) -> "EnvironmentLease":
        """Apply an independent inventory whose cleanup attempt began at ``observed_from``.

        An empty inventory confirms release only when no write could have followed it:
        no writer is recorded, or the attempt began after positive fence evidence was
        recorded. Otherwise the lease becomes, or stays, an orphan with an owner, the
        remaining references (an unresolved writer among them) and a retry deadline,
        which waits for the writer's recheck time.
        """

        if self.state not in NEEDS_CLEANUP:
            raise _reject(EnvironmentRejection.ILLEGAL_TRANSITION, f"lease is {self.state}")
        lease, retry_at = self, now + retry_after
        if self.writer is not None:
            if self.writer.fenced_before(observed_from):
                lease = replace(self, writer=None)
            else:
                remaining = remaining | {self.writer.reference}
                if now < self.writer.recheck_at:
                    retry_at = self.writer.recheck_at
        if not remaining:
            return replace(lease, state=LeaseState.RELEASED, orphan=None, released_at=now)
        if not owner.strip():
            raise _reject(EnvironmentRejection.INVALID_INPUT, "an orphan needs an owner")
        attempts = 1 if self.orphan is None else self.orphan.attempts + 1
        return replace(
            lease,
            state=LeaseState.ORPHANED,
            orphan=Orphan(frozenset(remaining), owner, retry_at, attempts),
        )
