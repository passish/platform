"""HTTP transport translates application DTOs; no domain decisions live here."""

from fastapi import APIRouter
from pydantic import BaseModel

from passish_api.application.health import get_health

router = APIRouter()


class HealthResponse(BaseModel):
    status: str


@router.get("/healthz", response_model=HealthResponse, operation_id="getHealth")
def health() -> HealthResponse:
    return HealthResponse(status=get_health().status)
