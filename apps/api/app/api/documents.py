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
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field

from app.api.errors import request_id_of
from app.api.schemas import CorrectionAccepted, CorrectionRequest, DocumentProcessingResponse, IngestionRequested
from app.api.security import ActorDep, WriterDep
from app.application.corrections import CorrectionService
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


def get_correction_service(request: Request) -> CorrectionService:
    """Return the process-wide correction service installed on the application state."""
    service = getattr(request.app.state, "correction_service", None)
    if service is None:
        # A missing service is a wiring mistake, not a client error, and stays out of every envelope.
        raise RuntimeError("no correction service was installed on the application state")
    return service


CorrectionServiceDep = Annotated[CorrectionService, Depends(get_correction_service)]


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


@router.post(
    "/api/v1/documents/{document_id}/correction",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=CorrectionAccepted,
    summary="Request a language correction as an idempotent job (ADR 0026 D4)",
)
def request_correction(
    document_id: str,
    request: Request,
    context: WriterDep,
    corrections: CorrectionServiceDep,
    payload: CorrectionRequest,
) -> CorrectionAccepted:
    """Queue the `correct_document` job for the document and language pair.

    Idempotent by construction: the same (document, language) request collapses onto the existing
    job instead of queueing duplicate work. Execution appends the next immutable canonical version —
    it never mutates an existing one, so old reading sessions keep reproducible references.
    """
    with _domain_errors():
        requested = corrections.request_language_correction(
            actor=context.actor,
            document_id=document_id,
            language=payload.language,
            request_id=request_id_of(request),
        )
    return CorrectionAccepted(
        job_id=requested.job_id,
        document_id=requested.document_id,
        language=requested.language,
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


# ------------------------------------------------------------------ deletion (F2-05)


class DeletionRequestedResponse(BaseModel):
    """Result of a deletion request: the tombstone the client polls."""

    model_config = ConfigDict(extra="forbid")

    document_id: str = Field(description="Opaque identifier of the document being deleted.")
    status: str = Field(
        description="Deletion status after the request: pending, running, completed, or failed.",
        examples=["pending"],
    )
    job_id: str | None = Field(
        description="Opaque identifier of the delete_document job, or null when no job exists.",
    )


class DeletionReportResponse(BaseModel):
    """What the deletion sweep removed, and what it deliberately did not."""

    model_config = ConfigDict(extra="forbid")

    canonical_versions_deleted: int = Field(description="Canonical versions removed.")
    tokens_deleted: int = Field(description="Canonical tokens removed.")
    references_deleted: int = Field(description="Object references removed.")
    uploads_deleted: int = Field(description="Upload rows removed.")
    objects_deleted: int = Field(description="Stored objects removed from storage.")
    objects_deferred: int = Field(description="Stored objects kept because another reference still uses them.")
    backups_pending: bool = Field(
        description=(
            "Always true while backup expiry is asynchronous: live removal is complete, but backups "
            "expire on their own schedule."
        ),
    )


class DeletionStatusResponse(BaseModel):
    """The authoritative deletion state of one document, read from PostgreSQL."""

    model_config = ConfigDict(extra="forbid")

    document_id: str = Field(description="Opaque identifier of the deleted document.")
    status: str = Field(description="One of pending, running, completed, failed.", examples=["completed"])
    report: DeletionReportResponse | None = Field(
        description="What the sweep removed, present once the deletion completed.",
    )
    last_error: str | None = Field(description="Bounded, actionable message from the last failed sweep, or null.")
    last_job_id: str | None = Field(description="Opaque identifier of the job that last touched this state, or null.")
    requested_at: str = Field(description="When the deletion was requested, as an RFC 3339 UTC timestamp.")
    updated_at: str | None = Field(description="When the state last moved, as an RFC 3339 UTC timestamp, or null.")


def get_deletion_service(request: Request) -> Any:
    """Return the process-wide deletion service installed on the application state."""
    service = getattr(request.app.state, "deletion_service", None)
    if service is None:
        # A missing service is a wiring mistake, not a client error, and stays out of every envelope.
        raise RuntimeError("no deletion service was installed on the application state")
    return service


DeletionServiceDep = Annotated[Any, Depends(get_deletion_service)]


@router.delete(
    "/api/v1/documents/{document_id}",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=DeletionRequestedResponse,
    summary="Request deletion of a document",
)
def request_deletion(
    document_id: str,
    request: Request,
    context: WriterDep,
    deletion: DeletionServiceDep,
) -> DeletionRequestedResponse:
    """Record the deletion tombstone and enqueue the asynchronous sweep.

    Idempotent: deleting an already-deleted document is a no-op that reports `completed`; a
    deletion already in flight reports its current status without duplicating work.
    """
    with _domain_errors():
        requested = deletion.request_deletion(
            actor=context.actor,
            document_id=document_id,
            request_id=request_id_of(request),
        )
    return DeletionRequestedResponse(
        document_id=requested.document_id,
        status=requested.status.value,
        job_id=requested.job_id,
    )


@router.get(
    "/api/v1/documents/{document_id}/deletion",
    response_model=DeletionStatusResponse,
    summary="Read a document's deletion state",
)
def get_deletion(
    document_id: str,
    request: Request,
    context: ActorDep,
    deletion: DeletionServiceDep,
) -> DeletionStatusResponse:
    """Return the authoritative deletion state; works after the document itself is gone."""
    with _domain_errors():
        tombstone = deletion.describe_deletion(
            actor=context.actor,
            document_id=document_id,
            request_id=request_id_of(request),
        )
    report = None
    if tombstone.report is not None:
        report = DeletionReportResponse(
            canonical_versions_deleted=tombstone.report.canonical_versions_deleted,
            tokens_deleted=tombstone.report.tokens_deleted,
            references_deleted=tombstone.report.references_deleted,
            uploads_deleted=tombstone.report.uploads_deleted,
            objects_deleted=tombstone.report.objects_deleted,
            objects_deferred=tombstone.report.objects_deferred,
            backups_pending=tombstone.report.backups_pending,
        )
    return DeletionStatusResponse(
        document_id=tombstone.document_id,
        status=tombstone.status.value,
        report=report,
        last_error=tombstone.last_error,
        last_job_id=tombstone.last_job_id,
        requested_at=tombstone.created_at.isoformat(),
        updated_at=tombstone.updated_at.isoformat() if tombstone.updated_at is not None else None,
    )


# ------------------------------------------------------------------ library (F3-01)


class DocumentSummaryModel(BaseModel):
    """One library row."""

    model_config = ConfigDict(extra="forbid")

    document_id: str = Field(description="Opaque identifier of the document.")
    title: str = Field(description="The document's title as the user wrote it.")
    created_at: datetime = Field(description="RFC 3339 UTC timestamp of creation.")
    processing_status: str | None = Field(
        description="Ingestion state: pending, processing, ready, or failed; null when never requested.",
        examples=["ready"],
    )


class DocumentListModel(BaseModel):
    """The signed-in user's library, newest first."""

    model_config = ConfigDict(extra="forbid")

    documents: list[DocumentSummaryModel] = Field(description="The user's documents, newest first.")


def get_document_service(request: Request) -> Any:
    """Return the process-wide document service installed on the application state."""
    service = getattr(request.app.state, "document_service", None)
    if service is None:
        # A missing service is a wiring mistake, not a client error, and stays out of every envelope.
        raise RuntimeError("no document service was installed on the application state")
    return service


DocumentServiceDep = Annotated[Any, Depends(get_document_service)]


@router.get(
    "/api/v1/documents",
    response_model=DocumentListModel,
    summary="List the signed-in user's documents",
)
def list_documents(
    request: Request,
    context: ActorDep,
    documents: DocumentServiceDep,
) -> DocumentListModel:
    """The library: every document the actor owns in the tenant, newest first.

    Another user's documents in the same tenant are invisible, indistinguishably from an empty
    library — the fixed-denial rule applied to a list.
    """
    summaries = documents.list_documents(actor=context.actor, request_id=request_id_of(request))
    return DocumentListModel(
        documents=[
            DocumentSummaryModel(
                document_id=summary.document_id,
                title=summary.title,
                created_at=summary.created_at,
                processing_status=summary.processing_status.value if summary.processing_status else None,
            )
            for summary in summaries
        ]
    )
