"""Document and resumable-upload endpoints.

These are the transport for the upload use cases (`app.application.uploads`), and they add no policy
of their own: ownership, tenant isolation, expiry, and quota are enforced by the service, and this
module only translates the domain's failures into the documented error envelope. The translation
lives in one place here (`_domain_errors`) so a new endpoint cannot invent its own status for a
failure another endpoint already classifies.

Two transport rules are deliberate:

- **Presigned URLs are bearer capabilities and travel in response bodies only.** They are returned by
  the two endpoints that issue them and appear nowhere else: not in logs, not in errors, not in the
  status response. Nothing in this module logs a response body, and the status schema has no URL
  field, so the guarantee is structural rather than a reminder.
- **Every denial is the same 403.** Wrong tenant, wrong user, and unknown resource all arrive as the
  information-free `AuthorizationDenied`, and the envelope keeps them indistinguishable — the real
  reason is already in the audit log by way of the use case.

Routes mutate state through `WriterDep` (actor resolution plus the cookie-CSRF guard) and read
through `ActorDep`, so the route-boundary test needs no upload-specific knowledge.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from app.api.errors import request_id_of
from app.api.schemas import (
    CompleteUploadRequest,
    CreateDocumentRequest,
    DocumentCreated,
    PartStored,
    PresignedPart,
    ReissuedPartUrls,
    ReissuePartUrlsRequest,
    StartUploadRequest,
    UploadCompleted,
    UploadStarted,
    UploadStatusResponse,
)
from app.api.security import ActorDep, WriterDep
from app.application.uploads import CompletedUpload, StartedUpload, UploadService
from app.domain.errors import (
    AuthorizationDenied,
    InvalidUploadState,
    InvalidValue,
    SizeQuotaExceeded,
    UploadExpired,
)
from app.domain.uploads import CommittedPart, UploadStatus

router = APIRouter(tags=["uploads"])

_FORBIDDEN_DETAIL = "You do not have access to this resource."


@contextmanager
def _domain_errors() -> Iterator[None]:
    """Translate domain failures into the documented envelope, in one place.

    Order matters: `UploadExpired` is an `InvalidUploadState`, which is an `InvalidValue`, so the
    subclasses are matched first. The security-relevant failure carries a fixed, reason-free detail;
    the caller's-own-input failures carry the domain's message, as registration's 422 already does.
    """
    try:
        yield
    except AuthorizationDenied:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=_FORBIDDEN_DETAIL,
        ) from None
    except UploadExpired:
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="The upload has expired and can no longer be used.",
        ) from None
    except InvalidUploadState:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The upload is not in a state that allows this operation.",
        ) from None
    except SizeQuotaExceeded:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="The upload is over the configured size quota.",
        ) from None
    except InvalidValue as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from None


def get_upload_service(request: Request) -> UploadService:
    """Return the process-wide upload service installed on the application state."""
    service = getattr(request.app.state, "upload_service", None)
    if service is None:
        # A missing service is a wiring mistake, not a client error, and stays out of every envelope.
        raise RuntimeError("no upload service was installed on the application state")
    return service


UploadServiceDep = Annotated[UploadService, Depends(get_upload_service)]


def _presigned(parts: dict[int, str]) -> list[PresignedPart]:
    """Shape the use case's part-number -> URL mapping into the response schema."""
    return [PresignedPart(part_number=part_number, url=url) for part_number, url in sorted(parts.items())]


def _status_name(upload_status: UploadStatus) -> str:
    return str(upload_status)


@router.post(
    "/api/v1/documents",
    status_code=status.HTTP_201_CREATED,
    response_model=DocumentCreated,
    summary="Create a document",
    description=(
        "Creates a document owned by the calling user, in their tenant. The document is metadata only; "
        "its original bytes arrive by the upload endpoints. Requires an authenticated actor."
    ),
)
def create_document(
    payload: CreateDocumentRequest, request: Request, context: WriterDep, uploads: UploadServiceDep
) -> DocumentCreated:
    """Create the document, or fail with a field-level validation error."""
    with _domain_errors():
        document = uploads.create_document(
            actor=context.actor,
            title=payload.title,
            request_id=request_id_of(request),
        )
    return DocumentCreated(
        document_id=document.id,
        tenant_id=document.tenant_id,
        title=document.title,
        created_at=document.created_at.isoformat(),
    )


@router.put(
    "/api/v1/documents/{document_id}/uploads/{upload_id}/parts/{part_number}",
    response_model=PartStored,
    summary="Relay one part's bytes through the API (server-proxied path)",
)
async def put_part(
    document_id: str,
    upload_id: str,
    part_number: int,
    request: Request,
    context: WriterDep,
    uploads: UploadServiceDep,
) -> PartStored:
    """Store one part server-side; the browser cannot reach the private storage network.

    The body is the raw part bytes (application/octet-stream). The returned ETag is exactly what
    the completion call reports — the server never invents one.
    """
    data = await request.body()
    with _domain_errors():
        etag = uploads.put_part(
            actor=context.actor,
            upload_id=upload_id,
            part_number=part_number,
            data=data,
            request_id=request_id_of(request),
        )
    return PartStored(part_number=part_number, etag=etag, size_bytes=len(data))


@router.post(
    "/api/v1/documents/{document_id}/uploads",
    status_code=status.HTTP_201_CREATED,
    response_model=UploadStarted,
    summary="Start a resumable upload for a document",
    description=(
        "Starts a multipart upload owned by the calling user and returns one short-lived presigned PUT "
        "URL per expected part, derived from the declared size. The declared size is refused when it "
        "exceeds the quota; the URLs are bearer capabilities and are returned here only."
    ),
)
def start_upload(
    document_id: str,
    payload: StartUploadRequest,
    request: Request,
    context: WriterDep,
    uploads: UploadServiceDep,
) -> UploadStarted:
    """Start the upload, or fail with a quota, validation, or ownership error."""
    with _domain_errors():
        started: StartedUpload = uploads.create_upload(
            actor=context.actor,
            document_id=document_id,
            content_type=payload.content_type,
            expected_size_bytes=payload.expected_size_bytes,
            request_id=request_id_of(request),
        )
    return UploadStarted(
        upload_id=started.upload.id,
        document_id=started.upload.document_id,
        status=_status_name(started.upload.status),
        expected_size_bytes=started.upload.expected_size_bytes,
        part_size_bytes=uploads.part_size,
        expires_at=started.upload.expires_at.isoformat(),
        parts=_presigned(started.part_urls),
    )


@router.post(
    "/api/v1/uploads/{upload_id}/part-urls",
    response_model=ReissuedPartUrls,
    summary="Re-issue presigned PUT URLs for parts of an upload",
    description=(
        "Returns fresh short-lived presigned PUT URLs for the requested part numbers of an active, "
        "owned upload. Re-issuing a part the client already uploaded is expected usage: the previous "
        "link expired, not the part."
    ),
)
def reissue_part_urls(
    upload_id: str,
    payload: ReissuePartUrlsRequest,
    request: Request,
    context: WriterDep,
    uploads: UploadServiceDep,
) -> ReissuedPartUrls:
    """Re-issue the requested URLs, or fail with a state, expiry, or ownership error."""
    with _domain_errors():
        urls = uploads.part_upload_urls(
            actor=context.actor,
            upload_id=upload_id,
            part_numbers=payload.part_numbers,
            request_id=request_id_of(request),
        )
    return ReissuedPartUrls(upload_id=upload_id, parts=_presigned(urls))


@router.post(
    "/api/v1/uploads/{upload_id}/complete",
    response_model=UploadCompleted,
    summary="Complete an upload from its committed parts",
    description=(
        "Assembles the reported parts server-side, streams the result to compute its SHA-256, and "
        "records the object. The assembled size is checked against the quota after assembly; an "
        "over-quota result is removed, never kept."
    ),
)
def complete_upload(
    upload_id: str,
    payload: CompleteUploadRequest,
    request: Request,
    context: WriterDep,
    uploads: UploadServiceDep,
) -> UploadCompleted:
    """Complete the upload, or fail with a state, expiry, quota, validation, or ownership error."""
    parts = [CommittedPart(part_number=part.part_number, etag=part.etag) for part in payload.parts]
    with _domain_errors():
        completed: CompletedUpload = uploads.complete_upload(
            actor=context.actor,
            upload_id=upload_id,
            parts=parts,
            request_id=request_id_of(request),
        )
    return UploadCompleted(
        upload_id=completed.upload.id,
        document_id=completed.upload.document_id,
        status=_status_name(completed.upload.status),
        size_bytes=completed.object_reference.size_bytes,
        sha256_hex=completed.object_reference.sha256_hex,
    )


@router.post(
    "/api/v1/uploads/{upload_id}/abort",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Abort an upload and remove its stored parts",
    description=(
        "Aborts an owned upload and removes everything it put into storage. Aborting an already "
        "aborted or expired upload succeeds as a no-op; aborting a completed upload is refused, "
        "because its bytes are the document's original."
    ),
)
def abort_upload(
    upload_id: str,
    request: Request,
    response: Response,
    context: WriterDep,
    uploads: UploadServiceDep,
) -> None:
    """Abort the upload, or fail with a state or ownership error."""
    with _domain_errors():
        uploads.abort_upload(
            actor=context.actor,
            upload_id=upload_id,
            request_id=request_id_of(request),
        )


@router.get(
    "/api/v1/uploads/{upload_id}",
    response_model=UploadStatusResponse,
    summary="Describe the state of an upload",
    description=(
        "Returns the calling user's view of one of their uploads. The response describes state only "
        "and never carries a presigned URL; resume by requesting new URLs from the part-urls endpoint."
    ),
)
def upload_status(
    upload_id: str,
    request: Request,
    context: ActorDep,
    uploads: UploadServiceDep,
) -> UploadStatusResponse:
    """Return the upload's state, denying a stranger's or unknown upload identically.

    The read goes through the service's `describe_upload` use case (package F1-04 scope decision 6),
    so the ownership rule lives with every other upload rule and no transport dependency reaches into
    a repository or a service's private attributes.
    """
    with _domain_errors():
        upload = uploads.describe_upload(
            actor=context.actor,
            upload_id=upload_id,
            request_id=request_id_of(request),
        )
    return UploadStatusResponse(
        upload_id=upload.id,
        document_id=upload.document_id,
        status=_status_name(upload.status),
        content_type=upload.content_type,
        expected_size_bytes=upload.expected_size_bytes,
        bytes_received=upload.bytes_received,
        part_numbers=list(upload.part_numbers),
        created_at=upload.created_at.isoformat(),
        expires_at=upload.expires_at.isoformat(),
        completed_at=upload.completed_at.isoformat() if upload.completed_at else None,
    )
