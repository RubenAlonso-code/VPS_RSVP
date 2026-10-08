"""Health transport."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.schemas import HealthStatus
from app.settings.config import get_settings

router = APIRouter(tags=["health"])


@router.get(
    "/api/healthz",
    response_model=HealthStatus,
    summary="Liveness probe",
    description=(
        "Reports that the process is serving requests. Dependency readiness is expressed through "
        "Compose health checks and `depends_on` conditions, not by this endpoint."
    ),
)
def healthz() -> HealthStatus:
    """Return the liveness payload."""
    settings = get_settings()
    return HealthStatus(
        status="ok",
        service="api",
        version=settings.api_contract_version,
        app_env=settings.app_env,
        model_mode=settings.model_mode,
    )
