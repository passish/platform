"""Composition root. Wire adapters and application ports here."""

from fastapi import FastAPI

from passish_api.adapters.http import router


def create_app() -> FastAPI:
    app = FastAPI(title="Passish", version="0.0.0")
    app.include_router(router)
    return app


app = create_app()
