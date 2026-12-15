"""REST translation of mission operations; the same transport call serves MCP (#47)."""

import json
import re
from collections.abc import Awaitable, Callable
from functools import partial
from typing import Any

import anyio
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from passish_api.adapters.identity import Settings
from passish_api.adapters.mission_wire import (
    INPUTS,
    STATUS,
    ErrorKind,
    MissionOperation,
    MissionTransport,
    WireError,
    error_body,
    translate,
)
from passish_api.adapters.registry_http import request_identity
from passish_api.adapters.registry_wire import field_pointer
from passish_api.application.registration_contract import ContractError
from passish_api.domain.registry import ErrorCode, InvalidReason

PRODUCT = "/organizations/{organization_id}/products/{product_id}"
MISSION = PRODUCT + "/missions/{mission_id}"
POLICY = PRODUCT + "/policies/{policy_id}"
ROUTES: list[tuple[str, str, MissionOperation, int]] = [
    ("POST", PRODUCT + "/mission-previews", MissionOperation.PREVIEW, 200),
    ("POST", PRODUCT + "/missions", MissionOperation.CREATE, 201),
    ("GET", PRODUCT + "/missions", MissionOperation.LIST, 200),
    ("GET", PRODUCT + "/mission-queue", MissionOperation.QUEUE, 200),
    ("GET", MISSION, MissionOperation.GET, 200),
    ("GET", MISSION + "/history", MissionOperation.HISTORY, 200),
    ("GET", MISSION + "/activity", MissionOperation.ACTIVITY, 200),
    ("POST", MISSION + "/pause", MissionOperation.PAUSE, 200),
    ("POST", MISSION + "/resume", MissionOperation.RESUME, 200),
    ("POST", MISSION + "/cancel", MissionOperation.CANCEL, 200),
    ("POST", MISSION + "/approve", MissionOperation.APPROVE, 200),
    ("POST", MISSION + "/deny", MissionOperation.DENY, 200),
    ("POST", MISSION + "/reconcile", MissionOperation.RECONCILE, 200),
    ("GET", PRODUCT + "/policies", MissionOperation.LIST_POLICIES, 200),
    ("GET", POLICY, MissionOperation.GET_POLICY, 200),
    ("PUT", POLICY, MissionOperation.PUT_POLICY, 200),
    ("POST", POLICY + "/status", MissionOperation.SET_POLICY_STATUS, 200),
    ("GET", PRODUCT + "/operations", MissionOperation.STATUS, 200),
]
MAX_BODY = 65536  # Work and policy documents stay well below this bound.
INTEGER_QUERY = frozenset({"limit", "after", "after_revision"})
LIST_QUERY = frozenset({"state"})


def _invalid(path: str, reason: InvalidReason) -> WireError:
    return WireError(ErrorKind.INVALID_INPUT, {"fields": [{"path": path, "reason": reason.value}]})


async def _body(request: Request) -> dict[str, Any]:
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_BODY:
            raise _invalid("/", InvalidReason.OUT_OF_RANGE)
    try:
        payload = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise _invalid("/", InvalidReason.INVALID_FORMAT) from None
    if not isinstance(payload, dict):
        raise _invalid("/", InvalidReason.INVALID_FORMAT)
    return payload


def _query(request: Request, operation: MissionOperation) -> dict[str, Any]:
    fields = INPUTS[operation].model_fields
    arguments: dict[str, Any] = {}
    for key, value in request.query_params.multi_items():
        if key not in fields or key in request.path_params:
            raise _invalid(field_pointer(key), InvalidReason.UNKNOWN_FIELD)
        if key in LIST_QUERY:
            arguments.setdefault(key, []).append(value)
            continue
        if key in arguments:
            raise _invalid(field_pointer(key), InvalidReason.INVALID_FORMAT)
        if key in INTEGER_QUERY:
            if not re.fullmatch(r"-?[0-9]{1,18}", value):
                raise _invalid(field_pointer(key), InvalidReason.INVALID_FORMAT)
            arguments[key] = int(value)
        else:
            arguments[key] = value
    return arguments


def endpoint(
    operation: MissionOperation,
    status_code: int,
    settings: Settings,
    transport: MissionTransport | None,
) -> Callable[[Request], Awaitable[JSONResponse]]:
    async def handle(request: Request) -> JSONResponse:
        request_id = request_identity(request)
        headers = {"X-Request-ID": request_id}
        try:
            try:
                principal = settings.authenticate(request.headers.get("authorization"))
                if transport is None:
                    raise ContractError(ErrorCode.UNAVAILABLE, {"retryable": False})
            except ContractError as error:
                wire = translate(error)
                assert wire is not None
                raise wire from None
            if request.method == "GET":
                arguments = _query(request, operation)
            else:
                if request.query_params:
                    key = next(iter(request.query_params))
                    raise _invalid(field_pointer(key), InvalidReason.UNKNOWN_FIELD)
                arguments = await _body(request)
            for key, value in request.path_params.items():
                if key in arguments:
                    raise _invalid(field_pointer(key), InvalidReason.UNKNOWN_FIELD)
                arguments[key] = value
            result = await anyio.to_thread.run_sync(
                partial(transport.call, operation, principal, arguments, request_id)
            )
            return JSONResponse(result, status_code=status_code, headers=headers)
        except WireError as error:
            if error.kind is ErrorKind.UNAUTHENTICATED:
                headers["WWW-Authenticate"] = "Bearer"
            return JSONResponse(
                error_body(error, request_id), status_code=STATUS[error.kind], headers=headers
            )

    return handle


def create_mission_router(settings: Settings, transport: MissionTransport | None) -> APIRouter:
    router = APIRouter(prefix="/api/v1")
    for method, path, operation, status_code in ROUTES:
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
        if method == "GET":
            parameters.extend(
                {"name": key, "in": "query", "required": key in required, "schema": value}
                for key, value in properties.items()
            )
        else:
            body = {**schema, "properties": properties, "required": required}
            extra["requestBody"] = {
                "required": True,
                "content": {"application/json": {"schema": body}},
            }
        router.add_api_route(
            path,
            endpoint(operation, status_code, settings, transport),
            methods=[method],
            operation_id=operation.value,
            openapi_extra=extra,
            status_code=status_code,
            tags=["missions"],
        )
    return router
