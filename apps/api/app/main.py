"""HTTP transport for the RSVP API.

F0-02 placeholder: the only route is the liveness probe. Domain routes arrive with Phase 1A.

The API serves its paths under /api, matching the documented API_BASE_URL
(`http://localhost:8080/api`) and the documented resource paths (`/api/v1/documents/...`). The
reverse proxy forwards that prefix without stripping it.
"""

from __future__ import annotations

from fastapi import FastAPI

from app.settings.config import get_settings

settings = get_settings()

app = FastAPI(
    title="RSVP API",
    description="Adaptive RSVP Learning Platform — API",
    version="0.0.0",
)


@app.get("/api/healthz", tags=["health"])
def healthz() -> dict[str, str]:
    """Liveness probe.

    This reports only that the process is serving requests. Dependency readiness is expressed by
    per-service Compose health checks and `depends_on` conditions, not by this endpoint, so that a
    degraded database cannot make the API container look dead and be restarted.
    """
    return {
        "status": "ok",
        "service": "api",
        "version": app.version,
        "app_env": settings.app_env,
        "model_mode": settings.model_mode,
    }
