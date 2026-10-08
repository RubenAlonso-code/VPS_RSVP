"""Request correlation middleware.

Every request carries a correlation identifier: supplied by the caller when it is well formed, and
generated otherwise. It is echoed in the response header and embedded in every error envelope, so a
reported failure can be located in the logs without guessing.
"""

from __future__ import annotations

import re
from uuid import uuid4

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

REQUEST_ID_HEADER = "X-Request-ID"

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
        response = await call_next(request)
        response.headers[REQUEST_ID_HEADER] = request_id
        return response
