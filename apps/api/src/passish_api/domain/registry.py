"""Closed registry vocabulary and framework-independent values."""

from enum import StrEnum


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
    OWNER = "owner"
    READER = "reader"
