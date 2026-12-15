"""Composition root. Wire adapters and application ports here."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import anyio
from fastapi import FastAPI
from fastapi.responses import JSONResponse

from passish_api.adapters.http import router
from passish_api.adapters.identity import Settings
from passish_api.adapters.mission_http import create_mission_router
from passish_api.adapters.mission_views_postgres import PostgresMissionApiStore
from passish_api.adapters.mission_wire import MissionTransport
from passish_api.adapters.postgres import PostgresStore
from passish_api.adapters.registry_http import create_registry_router
from passish_api.adapters.registry_mcp import create_mcp_app
from passish_api.adapters.registry_wire import RegistryTransport
from passish_api.application.admission import wire
from passish_api.application.mission_api import MissionApi
from passish_api.application.registry import RegistryService, RegistryStore


def create_app(
    settings: Settings | None = None,
    store: RegistryStore | None = None,
    missions: MissionApi | None = None,
) -> FastAPI:
    """Compose transports. Without an injected ``missions``, reconciliation has no
    configured target and fails closed; no production target is wired here."""

    settings = settings if settings is not None else Settings.from_environment()
    if store is None and settings.database_url is not None:
        store = PostgresStore(settings.database_url)
    if missions is None and settings.database_url is not None:
        views = PostgresMissionApiStore(settings.database_url)
        missions = MissionApi(wire(views), views, recovery=None)
    transport = RegistryTransport(RegistryService(store)) if store else None
    mission_transport = MissionTransport(missions) if missions else None
    mcp_app = create_mcp_app(settings, transport, mission_transport)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        async with mcp_app.router.lifespan_context(mcp_app):
            yield

    app = FastAPI(title="Passish", version="0.1.0", lifespan=lifespan)
    app.include_router(router)
    app.include_router(create_registry_router(settings, transport))
    app.include_router(create_mission_router(settings, mission_transport))

    @app.get("/readyz", operation_id="getReadiness")
    async def ready() -> JSONResponse:
        available = await anyio.to_thread.run_sync(store.ready) if store else False
        return JSONResponse(
            {"status": "ready" if available else "not_ready"}, status_code=200 if available else 503
        )

    app.mount("/", mcp_app)
    schema = app.openapi()
    schema.setdefault("components", {}).setdefault("securitySchemes", {})["LocalBearer"] = {
        "type": "http",
        "scheme": "bearer",
        "description": "Explicit disposable local identity only",
    }
    return app


app = create_app()
