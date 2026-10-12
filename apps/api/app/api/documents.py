"""Document ingestion endpoints: request the pipeline, read its state.

Transport for the ingestion use cases (`app.application.ingestion`), adding no policy of its own:
ownership, tenant isolation, content-type and size policy are enforced by the service, and this
module only translates the domain's failures into the documented error envelope — the same one-place
translation discipline the uploads endpoints use, with the same fixed 403 for every denial.

Routes mutate state through `WriterDep` (actor resolution plus the cookie-CSRF guard) and read
through `ActorDep`, so the route-boundary test needs no ingestion-specific knowledge.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field

from app.api.errors import request_id_of
from app.api.schemas import DocumentProcessingResponse, IngestionRequested
from app.api.security import ActorDep, WriterDep
from app.application.ingestion import IngestionService
from app.domain.errors import AuthorizationDenied, InvalidValue

router = APIRouter(tags=["documents"])

_FORBIDDEN_DETAIL = "You do not have access to this resource."


class IngestionRequest(BaseModel):
    """Optional body for an ingestion request; an empty body requests ingestion with defaults."""

    model_config = ConfigDict(extra="forbid")

    charset_override: str | None = Field(
        default=None,
        description=(
            "Declare the original's charset for the decode ladder (utf-8, utf-16, latin-1, cp1252). "
            "Use it to correct a failed or fallback decode; omit it to use the ladder's defaults."
        ),
    )


@contextmanager
def _domain_errors() -> Iterator[None]:
    """Translate domain failures into the documented envelope, in one place."""
    try:
        yield
    except AuthorizationDenied:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=_FORBIDDEN_DETAIL,
        ) from None
    except InvalidValue as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from None


def get_ingestion_service(request: Request) -> IngestionService:
    """Return the process-wide ingestion service installed on the application state."""
    service = getattr(request.app.state, "ingestion_service", None)
    if service is None:
        # A missing service is a wiring mistake, not a client error, and stays out of every envelope.
        raise RuntimeError("no ingestion service was installed on the application state")
    return service


IngestionServiceDep = Annotated[IngestionService, Depends(get_ingestion_service)]


@router.post(
    "/api/v1/documents/{document_id}/ingestion",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=IngestionRequested,
    summary="Request ingestion of a document's completed upload",
)
def request_ingestion(
    document_id: str,
    request: Request,
    context: WriterDep,
    ingestion: IngestionServiceDep,
    payload: IngestionRequest | None = None,
) -> IngestionRequested:
    """Queue the `ingest_document` job for the document's latest completed upload.

    Idempotent for the same bytes: a repeat request collapses onto the queued or existing job rather
    than duplicating work. Different bytes (a new upload) start the next canonical version.
    """
    with _domain_errors():
        requested = ingestion.request_ingestion(
            actor=context.actor,
            document_id=document_id,
            charset_override=payload.charset_override if payload is not None else None,
            request_id=request_id_of(request),
        )
    return IngestionRequested(
        job_id=requested.job_id,
        document_id=requested.document_id,
        status=requested.status.value,
    )


@router.get(
    "/api/v1/documents/{document_id}/processing",
    response_model=DocumentProcessingResponse,
    summary="Read a document's ingestion state",
)
def get_processing(
    document_id: str,
    request: Request,
    context: ActorDep,
    ingestion: IngestionServiceDep,
) -> DocumentProcessingResponse:
    """Return the authoritative processing state; 422 when ingestion has never been requested."""
    with _domain_errors():
        processing = ingestion.describe_processing(
            actor=context.actor,
            document_id=document_id,
            request_id=request_id_of(request),
        )
    return DocumentProcessingResponse(
        document_id=processing.document_id,
        status=processing.status.value,
        declared_charset=processing.declared_charset,
        last_error=processing.last_error,
        last_job_id=processing.last_job_id,
        updated_at=processing.updated_at.isoformat() if processing.updated_at is not None else None,
    )
