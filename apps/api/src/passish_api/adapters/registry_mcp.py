"""Official MCP SDK Streamable HTTP adapter over the same validated commands."""

import json
from collections.abc import Awaitable, Callable
from functools import partial
from typing import Any

import anyio
import mcp_types as types
from mcp.server.context import ServerRequestContext
from mcp.server.lowlevel import Server
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import TypeAdapter
from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from passish_api.adapters.identity import Settings
from passish_api.adapters.registry_http import request_identity
from passish_api.adapters.registry_wire import (
    INPUTS,
    OUTPUTS,
    STATUS,
    Operation,
    RegistryTransport,
    error_body,
)
from passish_api.application.registration_contract import ContractError
from passish_api.domain.registry import ErrorCode


def create_mcp_app(settings: Settings, transport: RegistryTransport | None) -> Starlette:
    async def list_tools(
        ctx: ServerRequestContext[Any, Request],
        params: types.PaginatedRequestParams | None,
    ) -> types.ListToolsResult:
        return types.ListToolsResult(
            tools=[
                types.Tool(
                    name=operation.value,
                    description=operation.value.replace("_", " "),
                    input_schema=model.model_json_schema(),
                    output_schema=TypeAdapter(OUTPUTS[operation]).json_schema(),
                    annotations=types.ToolAnnotations(
                        read_only_hint=operation.value.startswith(("get_", "list_")),
                        destructive_hint=False,
                        open_world_hint=False,
                    ),
                )
                for operation, model in INPUTS.items()
            ]
        )

    async def call_tool(
        ctx: ServerRequestContext[Any, Request],
        params: types.CallToolRequestParams,
    ) -> types.CallToolResult:
        if ctx.request is None:
            raise RuntimeError("HTTP request context required")
        request_id = request_identity(ctx.request)
        try:
            principal = settings.authenticate(ctx.request.headers.get("authorization"))
            if transport is None:
                raise ContractError(ErrorCode.UNAVAILABLE, {"retryable": False})
            try:
                operation = Operation(params.name)
            except ValueError:
                raise ContractError(
                    ErrorCode.INVALID_INPUT,
                    {"fields": [{"path": "/name", "reason": "invalid_format"}]},
                ) from None
            result = await anyio.to_thread.run_sync(
                partial(transport.call, operation, principal, params.arguments or {}, request_id),
            )
            failed = False
        except ContractError as error:
            result, failed = error_body(error, request_id), True
        return types.CallToolResult(
            structured_content=result,
            content=[types.TextContent(type="text", text=json.dumps(result))],
            is_error=failed,
        )

    server: Server[Any] = Server(
        "passish-registry", on_list_tools=list_tools, on_call_tool=call_tool
    )
    app = server.streamable_http_app(
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(
            allowed_hosts=["127.0.0.1:*", "localhost:*", "[::1]:*", "testserver"],
            allowed_origins=["http://127.0.0.1:*", "http://localhost:*"],
        ),
        max_request_body_size=16384,
    )

    async def authenticate(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if request.url.path != "/mcp":
            return await call_next(request)
        try:
            settings.authenticate(request.headers.get("authorization"))
        except ContractError as error:
            return JSONResponse(
                error_body(error, request_identity(request)),
                status_code=STATUS[error.code],
                headers={"WWW-Authenticate": "Bearer"},
            )
        return await call_next(request)

    app.add_middleware(BaseHTTPMiddleware, dispatch=authenticate)
    return app
