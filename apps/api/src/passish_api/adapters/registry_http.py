"""REST translation only; authorization and transactions remain application use cases."""

import json
import re
from collections.abc import Awaitable, Callable
from functools import partial
from typing import Any
from uuid import uuid4

import anyio
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from passish_api.adapters.identity import Settings
from passish_api.adapters.registry_wire import (
    INPUTS,
    OUTPUTS,
    STATUS,
    Operation,
    RegistryTransport,
    error_body,
    field_pointer,
)
from passish_api.application.registration_contract import ContractError
from passish_api.application.registry import invalid
from passish_api.domain.registry import ErrorCode

ORG = "/organizations/{organization_id}"
PRODUCTS = ORG + "/products"
PRODUCT = PRODUCTS + "/{product_id}"
ROUTES = [
    ("GET", "/session", Operation.SESSION),
    ("POST", "/organizations", Operation.CREATE_ORGANIZATION),
    ("GET", "/organizations", Operation.LIST_ORGANIZATIONS),
    ("POST", PRODUCTS, Operation.REGISTER_PRODUCT),
    ("GET", PRODUCTS, Operation.LIST_PRODUCTS),
    ("GET", PRODUCT, Operation.GET_PRODUCT),
    ("PATCH", PRODUCT, Operation.RENAME_PRODUCT),
    ("POST", PRODUCT + "/systems", Operation.REGISTER_SYSTEM),
    ("GET", PRODUCT + "/systems", Operation.LIST_SYSTEMS),
    ("PATCH", PRODUCT + "/systems/{system_id}", Operation.RENAME_SYSTEM),
    ("POST", PRODUCT + "/environments", Operation.REGISTER_ENVIRONMENT),
    ("GET", PRODUCT + "/environments", Operation.LIST_ENVIRONMENTS),
    ("PATCH", PRODUCT + "/environments/{environment_id}", Operation.RENAME_ENVIRONMENT),
    ("GET", PRODUCT + "/history", Operation.HISTORY),
]


def request_identity(request: Request) -> str:
    value = request.headers.get("x-request-id", "")
    return value if re.fullmatch(r"[A-Za-z0-9._-]{1,120}", value) else str(uuid4())


def endpoint(
    operation: Operation,
    settings: Settings,
    transport: RegistryTransport | None,
) -> Callable[[Request], Awaitable[JSONResponse]]:
    async def handle(request: Request) -> JSONResponse:
        request_id = request_identity(request)
        try:
            principal = settings.authenticate(request.headers.get("authorization"))
            if transport is None:
                raise ContractError(ErrorCode.UNAVAILABLE, {"retryable": False})
            arguments: dict[str, Any] = {}
            if request.method in ("POST", "PATCH"):
                try:
                    # Bound payloads before decoding; local metadata commands need <16 KiB.
                    body = bytearray()
                    async for chunk in request.stream():
                        body.extend(chunk)
                        if len(body) > 16384:
                            raise invalid("/", "out_of_range")
                    payload = json.loads(body)
                except (json.JSONDecodeError, UnicodeDecodeError):
                    raise invalid("/") from None
                if not isinstance(payload, dict):
                    raise invalid("/")
                arguments.update(payload)
            for key, value in request.query_params.multi_items():
                if request.method != "GET" or key not in ("limit", "cursor"):
                    raise invalid(field_pointer(key), "unknown_field")
                if key in arguments:
                    raise invalid(field_pointer(key))
                if key == "limit":
                    if not re.fullmatch(r"-?[0-9]+", value):
                        raise invalid("/limit")
                    try:
                        arguments[key] = int(value)
                    except ValueError:
                        raise invalid("/limit", "out_of_range") from None
                else:
                    arguments[key] = value
            for key, value in request.path_params.items():
                if key in arguments:
                    raise invalid(field_pointer(key), "unknown_field")
                arguments[key] = value
            result = await anyio.to_thread.run_sync(
                partial(transport.call, operation, principal, arguments, request_id),
            )
            return JSONResponse(
                result,
                status_code=201 if request.method == "POST" else 200,
                headers={"X-Request-ID": request_id},
            )
        except ContractError as error:
            headers = {"X-Request-ID": request_id}
            if error.code == ErrorCode.UNAUTHENTICATED:
                headers["WWW-Authenticate"] = "Bearer"
            return JSONResponse(
                error_body(error, request_id), status_code=STATUS[error.code], headers=headers
            )

    return handle


def create_registry_router(settings: Settings, transport: RegistryTransport | None) -> APIRouter:
    router = APIRouter(prefix="/api/v1")
    for method, path, operation in ROUTES:
        schema = INPUTS[operation].model_json_schema()
        properties = dict(schema.get("properties", {}))
        required = list(schema.get("required", []))
        parameters = []
        for key in re.findall(r"\{([^}]+)\}", path):
            parameters.append(
                {"name": key, "in": "path", "required": True, "schema": properties.pop(key)}
            )
            if key in required:
                required.remove(key)
        extra: dict[str, Any] = {"parameters": parameters, "security": [{"LocalBearer": []}]}
        if method in ("POST", "PATCH"):
            body_schema = {**schema, "properties": properties, "required": required}
            extra["requestBody"] = {
                "required": True,
                "content": {"application/json": {"schema": body_schema}},
            }
        else:
            parameters.extend(
                {"name": key, "in": "query", "required": key in required, "schema": value}
                for key, value in properties.items()
            )
        router.add_api_route(
            path,
            endpoint(operation, settings, transport),
            methods=[method],
            operation_id=operation.value,
            openapi_extra=extra,
            response_model=OUTPUTS[operation],
            status_code=201 if method == "POST" else 200,
        )
    return router
