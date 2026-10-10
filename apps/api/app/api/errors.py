"""Exception handlers that turn every failure into the documented error envelope.

The contract is enforced here rather than at each call site, so a new route cannot accidentally
introduce a different failure shape.

Two rules are deliberate:

- Internal details never reach the client. An unhandled exception is logged with its traceback and
  the request identifier, and the response carries only a generic message. The plan's notes for F0-03
  require avoiding exposure of database and queue internals, and a traceback is exactly that.
- The status code still carries the HTTP meaning. The envelope is an addition, not a replacement.
"""

from __future__ import annotations

import logging
from enum import StrEnum

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from app.api.middleware import REQUEST_ID_HEADER, new_request_id
from app.api.schemas import ErrorBody, ErrorDetail, ErrorEnvelope

logger = logging.getLogger(__name__)


class ErrorCode(StrEnum):
    """Stable machine-readable error codes.

    Clients branch on these values. Changing or removing one is a breaking contract change and must be
    versioned, as described in docs/architecture/api-contract.md.
    """

    BAD_REQUEST = "bad_request"
    UNAUTHENTICATED = "unauthenticated"
    FORBIDDEN = "forbidden"
    NOT_FOUND = "not_found"
    GONE = "gone"
    METHOD_NOT_ALLOWED = "method_not_allowed"
    CONFLICT = "conflict"
    PRECONDITION_FAILED = "precondition_failed"
    PAYLOAD_TOO_LARGE = "payload_too_large"
    UNSUPPORTED_MEDIA_TYPE = "unsupported_media_type"
    VALIDATION_ERROR = "validation_error"
    RATE_LIMITED = "rate_limited"
    INTERNAL_ERROR = "internal_error"
    SERVICE_UNAVAILABLE = "service_unavailable"


STATUS_TO_CODE: dict[int, ErrorCode] = {
    400: ErrorCode.BAD_REQUEST,
    401: ErrorCode.UNAUTHENTICATED,
    403: ErrorCode.FORBIDDEN,
    404: ErrorCode.NOT_FOUND,
    405: ErrorCode.METHOD_NOT_ALLOWED,
    410: ErrorCode.GONE,
    409: ErrorCode.CONFLICT,
    412: ErrorCode.PRECONDITION_FAILED,
    413: ErrorCode.PAYLOAD_TOO_LARGE,
    415: ErrorCode.UNSUPPORTED_MEDIA_TYPE,
    422: ErrorCode.VALIDATION_ERROR,
    429: ErrorCode.RATE_LIMITED,
    500: ErrorCode.INTERNAL_ERROR,
    503: ErrorCode.SERVICE_UNAVAILABLE,
}

DEFAULT_MESSAGES: dict[ErrorCode, str] = {
    ErrorCode.BAD_REQUEST: "The request could not be understood.",
    ErrorCode.GONE: "The requested resource is gone and will not come back.",
    ErrorCode.NOT_FOUND: "The requested resource does not exist.",
    ErrorCode.METHOD_NOT_ALLOWED: "The method is not allowed for this resource.",
    ErrorCode.VALIDATION_ERROR: "The request failed validation.",
    ErrorCode.INTERNAL_ERROR: "An unexpected error occurred.",
    ErrorCode.SERVICE_UNAVAILABLE: "The service is temporarily unavailable.",
}


def request_id_of(request: Request) -> str:
    """Return the correlation identifier, generating one when the middleware did not run."""
    return getattr(request.state, "request_id", None) or new_request_id()


def error_response(
    request: Request,
    status_code: int,
    code: ErrorCode,
    message: str,
    details: list[ErrorDetail] | None = None,
) -> JSONResponse:
    """Build a response carrying the documented envelope."""
    envelope = ErrorEnvelope(
        error=ErrorBody(code=str(code), message=message, details=details or []),
        request_id=request_id_of(request),
    )
    return JSONResponse(
        status_code=status_code,
        content=envelope.model_dump(mode="json"),
        headers={REQUEST_ID_HEADER: envelope.request_id},
    )


def _code_for(status_code: int) -> ErrorCode:
    return STATUS_TO_CODE.get(status_code, ErrorCode.INTERNAL_ERROR if status_code >= 500 else ErrorCode.BAD_REQUEST)


async def http_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Handle `HTTPException` raised anywhere in the application.

    Registered against Starlette's class, not FastAPI's. Starlette's router raises its own
    `HTTPException` for a routing 404, and FastAPI's is a subclass: a handler registered on the
    subclass is never found in the base class's MRO, so routing failures would bypass the envelope and
    be returned as plain text. Registering the base class covers both.
    """
    assert isinstance(exc, HTTPException)
    code = _code_for(exc.status_code)
    detail = exc.detail if isinstance(exc.detail, str) else DEFAULT_MESSAGES.get(code, "Request failed.")
    return error_response(request, exc.status_code, code, detail)


async def validation_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Handle request validation failures, reporting each offending field."""
    assert isinstance(exc, RequestValidationError)
    details = [
        ErrorDetail(field=".".join(str(part) for part in error.get("loc", ())) or None, issue=error.get("msg", ""))
        for error in exc.errors()
    ]
    return error_response(
        request, 422, ErrorCode.VALIDATION_ERROR, DEFAULT_MESSAGES[ErrorCode.VALIDATION_ERROR], details
    )


async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Handle anything not otherwise caught, without leaking internals."""
    request_id = request_id_of(request)
    logger.exception("unhandled error", extra={"request_id": request_id, "path": request.url.path})
    return error_response(request, 500, ErrorCode.INTERNAL_ERROR, DEFAULT_MESSAGES[ErrorCode.INTERNAL_ERROR])


def register_error_handlers(app: FastAPI) -> None:
    """Attach the shared handlers to an application."""
    app.add_exception_handler(HTTPException, http_exception_handler)
    app.add_exception_handler(RequestValidationError, validation_exception_handler)
    app.add_exception_handler(Exception, unhandled_exception_handler)
