"""Executable v1 registration example, without transport or persistence adapters."""

import re
from dataclasses import dataclass, field
from typing import Literal, Protocol
from uuid import UUID

from passish_api.domain.registry import (
    AccessScope,
    Capability,
    EntityKind,
    ErrorCode,
    HistoryAction,
    InvalidReason,
)


@dataclass(frozen=True)
class OrganizationGrant:
    """Capabilities in one organization and the products they cover.

    ``access`` is ``organization`` with ``product_ids`` null for owners and
    organization readers, or ``products`` with the granted ids (possibly none) for
    a product-restricted reader, who never has ``registry:write`` (ADR 0028).
    """

    organization_id: UUID
    capabilities: tuple[Capability, ...]
    access: AccessScope = AccessScope.ORGANIZATION
    product_ids: tuple[UUID, ...] | None = None

    def __post_init__(self) -> None:
        if any(c not in ("registry:read", "registry:write") for c in self.capabilities):
            raise ValueError("invalid organization capability")
        if (self.access == AccessScope.PRODUCTS) != (self.product_ids is not None):
            raise ValueError("product ids accompany product access only")
        if self.access == AccessScope.PRODUCTS and "registry:write" in self.capabilities:
            raise ValueError("product access is read-only")


@dataclass(frozen=True)
class SessionProjection:
    """Only the current principal's verified grants, never all memberships."""

    capabilities: tuple[Capability, ...]
    organizations: tuple[OrganizationGrant, ...]

    def __post_init__(self) -> None:
        if any(c != "platform:organizations:create" for c in self.capabilities):
            raise ValueError("invalid platform capability")


@dataclass(frozen=True)
class FieldReason:
    """RFC 6901 pointer into command input; reasons are stable wire codes."""

    path: str
    reason: InvalidReason

    def __post_init__(self) -> None:
        if not self.path.startswith("/") or re.search(r"~(?![01])", self.path):
            raise ValueError("field path must be a JSON pointer")
        if self.reason not in ("required", "invalid_format", "out_of_range", "unknown_field"):
            raise ValueError("invalid field reason")


@dataclass(frozen=True)
class RegisteredPayload:
    key: str
    display_name: str
    action: Literal[HistoryAction.REGISTERED] = HistoryAction.REGISTERED


@dataclass(frozen=True)
class RenamedPayload:
    old_display_name: str
    new_display_name: str
    action: Literal[HistoryAction.RENAMED] = HistoryAction.RENAMED


@dataclass(frozen=True)
class RegistryHistory:
    """Version 1 DTO; entity_kind plus payload.action discriminate event semantics."""

    event_id: UUID
    organization_id: UUID
    product_id: UUID | None
    entity_id: UUID
    entity_kind: EntityKind
    revision: int
    actor_id: str
    request_id: str
    occurred_at: str
    recorded_at: str
    payload: RegisteredPayload | RenamedPayload
    schema_version: Literal[1] = 1
    event_type: str = field(init=False)

    def __post_init__(self) -> None:
        if self.entity_kind == "organization":
            if self.product_id is not None or self.entity_id != self.organization_id:
                raise ValueError("invalid organization history scope")
        elif self.product_id is None:
            raise ValueError("product history scope required")
        elif self.entity_kind == "product" and self.entity_id != self.product_id:
            raise ValueError("invalid product history identity")
        if self.revision < 1:
            raise ValueError("invalid history revision")
        object.__setattr__(self, "event_type", f"registry.{self.entity_kind}_{self.payload.action}")


class ContractError(Exception):
    """Safe application outcome; adapters map it to the documented envelope."""

    def __init__(self, code: ErrorCode, details: dict[str, object] | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.details = details or {}


@dataclass(frozen=True)
class Scope:
    organization_id: UUID
    can_read: bool
    can_write: bool


@dataclass(frozen=True)
class Registration:
    key: str
    display_name: str

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,62}", self.key):
            raise ValueError("invalid key")
        if not self.display_name.strip() or len(self.display_name.strip()) > 120:
            raise ValueError("invalid display_name")
        object.__setattr__(self, "display_name", self.display_name.strip())


@dataclass(frozen=True)
class ProductSummary:
    product_id: UUID
    organization_id: UUID
    key: str
    display_name: str
    revision: int


class RegistrationPort(Protocol):
    """Atomic record/history operations; application transaction owns commit.

    Real adapters must enforce scoped uniqueness and revisions atomically, not
    perform check-then-write. This example does not implement a unit of work.
    """

    def insert(self, organization_id: UUID, command: Registration) -> ProductSummary: ...

    def get(self, organization_id: UUID, product_id: UUID) -> ProductSummary: ...

    def rename(
        self, organization_id: UUID, product_id: UUID, display_name: str, expected_revision: int
    ) -> ProductSummary: ...


def register_product(scope: Scope, command: Registration, port: RegistrationPort) -> ProductSummary:
    if not scope.can_write:
        raise ContractError(ErrorCode.FORBIDDEN)
    return port.insert(scope.organization_id, command)


def get_product(scope: Scope, product_id: UUID, port: RegistrationPort) -> ProductSummary:
    if not scope.can_read:
        raise ContractError(ErrorCode.FORBIDDEN)
    return port.get(scope.organization_id, product_id)


def rename_product(
    scope: Scope,
    product_id: UUID,
    display_name: str,
    expected_revision: int,
    port: RegistrationPort,
) -> ProductSummary:
    if not scope.can_write:
        raise ContractError(ErrorCode.FORBIDDEN)
    if type(expected_revision) is not int or expected_revision < 1:
        raise ValueError("invalid expected_revision")
    name = Registration("validation", display_name).display_name
    return port.rename(scope.organization_id, product_id, name, expected_revision)
