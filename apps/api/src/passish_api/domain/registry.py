"""Closed registry vocabulary and framework-independent values."""

from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID


class EntityKind(StrEnum):
    ORGANIZATION = "organization"
    PRODUCT = "product"
    SYSTEM = "system"
    ENVIRONMENT = "environment"


class Capability(StrEnum):
    CREATE_ORGANIZATION = "platform:organizations:create"
    READ = "registry:read"
    WRITE = "registry:write"


class ErrorCode(StrEnum):
    UNAUTHENTICATED = "unauthenticated"
    FORBIDDEN = "forbidden"
    NOT_FOUND = "not_found"
    DUPLICATE_KEY = "duplicate_key"
    STALE_REVISION = "stale_revision"
    INVALID_INPUT = "invalid_input"
    UNAVAILABLE = "unavailable"


class InvalidReason(StrEnum):
    REQUIRED = "required"
    INVALID_FORMAT = "invalid_format"
    OUT_OF_RANGE = "out_of_range"
    UNKNOWN_FIELD = "unknown_field"


class HistoryAction(StrEnum):
    REGISTERED = "registered"
    RENAMED = "renamed"


class Role(StrEnum):
    """Membership role. ``product_reader`` reads only explicitly granted products."""

    OWNER = "owner"
    READER = "reader"
    PRODUCT_READER = "product_reader"


class AccessScope(StrEnum):
    """Whether a membership covers the whole organization or listed products only."""

    ORGANIZATION = "organization"
    PRODUCTS = "products"


@dataclass(frozen=True)
class Access:
    """Resolved authority of one principal in one organization (ADR 0028).

    The restriction comes from the role, never from the presence of grants: a
    ``product_reader`` with no grant reads nothing, so removing the last grant can
    never widen scope. Grants confer read access only; writes need the owner role.
    """

    role: Role
    products: frozenset[UUID] = frozenset()

    def __post_init__(self) -> None:
        if self.role is not Role.PRODUCT_READER and self.products:
            raise ValueError("product grants apply only to product_reader memberships")

    @property
    def scope(self) -> AccessScope:
        return AccessScope.PRODUCTS if self.restricted else AccessScope.ORGANIZATION

    @property
    def restricted(self) -> bool:
        return self.role is Role.PRODUCT_READER

    @property
    def writes(self) -> bool:
        return self.role is Role.OWNER

    def reads(self, product_id: UUID) -> bool:
        return not self.restricted or product_id in self.products
