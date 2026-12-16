"""Isolated contract for scoped, bitemporal learning and knowledge claims.

Implements the learning and knowledge governance rules from docs/architecture-detail.md:
observed, inferred and approved knowledge stay distinct; authority is configured by
subject; corrections append history rather than erasing it; effective time records
applicability and recorded time records when knowledge arrived; contradictory claims on
distinct keys coexist without a universal precedence rule. This is an offline contract
experiment, not a production authorization provider.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

__all__ = ["Claim", "Journal", "Kind", "Scope"]


def _require_text(name: str, value: object) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a nonblank string")


def _require_int(name: str, value: object, *, minimum: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    if value < minimum:
        raise ValueError(f"{name} must be at least {minimum}")


def _validate_scope(scope: object) -> None:
    if not isinstance(scope, Scope):
        raise ValueError("scope must be a Scope")
    _require_text("tenant", scope.tenant)
    _require_text("product", scope.product)


def _validate_claim(claim: object) -> None:
    if not isinstance(claim, Claim):
        raise ValueError("claim must be a Claim")
    _validate_scope(claim.scope)
    _require_text("key", claim.key)
    _require_int("revision", claim.revision, minimum=1)
    _require_text("subject", claim.subject)
    _require_text("value", claim.value)
    if not isinstance(claim.kind, Kind):
        raise ValueError("kind must be a Kind")
    _require_text("source", claim.source)
    _require_int("effective", claim.effective, minimum=0)
    _require_int("recorded", claim.recorded, minimum=0)
    if claim.expires is not None:
        _require_int("expires", claim.expires, minimum=0)
        if claim.expires <= claim.effective:
            raise ValueError("expires must be after effective")


@dataclass(frozen=True, slots=True)
class Scope:
    """Tenant and product boundary; knowledge never crosses scopes implicitly."""

    tenant: str
    product: str

    def __post_init__(self) -> None:
        _validate_scope(self)


class Kind(StrEnum):
    """Knowledge category preserved exactly as submitted."""

    OBSERVED = "observed"
    INFERRED = "inferred"
    APPROVED = "approved"


@dataclass(frozen=True, slots=True)
class Claim:
    """Immutable revision of a keyed claim with effective, recorded and expiry ticks."""

    scope: Scope
    key: str
    revision: int
    subject: str
    value: str
    kind: Kind
    source: str
    effective: int
    recorded: int
    expires: int | None = None

    def __post_init__(self) -> None:
        _validate_claim(self)


class Journal:
    """Append-only claim history with per-(scope, key) optimistic revisions."""

    __slots__ = ("_history",)

    def __init__(self) -> None:
        self._history: dict[tuple[Scope, str], tuple[Claim, ...]] = {}

    def append(
        self,
        claim: Claim,
        *,
        expected: int,
        authority: tuple[Scope, str] | None = None,
    ) -> None:
        """Append the next revision of a key, validating everything before mutation."""
        _validate_claim(claim)
        _require_int("expected", expected, minimum=0)
        if authority is not None:
            if not isinstance(authority, tuple) or len(authority) != 2:
                raise ValueError("authority must be a (scope, subject) tuple")
            _validate_scope(authority[0])
            _require_text("authority subject", authority[1])
        if claim.kind is Kind.APPROVED and authority != (claim.scope, claim.subject):
            raise ValueError("approved claims require matching (scope, subject) authority")

        slot = (claim.scope, claim.key)
        history = self._history.get(slot, ())
        previous = history[-1] if history else None
        current = previous.revision if previous is not None else 0
        if expected != current:
            raise ValueError(f"expected revision {expected} does not match current {current}")
        if claim.revision != expected + 1:
            raise ValueError(f"revision must be {expected + 1}")
        if previous is not None:
            if claim.recorded <= previous.recorded:
                raise ValueError("recorded time must strictly increase per key")
            if claim.subject != previous.subject:
                raise ValueError("subject must stay fixed per key")
            if previous.kind is Kind.APPROVED and claim.kind is not Kind.APPROVED:
                raise ValueError("an approved key accepts only approved revisions")

        self._history[slot] = (*history, claim)

    def view(
        self,
        scope: Scope,
        subject: str,
        *,
        effective: int,
        recorded: int,
    ) -> tuple[Claim, ...]:
        """Return the current claims per key for a subject as known at both cutoffs.

        For each key, select the latest recorded revision that was recorded and effective
        at or before the cutoffs; if that revision has expired by the effective cutoff the
        key is omitted rather than falling back to an obsolete revision.
        """
        _validate_scope(scope)
        _require_text("subject", subject)
        _require_int("effective", effective, minimum=0)
        _require_int("recorded", recorded, minimum=0)

        selected: list[Claim] = []
        for (claim_scope, _key), history in self._history.items():
            if claim_scope != scope or history[0].subject != subject:
                continue
            latest: Claim | None = None
            for claim in history:
                if claim.recorded <= recorded and claim.effective <= effective:
                    if latest is None or claim.recorded > latest.recorded:
                        latest = claim
            if latest is None:
                continue
            if latest.expires is not None and latest.expires <= effective:
                continue
            selected.append(latest)
        return tuple(sorted(selected, key=lambda claim: claim.key))
