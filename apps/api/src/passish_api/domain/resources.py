"""BC16 resource governance: resource vectors, hierarchical budgets and reservations.

Framework-free and immutable. A budget account tracks capacity, a protected cleanup
reserve, outstanding reservations, actual consumption and overrun separately. Work can
never use the cleanup reserve; cleanup can. Missing capacity is zero, so an
unconfigured resource kind is denied by default. Storage locks and atomicity across
organization, product and mission accounts belong to the application and adapter.
"""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum


class ResourceKind(StrEnum):
    WORKER_SLOTS = "worker_slots"
    BROWSER_SLOTS = "browser_slots"
    CPU_MILLIS = "cpu_millis"
    MEMORY_MB = "memory_mb"
    ELAPSED_SECONDS = "elapsed_seconds"
    TOKENS = "tokens"
    SPEND_MICROS = "spend_micros"
    STORAGE_MB = "storage_mb"
    EXTERNAL_CALLS = "external_calls"


class BudgetLevel(StrEnum):
    ORGANIZATION = "organization"
    PRODUCT = "product"
    MISSION = "mission"


class Purpose(StrEnum):
    WORK = "work"
    CLEANUP = "cleanup"


class ReservationStatus(StrEnum):
    ACTIVE = "active"
    RELEASED = "released"


class ResourceRejection(StrEnum):
    INVALID_INPUT = "invalid_input"
    INSUFFICIENT = "insufficient_budget"
    RESERVATION_CLOSED = "reservation_closed"
    RESERVATION_EXPIRED = "reservation_expired"


class ResourceRejected(Exception):
    def __init__(self, code: ResourceRejection, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


MAX_AMOUNT = 10**15


@dataclass(frozen=True)
class Resources:
    """Non-negative integer amounts by kind; zero amounts are dropped (canonical)."""

    amounts: tuple[tuple[ResourceKind, int], ...] = ()

    @classmethod
    def of(cls, values: Mapping[ResourceKind, int] | Mapping[str, int]) -> "Resources":
        normalized: dict[ResourceKind, int] = {}
        for raw, amount in values.items():
            try:
                kind = ResourceKind(raw)
            except ValueError:
                raise ResourceRejected(
                    ResourceRejection.INVALID_INPUT, "unknown resource kind"
                ) from None
            if type(amount) is not int or not 0 <= amount <= MAX_AMOUNT:
                raise ResourceRejected(
                    ResourceRejection.INVALID_INPUT, f"{kind} must be an integer 0-{MAX_AMOUNT}"
                )
            if amount:
                normalized[kind] = amount
        return cls(tuple(sorted(normalized.items())))

    def __post_init__(self) -> None:
        kinds = [kind for kind, _ in self.amounts]
        if kinds != sorted(set(kinds)) or any(
            type(amount) is not int or amount <= 0 for _, amount in self.amounts
        ):
            raise ResourceRejected(ResourceRejection.INVALID_INPUT, "use Resources.of")

    def get(self, kind: ResourceKind) -> int:
        return dict(self.amounts).get(kind, 0)

    @property
    def kinds(self) -> frozenset[ResourceKind]:
        return frozenset(kind for kind, _ in self.amounts)

    def as_dict(self) -> dict[ResourceKind, int]:
        return dict(self.amounts)

    def __bool__(self) -> bool:
        return bool(self.amounts)

    def __add__(self, other: "Resources") -> "Resources":
        kinds = self.kinds | other.kinds
        return Resources.of({k: self.get(k) + other.get(k) for k in kinds})

    def minus(self, other: "Resources") -> "Resources":
        """Subtract, clamping each kind at zero."""

        return Resources.of({k: max(0, self.get(k) - other.get(k)) for k in self.kinds})

    def capped(self, ceiling: "Resources") -> "Resources":
        return Resources.of({k: min(self.get(k), ceiling.get(k)) for k in self.kinds})

    def fits(self, ceiling: "Resources") -> bool:
        return all(amount <= ceiling.get(kind) for kind, amount in self.amounts)


EMPTY = Resources()


@dataclass(frozen=True)
class BudgetAccount:
    """One budget at one level. ``reserved + consumed`` never exceeds ``capacity``."""

    capacity: Resources
    cleanup_reserve: Resources = EMPTY
    reserved: Resources = EMPTY
    consumed: Resources = EMPTY
    overrun: Resources = EMPTY

    def __post_init__(self) -> None:
        if not self.cleanup_reserve.fits(self.capacity):
            raise ResourceRejected(
                ResourceRejection.INVALID_INPUT, "cleanup reserve exceeds capacity"
            )
        if not (self.reserved + self.consumed).fits(self.capacity):
            raise ResourceRejected(ResourceRejection.INVALID_INPUT, "account is overspent")

    def available(self, purpose: Purpose) -> Resources:
        """Capacity left for ``purpose``; overrun and the cleanup reserve count against work."""

        used = self.reserved + self.consumed + self.overrun
        if purpose is Purpose.WORK:
            used = used + self.cleanup_reserve
        return self.capacity.minus(used)

    def shortfall(self, amount: Resources, purpose: Purpose) -> frozenset[ResourceKind]:
        available = self.available(purpose)
        return frozenset(kind for kind, value in amount.amounts if value > available.get(kind))

    def reserve(self, amount: Resources, purpose: Purpose) -> "BudgetAccount":
        missing = self.shortfall(amount, purpose)
        if missing:
            raise ResourceRejected(
                ResourceRejection.INSUFFICIENT, "short of " + ", ".join(sorted(missing))
            )
        return replace(self, reserved=self.reserved + amount)

    def charge(self, usage: "Usage") -> "BudgetAccount":
        """Move the charged hold from reserved to consumed and record any overrun."""

        charged, overrun = usage.charged, usage.overrun
        return replace(
            self,
            reserved=self.reserved.minus(charged),
            consumed=self.consumed + charged,
            overrun=self.overrun + overrun,
        )

    def release(self, amount: Resources) -> "BudgetAccount":
        return replace(self, reserved=self.reserved.minus(amount))


@dataclass(frozen=True)
class Usage:
    """Effect of one unique usage event on its reservation and accounts."""

    charged: Resources
    overrun: Resources


@dataclass(frozen=True)
class Reservation:
    """A hold for one logical allocation; actuals and release are applied exactly once.

    Usage first draws down the hold; the excess is recorded as overrun rather than
    hidden or rejected, because actual consumption is a fact. Release returns the
    remaining hold once. Identity and exactly-once delivery of usage events are
    enforced by the store; this value computes their effect.
    """

    held: Resources
    purpose: Purpose
    expires_at: datetime
    used: Resources = EMPTY
    status: ReservationStatus = ReservationStatus.ACTIVE

    def __post_init__(self) -> None:
        if self.expires_at.tzinfo is None:
            raise ResourceRejected(ResourceRejection.INVALID_INPUT, "expiry must be aware")

    @property
    def remaining(self) -> Resources:
        return self.held.minus(self.used)

    @property
    def active(self) -> bool:
        return self.status is ReservationStatus.ACTIVE

    def expired(self, now: datetime) -> bool:
        return now >= self.expires_at

    def record_usage(self, amount: Resources) -> tuple["Reservation", Usage]:
        """Usage is recorded even after release; it then counts entirely as overrun."""

        charged = amount.capped(self.remaining) if self.active else EMPTY
        overrun = amount.minus(charged)
        return replace(self, used=self.used + amount), Usage(charged, overrun)

    def release(self) -> tuple["Reservation", Resources]:
        """Return the unused balance once; a repeat returns nothing."""

        if not self.active:
            return self, EMPTY
        return replace(self, status=ReservationStatus.RELEASED), self.remaining

    def renew(self, now: datetime, until: datetime) -> "Reservation":
        if not self.active:
            raise ResourceRejected(ResourceRejection.RESERVATION_CLOSED, "reservation released")
        if self.expired(now):
            raise ResourceRejected(
                ResourceRejection.RESERVATION_EXPIRED, "an expired hold cannot be revived"
            )
        return replace(self, expires_at=max(self.expires_at, until))
