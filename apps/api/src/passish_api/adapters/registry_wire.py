"""One validated command/DTO mapping shared by HTTP and MCP adapters."""

import json
from dataclasses import asdict
from enum import StrEnum
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from passish_api.application.registration_contract import (
    ContractError,
    RegisteredPayload,
    Registration,
    RenamedPayload,
    SessionProjection,
)
from passish_api.application.registry import Principal, RegistryRecord, RegistryService
from passish_api.domain.registry import EntityKind, ErrorCode, InvalidReason


class Operation(StrEnum):
    SESSION = "get_session"
    CREATE_ORGANIZATION = "create_organization"
    LIST_ORGANIZATIONS = "list_organizations"
    REGISTER_PRODUCT = "register_product"
    LIST_PRODUCTS = "list_products"
    GET_PRODUCT = "get_product"
    RENAME_PRODUCT = "rename_product"
    REGISTER_SYSTEM = "register_system"
    LIST_SYSTEMS = "list_systems"
    RENAME_SYSTEM = "rename_system"
    REGISTER_ENVIRONMENT = "register_environment"
    LIST_ENVIRONMENTS = "list_environments"
    RENAME_ENVIRONMENT = "rename_environment"
    HISTORY = "list_registry_history"


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class RegisterInput(Input):
    key: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]{0,62}$")]
    display_name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
    ]


class PageInput(Input):
    limit: int = Field(default=50, ge=1, le=100)
    cursor: str | None = Field(default=None, max_length=2048)


class OrganizationPage(PageInput):
    organization_id: UUID


class ProductPage(OrganizationPage):
    product_id: UUID


class ProductRegistration(RegisterInput):
    organization_id: UUID


class ChildRegistration(ProductRegistration):
    product_id: UUID


class ProductIdentity(Input):
    organization_id: UUID
    product_id: UUID


class RenameInput(ProductIdentity):
    display_name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
    ]
    expected_revision: int = Field(ge=1)


class SystemRename(RenameInput):
    system_id: UUID


class EnvironmentRename(RenameInput):
    environment_id: UUID


INPUTS: dict[Operation, type[Input]] = {
    Operation.SESSION: Input,
    Operation.CREATE_ORGANIZATION: RegisterInput,
    Operation.LIST_ORGANIZATIONS: PageInput,
    Operation.REGISTER_PRODUCT: ProductRegistration,
    Operation.LIST_PRODUCTS: OrganizationPage,
    Operation.GET_PRODUCT: ProductIdentity,
    Operation.RENAME_PRODUCT: RenameInput,
    Operation.REGISTER_SYSTEM: ChildRegistration,
    Operation.LIST_SYSTEMS: ProductPage,
    Operation.RENAME_SYSTEM: SystemRename,
    Operation.REGISTER_ENVIRONMENT: ChildRegistration,
    Operation.LIST_ENVIRONMENTS: ProductPage,
    Operation.RENAME_ENVIRONMENT: EnvironmentRename,
    Operation.HISTORY: ProductPage,
}


class OrganizationResponse(Input):
    organization_id: UUID
    key: str
    display_name: str
    revision: int


class ProductResponse(OrganizationResponse):
    product_id: UUID


class SystemResponse(ProductResponse):
    system_id: UUID


class EnvironmentResponse(ProductResponse):
    environment_id: UUID


class HistoryResponse(Input):
    schema_version: Literal[1]
    event_id: UUID
    event_type: str
    organization_id: UUID
    product_id: UUID | None
    entity_id: UUID
    entity_kind: EntityKind
    revision: int
    actor_id: str
    request_id: str
    occurred_at: str
    recorded_at: str
    payload: Annotated[RegisteredPayload | RenamedPayload, Field(discriminator="action")]


class PageResponse[T](Input):
    items: list[T]
    next_cursor: str | None


OUTPUTS: dict[Operation, Any] = {
    Operation.SESSION: SessionProjection,
    Operation.CREATE_ORGANIZATION: OrganizationResponse,
    Operation.LIST_ORGANIZATIONS: PageResponse[OrganizationResponse],
    Operation.REGISTER_PRODUCT: ProductResponse,
    Operation.LIST_PRODUCTS: PageResponse[ProductResponse],
    Operation.GET_PRODUCT: ProductResponse,
    Operation.RENAME_PRODUCT: ProductResponse,
    Operation.REGISTER_SYSTEM: SystemResponse,
    Operation.LIST_SYSTEMS: PageResponse[SystemResponse],
    Operation.RENAME_SYSTEM: SystemResponse,
    Operation.REGISTER_ENVIRONMENT: EnvironmentResponse,
    Operation.LIST_ENVIRONMENTS: PageResponse[EnvironmentResponse],
    Operation.RENAME_ENVIRONMENT: EnvironmentResponse,
    Operation.HISTORY: PageResponse[HistoryResponse],
}


STATUS = {
    ErrorCode.UNAUTHENTICATED: 401,
    ErrorCode.FORBIDDEN: 403,
    ErrorCode.NOT_FOUND: 404,
    ErrorCode.DUPLICATE_KEY: 409,
    ErrorCode.STALE_REVISION: 409,
    ErrorCode.INVALID_INPUT: 422,
    ErrorCode.UNAVAILABLE: 503,
}
MESSAGES = {
    ErrorCode.UNAUTHENTICATED: "Authentication required",
    ErrorCode.FORBIDDEN: "Permission denied",
    ErrorCode.NOT_FOUND: "Resource not found",
    ErrorCode.DUPLICATE_KEY: "Key already registered in this scope",
    ErrorCode.STALE_REVISION: "Revision changed; reload before retrying",
    ErrorCode.INVALID_INPUT: "Input validation failed",
    ErrorCode.UNAVAILABLE: "Service unavailable",
}


def error_body(error: ContractError, request_id: str) -> dict[str, Any]:
    return {
        "error": {
            "code": error.code.value,
            "message": MESSAGES[error.code],
            "details": error.details,
            "request_id": request_id,
        }
    }


def field_pointer(*parts: str | int) -> str:
    return "/" + "/".join(str(p).replace("~", "~0").replace("/", "~1") for p in parts)


def validation_error(error: ValidationError) -> ContractError:
    fields = []
    for item in error.errors(include_input=False, include_context=False, include_url=False):
        code = item["type"]
        reason = InvalidReason.INVALID_FORMAT
        if code in ("missing", "string_too_short"):
            reason = InvalidReason.REQUIRED
        elif code in ("greater_than_equal", "less_than_equal", "string_too_long"):
            reason = InvalidReason.OUT_OF_RANGE
        elif code == "extra_forbidden":
            reason = InvalidReason.UNKNOWN_FIELD
        path = field_pointer(*item["loc"])
        fields.append({"path": path, "reason": reason.value})
    return ContractError(ErrorCode.INVALID_INPUT, {"fields": fields})


def record_body(record: RegistryRecord) -> dict[str, Any]:
    body = {
        "organization_id": str(record.organization_id),
        "key": record.key,
        "display_name": record.display_name,
        "revision": record.revision,
    }
    if record.kind != EntityKind.ORGANIZATION:
        body[f"{record.kind.value}_id"] = str(record.entity_id)
    if record.kind in (EntityKind.SYSTEM, EntityKind.ENVIRONMENT):
        body["product_id"] = str(record.product_id)
    return body


class RegistryTransport:
    def __init__(self, service: RegistryService) -> None:
        self.service = service

    def call(
        self,
        operation: Operation,
        principal: Principal,
        arguments: dict[str, Any],
        request_id: str,
    ) -> dict[str, Any]:
        try:
            command = INPUTS[operation].model_validate_json(json.dumps(arguments))
        except ValidationError as error:
            raise validation_error(error) from None
        args = command.model_dump()
        org = args.get("organization_id")
        if operation not in (
            Operation.SESSION,
            Operation.CREATE_ORGANIZATION,
            Operation.LIST_ORGANIZATIONS,
        ):
            assert isinstance(org, UUID)
        product = args.get("product_id")
        if operation == Operation.SESSION:
            return jsonable_encoder(asdict(self.service.session(principal)))
        if operation == Operation.CREATE_ORGANIZATION:
            return record_body(
                self.service.create_organization(
                    principal,
                    Registration(args["key"], args["display_name"]),
                    request_id,
                )
            )
        if operation == Operation.GET_PRODUCT:
            assert isinstance(org, UUID) and isinstance(product, UUID)
            return record_body(self.service.get_product(principal, org, product))
        if operation == Operation.HISTORY:
            assert isinstance(org, UUID) and isinstance(product, UUID)
            page = self.service.history(principal, org, product, args["limit"], args["cursor"])
            return {
                "items": jsonable_encoder([asdict(item) for item in page.items]),
                "next_cursor": page.next_cursor,
            }
        kind = (
            EntityKind.SYSTEM
            if "system" in operation.value
            else EntityKind.ENVIRONMENT
            if "environment" in operation.value
            else EntityKind.ORGANIZATION
            if operation == Operation.LIST_ORGANIZATIONS
            else EntityKind.PRODUCT
        )
        if operation.value.startswith("register_"):
            assert isinstance(org, UUID)
            return record_body(
                self.service.register(
                    principal,
                    kind,
                    org,
                    product,
                    Registration(args["key"], args["display_name"]),
                    request_id,
                )
            )
        if operation.value.startswith("rename_"):
            assert isinstance(org, UUID)
            identity = args[f"{kind.value}_id"]
            return record_body(
                self.service.rename(
                    principal,
                    kind,
                    org,
                    None if kind == EntityKind.PRODUCT else product,
                    identity,
                    args["display_name"],
                    args["expected_revision"],
                    request_id,
                )
            )
        records = self.service.list_records(
            principal, kind, org, product, args["limit"], args["cursor"]
        )
        return {
            "items": [record_body(item) for item in records.items],
            "next_cursor": records.next_cursor,
        }
