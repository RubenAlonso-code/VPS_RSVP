"""In-process rate limiting (F9-01, ADR 0046 D1/D2).

A deterministic sliding-window limiter backs two surfaces: the login endpoint (strict window,
keyed on both client and credential so rotating IPs still exhaust the per-email window) and the
API surface (generous window keyed on the session identity when present, else the client).
Exceeding a limit answers the standard 429 envelope — no new failure vocabulary. The store is
in-memory (single-process scope); a shared store for horizontal scale is an operator pending.
"""

from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from fastapi import Depends, HTTPException, Request, status

from app.api.schemas import LoginRequest
from app.api.security import SESSION_COOKIE_NAME

_HEALTH_PREFIX = "/api/healthz"
_LOGIN_PATH = "/api/v1/auth/login"


class RateLimiter:
    """Sliding-window limiter keyed by `key`; the clock is injected for deterministic tests."""

    def __init__(self, limit: int, window_seconds: float) -> None:
        self._limit = limit
        self._window = timedelta(seconds=window_seconds)
        self._hits: dict[str, deque[datetime]] = {}

    def allow(self, key: str, now: datetime) -> bool:
        """Consume one slot for `key` at `now`; False once the window holds `limit` hits."""
        hits = self._hits.setdefault(key, deque())
        cutoff = now - self._window
        while hits and hits[0] <= cutoff:
            hits.popleft()
        if len(hits) >= self._limit:
            return False
        hits.append(now)
        return True


def client_key_of(request: Request) -> str:
    """The first forwarded hop when a proxy supplied one, else the direct peer."""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    if request.client is not None and request.client.host:
        return request.client.host
    return "unknown"


@dataclass(frozen=True)
class RateLimiters:
    """The three windows an application runs with; `None` state means limiting is disabled."""

    login_client: RateLimiter
    login_email: RateLimiter
    api: RateLimiter


def _deny() -> HTTPException:
    return HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Rate limit exceeded.")


def _limiters_of(request: Request) -> RateLimiters | None:
    return getattr(request.app.state, "rate_limiters", None)


def api_rate_guard(request: Request) -> None:
    """Global API window: identity key when a session cookie is present, client key otherwise."""
    limiters = _limiters_of(request)
    if limiters is None:
        return
    path = request.url.path
    if path.startswith(_HEALTH_PREFIX) or path == _LOGIN_PATH:
        return
    identity = request.cookies.get(SESSION_COOKIE_NAME)
    key = f"api:{identity}" if identity else f"api:{client_key_of(request)}"
    if not limiters.api.allow(key, datetime.now(UTC)):
        raise _deny()


def login_rate_guard(request: Request, payload: LoginRequest) -> None:
    """Login windows on both the client and the credential (ADR 0046 D2)."""
    limiters = _limiters_of(request)
    if limiters is None:
        return
    now = datetime.now(UTC)
    if not limiters.login_client.allow(f"login:{client_key_of(request)}", now):
        raise _deny()
    if not limiters.login_email.allow(f"login-email:{payload.email}", now):
        raise _deny()


def api_rate_guard_dependency() -> dict[str, object]:
    """The FastAPI(dependencies=[...]) binding for the global window."""
    return Depends(api_rate_guard)
