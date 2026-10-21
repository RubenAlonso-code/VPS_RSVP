"""Request correlation middleware.

Every request carries a correlation identifier: supplied by the caller when it is well formed, and
generated otherwise. It is echoed in the response header and embedded in every error envelope, so a
reported failure can be located in the logs without guessing. F9-02 (ADR 0048 D3): each completed
request also emits one structured `request_completed` event carrying the same id, so a trace is a
matter of filtering by identifier.
"""

from __future__ import annotations

import re
import time
from uuid import uuid4

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from app.adapters.observability.metrics import STATUS_CLASS_COUNTERS
from app.adapters.observability.structured import StructuredLogger

REQUEST_ID_HEADER = "X-Request-ID"

_EVENTS = StructuredLogger()

# Accepted inbound identifiers are restricted to a conservative character set and a bounded length.
# A caller-supplied value ends up in log lines and response headers, so it is treated as untrusted
# input rather than trusted metadata.
SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")


def new_request_id() -> str:
    """Return a fresh correlation identifier."""
    return uuid4().hex


def resolve_request_id(candidate: str | None) -> str:
    """Return the caller's identifier when it is safe, and a fresh one otherwise."""
    if candidate and SAFE_REQUEST_ID.match(candidate):
        return candidate
    return new_request_id()


class RequestIdMiddleware(BaseHTTPMiddleware):
    """Attach a correlation identifier to the request state and to the response headers."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        request_id = resolve_request_id(request.headers.get(REQUEST_ID_HEADER))
        request.state.request_id = request_id
        started = time.perf_counter()
        response = await call_next(request)
        _EVENTS.event(
            "request_completed",
            request_id=request_id,
            status=response.status_code,
            duration_ms=round((time.perf_counter() - started) * 1000),
        )
        registry = getattr(request.app.state, "metrics", None)
        if registry is not None:
            status_class = f"requests_{response.status_code // 100}xx"
            # Only terminal classes are counted; informational and redirect statuses stay out of
            # the counter vocabulary rather than being force-fitted into it.
            if status_class in STATUS_CLASS_COUNTERS:
                registry.increment(status_class)
            if response.status_code == 429:
                registry.increment("rate_limited_total")
        response.headers[REQUEST_ID_HEADER] = request_id
        return response
