"""Authentication and session endpoints.

These are the first versioned product routes, and they are the only `/api/v1` routes allowed to be
public: registration and login are how a caller obtains the credentials every other route demands. The
route-boundary test holds the allowlist of exactly these two.

Non-enumeration is inherited from the use cases, not re-implemented here: unknown account, wrong
password, suspended account, and a malformed address all raise the same domain error and map to the
same 401 envelope. Registration is the one known exception, recorded in `AccountAlreadyExists`: it
reveals whether an address is taken, and closing that requires an email-verification flow this package
does not have.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from app.adapters.rate_limit import login_rate_guard
from app.api.errors import request_id_of
from app.api.schemas import (
    AccountCreated,
    LoginRequest,
    MeResponse,
    RegisterRequest,
    SessionStarted,
)
from app.api.security import (
    ActorDep,
    IdentityServiceDep,
    WriterDep,
    clear_session_cookies,
    issue_session_cookies,
)
from app.domain.errors import AccountAlreadyExists, AuthenticationFailed, InvalidValue
from app.domain.identity import Session

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


@router.post(
    "/register",
    status_code=status.HTTP_201_CREATED,
    response_model=AccountCreated,
    summary="Register an account and create its tenant",
    description=(
        "Creates a tenant and its first user, who owns it. The first user always receives the `owner` "
        "role. This endpoint is public: it is how credentials are obtained."
    ),
)
def register(
    payload: RegisterRequest,
    request: Request,
    identity: IdentityServiceDep,
) -> AccountCreated:
    """Create the account, or fail with a field-level validation error."""
    try:
        registered = identity.register(
            email=payload.email,
            display_name=payload.display_name,
            password=payload.password,
            tenant_slug=payload.tenant_slug,
            request_id=request_id_of(request),
        )
    except AccountAlreadyExists:
        # Known, documented gap: registration enumerates addresses. See app/domain/errors.py.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account or tenant with these details already exists.",
        ) from None
    except InvalidValue as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from None
    return AccountCreated(
        tenant_id=registered.tenant.id,
        tenant_slug=registered.tenant.slug,
        user_id=registered.user.id,
        email=registered.user.email,
        display_name=registered.user.display_name,
    )


@router.post(
    "/login",
    response_model=SessionStarted,
    summary="Start a session",
    description=(
        "Verifies credentials and starts a session. The session identifier is set in an `HttpOnly` "
        "cookie together with a CSRF token; the body reports only session metadata. Every failure — "
        "unknown account, wrong password, suspended account, malformed address — returns the same 401."
    ),
)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    identity: IdentityServiceDep,
    _: None = Depends(login_rate_guard),
) -> SessionStarted:
    """Authenticate, set the session cookies, and report the session metadata."""
    try:
        session: Session = identity.authenticate(
            email=payload.email,
            password=payload.password,
            request_id=request_id_of(request),
        )
    except AuthenticationFailed:
        registry = getattr(request.app.state, "metrics", None)
        if registry is not None:
            registry.increment("auth_failure_total")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication failed.",
        ) from None
    registry = getattr(request.app.state, "metrics", None)
    if registry is not None:
        registry.increment("auth_success_total")
    if session.token is None:
        # A session rehydrated from storage cannot issue cookies: a wiring bug, not a client error.
        # Letting it surface unhandled keeps it out of the error envelope and loud in the logs.
        raise RuntimeError("session has no token; it was not issued by authenticate()")
    issue_session_cookies(response, session.token)
    return SessionStarted(
        user_id=session.user_id,
        tenant_id=session.tenant_id,
        consent_version=session.consent_version,
        expires_at=session.expires_at.isoformat(),
    )


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Revoke the presented session",
    description=(
        "Revokes the session that authenticated the request and clears its cookies. Revoking an "
        "unknown or already-revoked session returns the same success: the caller cannot learn whether "
        "the identifier was live."
    ),
)
def logout(
    request: Request,
    response: Response,
    identity: IdentityServiceDep,
    context: WriterDep,
) -> None:
    """Revoke the session and expire both cookies."""
    identity.revoke_session(session_id=context.session_id, request_id=request_id_of(request))
    clear_session_cookies(response)


@router.get(
    "/me",
    response_model=MeResponse,
    summary="Describe the authenticated actor",
    description="Resolves the presented session into the actor it belongs to.",
)
def me(context: ActorDep) -> MeResponse:
    """Return the actor behind the presented session."""
    return MeResponse(
        user_id=context.actor.user_id,
        tenant_id=context.actor.tenant_id,
        role=str(context.actor.role),
        email=context.actor.email or "",
        display_name=context.actor.display_name or "",
        tenant_slug=context.actor.tenant_slug or "",
    )
