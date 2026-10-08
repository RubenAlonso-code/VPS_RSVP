"""Actor resolution, session cookies, and CSRF protection for the HTTP transport.

This module is the single place where an HTTP request becomes an authenticated actor. Every versioned
route takes its actor from here, and the route-boundary test (`tests/test_authorization_boundary.py`)
fails the suite when a route forgets to.

Three guarantees are enforced structurally, not by convention:

- One failure shape for authentication. Every reason a session may fail to resolve is mapped to the
  same 401 envelope, so the response cannot reveal whether the session was absent, unknown, expired,
  or revoked.
- One failure shape for authorization. Domain denials (`AuthorizationDenied`) map to the same 403
  envelope. The real reason goes to the audit log by way of the use cases, never to a response.
- Cookie sessions cannot opt out of CSRF. `csrf_protect` is the dependency that state-changing routes
  receive, and it checks the double-submit token only when the request was authenticated by cookie:
  a bearer token cannot be attached by the browser without the page's cooperation, so it needs no CSRF
  defence. The boundary test asserts that every unsafe versioned route carries `csrf_protect`, so a
  future endpoint cannot "accidentally" take only the actor dependency.
"""

from __future__ import annotations

import hmac
import secrets
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException, Request, Response

from app.api.errors import request_id_of
from app.application.identity import IdentityService
from app.domain.authorization import Actor
from app.domain.errors import AuthenticationFailed
from app.settings.config import get_settings

SESSION_COOKIE_NAME = "rsvp_session"
CSRF_COOKIE_NAME = "rsvp_csrf"
CSRF_HEADER_NAME = "X-CSRF-Token"

# Methods that must not have side effects. A request with any other method, authenticated by cookie,
# has to present the CSRF token.
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

_UNAUTHENTICATED_MESSAGE = "Authentication is required and no valid session was presented."
_CSRF_MESSAGE = "A valid CSRF token is required for this request."


@dataclass(frozen=True, slots=True)
class AuthenticatedRequest:
    """The security context a handler receives.

    Carries the resolved actor, the identifier of the session that resolved it, and how the session was
    presented — the last one matters only to CSRF policy, and exposing it keeps that policy inspectable.
    """

    actor: Actor
    session_id: str
    via: str

    @property
    def via_cookie(self) -> bool:
        """Whether the request was authenticated by the session cookie."""
        return self.via == "cookie"

    @property
    def tenant_id(self) -> str:
        """The tenant context the handler must operate within."""
        return self.actor.tenant_id


def get_identity_service(request: Request) -> IdentityService:
    """Return the process-wide identity service installed on the application state."""
    service = getattr(request.app.state, "identity_service", None)
    if service is None:
        # A missing service is a wiring mistake, not a client error. Letting it surface as an unhandled
        # exception keeps it out of every error envelope and makes it loud in the logs.
        raise RuntimeError("no identity service was installed on the application state")
    return service


def _extract_session_id(request: Request) -> str:
    """Return the presented session identifier: a bearer token, or the session cookie."""
    header = request.headers.get("authorization")
    if header:
        scheme, _, token = header.partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            # A malformed credential is an authentication failure like any other. Reporting it as a
            # different error would tell a caller something about what the server expected.
            raise AuthenticationFailed()
        return token.strip()
    return request.cookies.get(SESSION_COOKIE_NAME) or ""


IdentityServiceDep = Annotated[IdentityService, Depends(get_identity_service)]

# Dependencies versioned routes take. `ActorDep` for reads and `WriterDep` for anything that may
# change state: the names are the policy, and the boundary test enforces which routes take which.


def require_actor(
    request: Request,
    identity: IdentityServiceDep,
) -> AuthenticatedRequest:
    """Resolve the request into an authenticated actor, or fail with one 401 shape.

    This is the dependency versioned routes take directly for reads. Writes take `csrf_protect`, which
    resolves the actor the same way and then applies the CSRF policy.
    """
    try:
        session_id = _extract_session_id(request)
        actor = identity.resolve_actor(session_id=session_id, request_id=request_id_of(request))
    except AuthenticationFailed:
        raise HTTPException(status_code=401, detail=_UNAUTHENTICATED_MESSAGE) from None
    via = "bearer" if request.headers.get("authorization") else "cookie"
    return AuthenticatedRequest(actor=actor, session_id=session_id, via=via)


def csrf_protect(
    request: Request,
    context: Annotated[AuthenticatedRequest, Depends(require_actor)],
) -> AuthenticatedRequest:
    """Require the double-submit CSRF token from cookie-authenticated unsafe requests.

    The token is compared with `hmac.compare_digest`, so a mismatch cannot be probed byte by byte.
    A bearer-authenticated request passes through: the browser cannot attach a bearer header to a
    cross-site form post, which is the attack CSRF defence exists for.
    """
    if context.via_cookie and request.method not in SAFE_METHODS:
        header_token = request.headers.get(CSRF_HEADER_NAME)
        cookie_token = request.cookies.get(CSRF_COOKIE_NAME)
        if (
            not header_token
            or not cookie_token
            or not hmac.compare_digest(header_token.encode("utf-8"), cookie_token.encode("utf-8"))
        ):
            raise HTTPException(status_code=403, detail=_CSRF_MESSAGE)
    return context


WriterDep = Annotated[AuthenticatedRequest, Depends(csrf_protect)]


def issue_session_cookies(response: Response, session_id: str) -> None:
    """Set the session cookie and its matching CSRF token on a login response.

    The session cookie is `HttpOnly` so page scripts cannot read it; the CSRF cookie is deliberately
    readable because the page has to echo it back in a header. Both are `SameSite=Lax`. `Secure` follows
    the `session_cookie_secure` setting, which is disabled by default so that local plain-HTTP
    development and the test client work, and must be enabled for any deployment.
    """
    secure = get_settings().session_cookie_secure
    response.set_cookie(
        SESSION_COOKIE_NAME,
        session_id,
        max_age=None,
        httponly=True,
        samesite="lax",
        secure=secure,
        path="/",
    )
    response.set_cookie(
        CSRF_COOKIE_NAME,
        secrets.token_urlsafe(32),
        max_age=None,
        httponly=False,
        samesite="lax",
        secure=secure,
        path="/",
    )


ActorDep = Annotated[AuthenticatedRequest, Depends(require_actor)]


def clear_session_cookies(response: Response) -> None:
    """Expire both cookies, for a logout response."""
    response.delete_cookie(SESSION_COOKIE_NAME, path="/")
    response.delete_cookie(CSRF_COOKIE_NAME, path="/")
