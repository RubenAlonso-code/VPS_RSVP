"""HTTP transport entry point.

The application is assembled from small pieces so that the contract workflow has one obvious place to
read: schemas in `schemas.py`, failure shape in `errors.py`, correlation in `middleware.py`, and
deterministic schema generation in `openapi.py`.

The API serves its paths under `/api`, matching the documented `API_BASE_URL`
(`http://localhost:8080/api`) and the documented resource paths (`/api/v1/...`). The reverse proxy
forwards that prefix without stripping it.

`/api/healthz` is deliberately not under `/api/v1`: it is an operational endpoint, not a versioned
product resource. The versioned routes (`/api/v1/...`) start with the authentication endpoints of
F1-01; every one of them resolves its actor through `app.api.security`, which the route-boundary test
enforces.
"""

from __future__ import annotations

from fastapi import FastAPI

from app.adapters.runtime import build_identity_service
from app.api.auth import router as auth_router
from app.api.errors import register_error_handlers
from app.api.health import router as health_router
from app.api.middleware import RequestIdMiddleware
from app.api.openapi import build_openapi_schema
from app.api.schemas import ErrorEnvelope
from app.application.identity import IdentityService
from app.settings.config import get_settings

ERROR_ENVELOPE_DESCRIPTION = (
    "Error envelope. Every failure returns this shape, whatever the status code, and it always "
    "carries the request identifier."
)


def create_app(identity_service: IdentityService | None = None) -> FastAPI:
    """Build the API application.

    `identity_service` is injectable so that tests can supply one wired to a movable clock and a
    recording audit log; the default composition is in-memory and its sessions do not survive a
    process restart, which is documented and is F1-02's job to replace.
    """
    settings = get_settings()

    app = FastAPI(
        title="RSVP API",
        description="Adaptive RSVP Learning Platform — API",
        version=settings.api_contract_version,
        # Declared on the application so that the envelope is part of the generated contract for every
        # operation, and so the schema it references is present in components.
        responses={"default": {"model": ErrorEnvelope, "description": ERROR_ENVELOPE_DESCRIPTION}},
    )

    app.add_middleware(RequestIdMiddleware)
    register_error_handlers(app)
    app.include_router(health_router)
    app.include_router(auth_router)
    # Durable when DATABASE_URL is set (Compose always sets it); in-memory otherwise, so unit tests
    # and offline development need no database. See app/adapters/runtime.py and ADR 0011.
    app.state.identity_service = identity_service or build_identity_service(database_url=settings.database_url)

    app.openapi = lambda: build_openapi_schema(app)  # type: ignore[method-assign]

    return app


app = create_app()
