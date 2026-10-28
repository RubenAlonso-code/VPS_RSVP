"""Response and error schemas that form the public API contract.

Named models, not inline dictionaries: an inline anonymous object cannot be referenced from the
generated client, cannot express a shared error envelope, and cannot be diffed meaningfully.

See docs/architecture/api-contract.md for the conventions these models implement.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class HealthStatus(BaseModel):
    """Liveness probe result.

    Reports only that the process is serving requests. Dependency readiness is expressed through
    Compose health checks, not here, so that a degraded dependency cannot make the API container look
    dead and be restarted.
    """

    model_config = ConfigDict(extra="forbid")

    status: str = Field(description="Literal 'ok' when the process is serving requests.", examples=["ok"])
    service: str = Field(description="Service name.", examples=["api"])
    version: str = Field(description="API contract version (info.version of the OpenAPI document).")
    app_env: str = Field(description="Deployment environment.", examples=["development"])
    model_mode: str = Field(description="Active model policy.", examples=["disabled"])


class ErrorDetail(BaseModel):
    """A single, field-level problem inside an error envelope."""

    model_config = ConfigDict(extra="forbid")

    field: str | None = Field(
        default=None,
        description="Dot-separated location of the offending value, when it is a single field.",
        examples=["body.upload_bytes"],
    )
    issue: str = Field(description="What is wrong, in human-readable form.")


class ErrorBody(BaseModel):
    """The error payload."""

    model_config = ConfigDict(extra="forbid")

    code: str = Field(
        description="Stable, machine-readable code. Clients branch on this, never on the message.",
        examples=["not_found"],
    )
    message: str = Field(
        description="Human-readable summary. Safe to display, and never contains internals.",
    )
    details: list[ErrorDetail] = Field(
        default_factory=list,
        description="Field-level problems, empty when the failure is not field-specific.",
    )


class ErrorEnvelope(BaseModel):
    """Every failure response, regardless of status code, has exactly this shape."""

    model_config = ConfigDict(extra="forbid")

    error: ErrorBody
    request_id: str = Field(
        description=(
            "Identifier of the request. Echoed in the X-Request-ID response header and in logs, so a "
            "reported failure can be traced without exposing internals."
        )
    )


class RegisterRequest(BaseModel):
    """Registration of a new tenant and its first user."""

    model_config = ConfigDict(extra="forbid")

    email: str = Field(
        description="Account address. Treated case-insensitively and stored normalised.",
        max_length=254,
        examples=["owner@example.invalid"],
    )
    display_name: str = Field(
        description="Human-readable name shown to other members of the tenant.",
        max_length=80,
        examples=["Ada Lovelace"],
    )
    password: str = Field(
        description="The account password. Sent once; never returned by any endpoint.",
        min_length=10,
        max_length=1024,
    )
    tenant_slug: str = Field(
        description="Identifier of the tenant to create, unique across the deployment.",
        max_length=63,
        examples=["acme"],
    )


class AccountCreated(BaseModel):
    """Result of a successful registration."""

    model_config = ConfigDict(extra="forbid")

    tenant_id: str = Field(description="Opaque identifier of the created tenant.")
    tenant_slug: str = Field(description="Identifier of the created tenant, as requested.")
    user_id: str = Field(description="Opaque identifier of the created user.")
    email: str = Field(description="Normalised account address.")
    display_name: str = Field(description="Normalised display name.")


class LoginRequest(BaseModel):
    """Verification of credentials, starting a session."""

    model_config = ConfigDict(extra="forbid")

    email: str = Field(description="Account address.", max_length=254, examples=["owner@example.invalid"])
    password: str = Field(description="The account password.", max_length=1024)


class SessionStarted(BaseModel):
    """Result of a successful login.

    The session identifier itself is never in the body: it travels in the `HttpOnly` session cookie.
    A client that cannot use cookies may instead present no credential here — this response is only
    about the session's metadata.
    """

    model_config = ConfigDict(extra="forbid")

    user_id: str = Field(description="Opaque identifier of the authenticated user.")
    tenant_id: str = Field(description="Opaque identifier of the user's tenant.")
    consent_version: str = Field(description="Version of the consent text this session was created under.")
    expires_at: str = Field(description="When the session expires, as an RFC 3339 UTC timestamp.")


class MeResponse(BaseModel):
    """The authenticated actor. Profile fields arrive with persistence (F1-02)."""

    model_config = ConfigDict(extra="forbid")

    user_id: str = Field(description="Opaque identifier of the authenticated user.")
    tenant_id: str = Field(description="Opaque identifier of the user's tenant.")
    role: str = Field(description="The user's role inside the tenant.", examples=["owner"])
    # CHECK section-1 finding: the header has to say which account is signed in.
    email: str = Field(description="The account address, normalised.")
    display_name: str = Field(description="The name shown to other members of the tenant.")
    tenant_slug: str = Field(description="The tenant identifier the session belongs to.")


class CreateDocumentRequest(BaseModel):
    """Creation of a document: metadata only, its original bytes arrive by upload."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(
        description="Human-readable document title. Surrounding whitespace is removed.",
        max_length=200,
        examples=["Chapter 1"],
    )


class DocumentCreated(BaseModel):
    """Result of a successful document creation."""

    model_config = ConfigDict(extra="forbid")

    document_id: str = Field(description="Opaque identifier of the created document.")
    tenant_id: str = Field(description="Opaque identifier of the tenant that owns the document.")
    title: str = Field(description="Normalised document title.")
    created_at: str = Field(description="Creation moment, as an RFC 3339 UTC timestamp.")


class StartUploadRequest(BaseModel):
    """Start of a resumable multipart upload for one document.

    `expected_size_bytes` is the caller's declaration, used to pre-issue one part URL per part and to
    reject over-quota uploads before any byte moves. It is a claim, not a control: the assembled size
    is checked against the quota again at completion.
    """

    model_config = ConfigDict(extra="forbid")

    content_type: str = Field(
        description="Media type of the original. Stored lower-cased; it must be a media type.",
        max_length=255,
        examples=["application/pdf"],
    )
    expected_size_bytes: int = Field(
        description="Declared size of the original, in bytes. Over-quota declarations are refused.",
        ge=1,
    )


class PresignedPart(BaseModel):
    """One presigned PUT URL for one part of a multipart upload.

    The URL is a short-lived bearer capability: anyone holding it can PUT that one part until it
    expires. It is returned in this response body and nowhere else — never in a log line, an error,
    or a status response.
    """

    model_config = ConfigDict(extra="forbid")

    part_number: int = Field(description="The multipart part number this URL uploads, starting at 1.", examples=[1])
    url: str = Field(description="Presigned PUT URL for the part. Short-lived; never logged.")


class UploadStarted(BaseModel):
    """Result of starting an upload: its identifier and one presigned URL per expected part."""

    model_config = ConfigDict(extra="forbid")

    upload_id: str = Field(description="Opaque identifier of the upload. Use it to resume, complete, or abort.")
    document_id: str = Field(description="Opaque identifier of the document the original belongs to.")
    status: str = Field(description="Upload status after starting.", examples=["awaiting_parts"])
    expected_size_bytes: int = Field(description="The declared size the part count derives from.")
    part_size_bytes: int = Field(
        description="The server-declared maximum size of one part; clients slice by it.",
        examples=[8388608],
    )
    expires_at: str = Field(description="When the upload expires, as an RFC 3339 UTC timestamp.")
    parts: list[PresignedPart] = Field(description="One presigned PUT URL per expected part.")


class PartStored(BaseModel):
    """Result of the server-proxied part PUT: the ETag the completion call must report (F3-06)."""

    model_config = ConfigDict(extra="forbid")

    part_number: int = Field(description="The part number that was stored.")
    etag: str = Field(description="The ETag storage assigned to the stored part.")
    size_bytes: int = Field(description="The part's byte length as received.")


class ReissuePartUrlsRequest(BaseModel):
    """Request to re-issue presigned PUT URLs for parts of an active upload."""

    model_config = ConfigDict(extra="forbid")

    part_numbers: list[int] = Field(
        description="Part numbers to re-issue, in any order. Re-issuing an uploaded part is expected usage.",
        min_length=1,
    )


class ReissuedPartUrls(BaseModel):
    """Freshly presigned PUT URLs for the requested parts of one upload."""

    model_config = ConfigDict(extra="forbid")

    upload_id: str = Field(description="Opaque identifier of the upload the URLs belong to.")
    parts: list[PresignedPart] = Field(description="One presigned PUT URL per requested part.")


class CommittedPartBody(BaseModel):
    """One part the client reports as uploaded, with the ETag storage returned for it."""

    model_config = ConfigDict(extra="forbid")

    part_number: int = Field(description="The multipart part number, starting at 1.", examples=[1])
    etag: str = Field(description="The ETag the part's PUT response returned. Required, never guessed.")


class CompleteUploadRequest(BaseModel):
    """Committed parts of an upload, in ascending part-number order, without gaps the client means to keep."""

    model_config = ConfigDict(extra="forbid")

    parts: list[CommittedPartBody] = Field(
        description=(
            "The parts to assemble, with strictly increasing, distinct part numbers and the ETags the "
            "PUT responses returned."
        ),
        min_length=1,
    )


class UploadCompleted(BaseModel):
    """Result of completing an upload: the assembled original's identity and integrity."""

    model_config = ConfigDict(extra="forbid")

    upload_id: str = Field(description="Opaque identifier of the completed upload.")
    document_id: str = Field(description="Opaque identifier of the document the original belongs to.")
    status: str = Field(description="Upload status after completion.", examples=["completed"])
    size_bytes: int = Field(description="Actual size of the assembled original, in bytes.")
    sha256_hex: str = Field(
        description="SHA-256 of the assembled original, hex-encoded, computed by streaming.",
        examples=["9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08"],
    )


class UploadStatusResponse(BaseModel):
    """The state of one upload. Describes state only — it never carries a presigned URL."""

    model_config = ConfigDict(extra="forbid")

    upload_id: str = Field(description="Opaque identifier of the upload.")
    document_id: str = Field(description="Opaque identifier of the document the original belongs to.")
    status: str = Field(description="One of awaiting_parts, completed, aborted, expired.", examples=["awaiting_parts"])
    content_type: str = Field(description="Media type of the original, normalised.", examples=["application/pdf"])
    expected_size_bytes: int = Field(description="The declared size the upload started with.")
    bytes_received: int = Field(description="Size recorded so far: zero until completion, then the actual size.")
    part_numbers: list[int] = Field(description="Part numbers recorded at completion; empty before it.")
    created_at: str = Field(description="When the upload started, as an RFC 3339 UTC timestamp.")
    expires_at: str = Field(description="When the upload expires, as an RFC 3339 UTC timestamp.")
    completed_at: str | None = Field(
        description="When the upload completed, as an RFC 3339 UTC timestamp, or null before that."
    )


class EnqueueJobRequest(BaseModel):
    """Request to enqueue one asynchronous job.

    The idempotency key is optional: supplied, it makes retries of the same logical enqueue collapse
    onto one job; omitted, the server derives a stable key from the request's correlation id, so a
    client that retries with the same `X-Request-ID` still collapses onto the same job.
    """

    model_config = ConfigDict(extra="forbid")

    idempotency_key: str | None = Field(
        default=None,
        description=(
            "Caller-chosen deduplication handle: the same key never produces a second job of the same "
            "type. Omit it to let the server derive one from the request id."
        ),
        max_length=200,
        examples=["monthly-report-2026-10"],
    )


class JobEnqueued(BaseModel):
    """Result of enqueuing a job: its identifier and the state it was left in."""

    model_config = ConfigDict(extra="forbid")

    job_id: str = Field(description="Opaque identifier of the job. Use it to read its status.")
    job_type: str = Field(description="The kind of asynchronous work.", examples=["diagnostic"])
    status: str = Field(description="Job status after the enqueue.", examples=["queued"])


class JobStatusResponse(BaseModel):
    """The authoritative state of one job, read from PostgreSQL — never from the broker."""

    model_config = ConfigDict(extra="forbid")

    job_id: str = Field(description="Opaque identifier of the job.")
    job_type: str = Field(description="The kind of asynchronous work.", examples=["diagnostic"])
    status: str = Field(
        description="One of queued, running, succeeded, failed, cancelled, dead.",
        examples=["queued"],
    )
    attempts: int = Field(description="Recorded failed attempts so far.")
    max_attempts: int = Field(description="The attempt ceiling after which the job dead-letters.")
    created_at: str = Field(description="When the job was enqueued, as an RFC 3339 UTC timestamp.")
    started_at: str | None = Field(
        description="When the first attempt was claimed, as an RFC 3339 UTC timestamp, or null."
    )
    finished_at: str | None = Field(
        description="When the job reached a terminal state, as an RFC 3339 UTC timestamp, or null."
    )
    last_error: str | None = Field(
        description="Bounded, single-line message from the most recent failed attempt, or null."
    )


class IngestionRequested(BaseModel):
    """Result of requesting ingestion: the queued job and the document state it is bound to."""

    model_config = ConfigDict(extra="forbid")

    job_id: str = Field(description="Opaque identifier of the ingest_document job. Use it to read its status.")
    document_id: str = Field(description="Opaque identifier of the document being ingested.")
    status: str = Field(description="Document processing status after the request.", examples=["pending"])


class CorrectionRequest(BaseModel):
    """Payload for requesting a language correction (ADR 0026 D4)."""

    model_config = ConfigDict(extra="forbid")

    language: str = Field(
        description="BCP-47 language tag to re-extract the document with.",
        examples=["es", "en-US"],
    )


class CorrectionAccepted(BaseModel):
    """Result of requesting a correction: the idempotent job that will append the next version."""

    model_config = ConfigDict(extra="forbid")

    job_id: str = Field(description="Opaque identifier of the correct_document job. Use it to read its status.")
    document_id: str = Field(description="Opaque identifier of the document being corrected.")
    language: str = Field(description="The language tag the correction was requested with.")


class DocumentProcessingResponse(BaseModel):
    """The authoritative ingestion state of one document, read from PostgreSQL."""

    model_config = ConfigDict(extra="forbid")

    document_id: str = Field(description="Opaque identifier of the document.")
    status: str = Field(
        description="One of pending, processing, ready, failed.",
        examples=["ready"],
    )
    declared_charset: str | None = Field(
        description="The user-declared charset for the decode ladder, when one was requested, or null.",
    )
    last_error: str | None = Field(
        description="Bounded, actionable message from the last failed attempt, or null.",
    )
    last_job_id: str | None = Field(
        description="Opaque identifier of the job that last touched this state, or null.",
    )
    updated_at: str | None = Field(
        description="When the state last moved, as an RFC 3339 UTC timestamp, or null before the first save.",
    )


class CanonicalNodePayload(BaseModel):
    """One canonical node as stored, in the content API's payloads (package F2-04).

    The model's own JSON shape — type, stable id, span, texts, and the type-specific variant fields
    the node carries — passed through validated, so the client sees exactly what the domain sees.
    """

    model_config = ConfigDict(extra="allow")

    type: str = Field(description="The node type, from the canonical vocabulary.", examples=["paragraph"])
    stable_id: str = Field(description="The content-derived stable id (F2-01).")
    ordinal: int = Field(description="The node's ordinal among its siblings.")
    span: dict[str, int] = Field(description="Original UTF-8 byte span `{start, end}`.")
    original_text: str = Field(description="The node's exact original text.")
    normalized_text: str = Field(description="The node's normalized text.")
    language: str | None = Field(default=None, description="The node's BCP-47 language override, when set.")
    children: list[dict[str, Any]] = Field(default_factory=list, description="Nested nodes, when the type allows them.")


class DocumentSummaryResponse(BaseModel):
    """One library row: identity, title, and the document's current pipeline state (F3-01)."""

    model_config = ConfigDict(extra="forbid")

    document_id: str = Field(description="Opaque identifier of the document.")
    title: str = Field(description="The document's title as the user wrote it.")
    created_at: datetime = Field(description="RFC 3339 UTC timestamp of creation.")
    processing_status: str | None = Field(
        description="Ingestion state: pending, processing, ready, or failed; null when never requested.",
        examples=["ready"],
    )


class DocumentListResponse(BaseModel):
    """The signed-in user's library, newest first."""

    model_config = ConfigDict(extra="forbid")

    documents: list[DocumentSummaryResponse] = Field(description="The user's documents, newest first.")
