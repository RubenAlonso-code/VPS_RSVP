"""The ingestion service: one completed upload becomes one canonical version (F2-03).

The orchestration the plan describes, in order: validate the request against policy, queue the
`ingest_document` job (row before publish, idempotency key collapsing duplicates), and — on the
worker side — claim, read authoritative state, stream and verify the original bytes, decode through
the strict ladder, extract, persist the next canonical version, and mark the document ready. An
extraction that yields no text at all is never ready: it fails with a readable reason instead.

Two contracts this module owns and nothing else may reinterpret:

- **Idempotency and dedup are one mechanism** (scope decision 6). The enqueue key is
  `ingest:{document_id}:{reference.sha256_hex}` — the same bytes never enqueue twice. On run, a
  latest version whose `original_sha256` already equals the reference hash means the previous
  attempt persisted (a crash between save and the state update replays here): the save is skipped
  and the state is marked ready. A retry can therefore never duplicate nodes or tokens; only
  *changed* bytes produce version N+1.
- **The job payload is a pointer** (scope decision 7). Everything authoritative — document,
  processing state, object reference, bytes — is read from PostgreSQL and object storage inside
  `run_ingestion`. The broker message carries the job id and nothing else.

Ownership enforcement mirrors `UploadService._owned_document`: the document must exist in the
actor's tenant and belong to the actor, and the failure is a fixed, non-enumerable denial.

Memory honesty: `run_ingestion` holds the original in memory once (bounded by `max_ingest_bytes`,
already enforced at upload completion and re-checked here) because the decode ladder needs the whole
byte sequence; hashing is incremental over the same single pass, so the object is read from storage
exactly once.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, replace

from app.adapters.malware_scanner import MalwareScanner
from app.application.jobs import JobService
from app.application.ports import (
    AuditLog,
    BinaryExtractor,
    CanonicalRepository,
    Clock,
    DocumentProcessingRepository,
    DocumentRepository,
    IdGenerator,
    ObjectReferenceRepository,
    ObjectStorage,
    TextExtractor,
)
from app.domain.authorization import Actor, AuthorizationDenied
from app.domain.errors import InvalidValue
from app.domain.ingestion import (
    ALLOWED_DECLARED_CHARSETS,
    DocumentProcessing,
    DocumentProcessingStatus,
    assert_ingestible_content_type,
    assert_ingestible_size,
    assert_transition,
    decode_original,
    is_binary_content_type,
)
from app.domain.jobs import JobStatus, is_retry_eligible
from app.domain.pipeline import PipelineConfig, PipelineResult
from app.domain.quality import derive_quality
from app.domain.uploads import Document, ObjectReference

_STREAM_CHUNK_SIZE = 1024 * 1024


@dataclass(frozen=True, slots=True)
class RequestedIngestion:
    """The queued job and the processing state it is bound to."""

    job_id: str
    document_id: str
    status: DocumentProcessingStatus


@dataclass(frozen=True, slots=True)
class IngestionOutcome:
    """What one run did: the version it persisted (or confirmed), and the flags a client needs."""

    document_id: str
    version: int
    skipped_persisting: bool
    language: str
    token_count: int
    fallback_latin1: bool


class IngestionService:
    """Turn completed uploads into validated canonical versions, state-machine governed."""

    def __init__(
        self,
        *,
        documents: DocumentRepository,
        object_references: ObjectReferenceRepository,
        processing: DocumentProcessingRepository,
        canonical: CanonicalRepository,
        storage: ObjectStorage,
        jobs: JobService,
        extractor: TextExtractor,
        binary_extractor: BinaryExtractor,
        identifiers: IdGenerator,
        clock: Clock,
        audit: AuditLog,
        bucket: str,
        max_ingest_bytes: int,
        scanner: MalwareScanner | None = None,
    ) -> None:
        if max_ingest_bytes <= 0:
            raise InvalidValue("max_ingest_bytes must be positive")
        self._documents = documents
        self._object_references = object_references
        self._processing = processing
        self._canonical = canonical
        self._storage = storage
        self._jobs = jobs
        self._extractor = extractor
        self._binary_extractor = binary_extractor
        self._identifiers = identifiers
        self._clock = clock
        self._audit = audit
        self._bucket = bucket
        self._max_ingest_bytes = max_ingest_bytes
        # Malware scan (ADR 0027 D3): None keeps ingestion byte-identical to the pre-ADR behavior;
        # a wired scanner gates processing fail-closed.
        self._scanner = scanner

    def use_scanner(self, scanner: MalwareScanner | None) -> None:
        """Install (or remove) the malware scanner; tests and the runtime composition use this."""
        self._scanner = scanner

    # ------------------------------------------------------------------ requesting (API side)

    def request_ingestion(
        self,
        *,
        actor: Actor,
        document_id: str,
        charset_override: str | None = None,
        request_id: str | None = None,
    ) -> RequestedIngestion:
        """Queue ingestion for an owned document, or collapse onto the job the same bytes already have."""
        document = self._owned_document(actor, document_id, request_id=request_id)
        reference = self._object_references.find_latest_for_document(actor.tenant_id, document.id)
        if reference is None:
            raise InvalidValue("document has no completed upload to ingest")

        try:
            assert_ingestible_content_type(reference.content_type)
            assert_ingestible_size(reference.size_bytes, max_bytes=self._max_ingest_bytes)
        except InvalidValue as error:
            self._audit.record(
                action="request_ingestion",
                outcome="denied",
                reason=str(error),
                actor_user_id=actor.user_id,
                tenant_id=actor.tenant_id,
                request_id=request_id,
                resource_type="document",
                resource_id=document.id,
            )
            raise

        if charset_override is not None and charset_override.lower() not in ALLOWED_DECLARED_CHARSETS:
            raise InvalidValue(
                f"charset override {charset_override!r} is not one of {sorted(ALLOWED_DECLARED_CHARSETS)}"
            )

        existing = self._processing.get(actor.tenant_id, document.id)

        # Already-ingested bytes with the same charset are a no-op, not a new job: the document is
        # ready and there is nothing to re-run. A different charset (the correction path) or different
        # bytes fall through and enqueue properly.
        if (
            existing is not None
            and existing.status is DocumentProcessingStatus.READY
            and charset_override is None
            and existing.last_job_id is not None
        ):
            latest = self._canonical.latest_version(document.id)
            if latest is not None and latest.original_sha256 == reference.sha256_hex:
                return RequestedIngestion(job_id=existing.last_job_id, document_id=document.id, status=existing.status)

        # The idempotency key carries the declared charset: the same bytes under a corrected charset are
        # a different pipeline run, while a retry of the same run collapses onto the same job.
        effective_charset = charset_override or (existing.declared_charset if existing is not None else None)
        job = self._jobs.enqueue(
            job_type="ingest_document",
            idempotency_key=f"ingest:{document.id}:{reference.sha256_hex}:{effective_charset or 'auto'}",
            tenant_id=actor.tenant_id,
            correlation_id=request_id,
            request_id=request_id,
        )
        if not is_retry_eligible(job) and job.status not in (JobStatus.QUEUED, JobStatus.RUNNING):
            # A collapsed job in a terminal state can never be delivered again: re-requesting the same
            # bytes under the same charset after a dead attempt would strand the state in `pending`
            # forever. Refuse with the correction path instead of pretending to queue.
            raise InvalidValue(
                f"a previous ingestion attempt for these bytes ended in {job.status.value}; "
                "declare a charset correction or upload new content to re-ingest"
            )

        now = self._clock.now()
        if existing is None:
            processing = DocumentProcessing(
                document_id=document.id,
                tenant_id=actor.tenant_id,
                status=DocumentProcessingStatus.PENDING,
                declared_charset=charset_override,
                last_job_id=job.id,
                updated_at=now,
            )
            self._processing.add(processing)
            status = processing.status
        else:
            if existing.status is DocumentProcessingStatus.PROCESSING:
                raise InvalidValue("ingestion is already running for this document")
            if existing.status is not DocumentProcessingStatus.PENDING:
                assert_transition(existing.status, DocumentProcessingStatus.PENDING)
            processing = replace(
                existing,
                status=DocumentProcessingStatus.PENDING,
                declared_charset=charset_override if charset_override is not None else existing.declared_charset,
                last_error=None,
                last_job_id=job.id,
                updated_at=now,
            )
            self._processing.save(processing)
            status = processing.status

        self._audit.record(
            action="request_ingestion",
            outcome="allowed",
            reason="ingest_document job queued",
            actor_user_id=actor.user_id,
            tenant_id=actor.tenant_id,
            request_id=request_id,
            resource_type="document",
            resource_id=document.id,
        )
        return RequestedIngestion(job_id=job.id, document_id=document.id, status=status)

    def describe_processing(
        self, *, actor: Actor, document_id: str, request_id: str | None = None
    ) -> DocumentProcessing:
        """Return the owned document's processing state, or raise the non-enumerable denial."""
        self._owned_document(actor, document_id, request_id=request_id)
        processing = self._processing.get(actor.tenant_id, document_id)
        if processing is None:
            # No ingestion has ever been requested; that is a state a client can act on, not a secret.
            raise InvalidValue("ingestion has not been requested for this document")
        return processing

    # ------------------------------------------------------------------ running (worker side)

    def run_ingestion(
        self, *, document_id: str, tenant_id: str, job_id: str, request_id: str | None = None
    ) -> IngestionOutcome:
        """Execute one claimed ingestion job end to end.

        Raises on any failure; the worker task records the failure through `mark_failed` and the
        JobService's policy. The processing state is moved to `processing` first, so a crash anywhere
        later leaves a resumable, honest row.
        """
        existing = self._processing.get(tenant_id, document_id)
        if existing is None:
            raise InvalidValue(f"ingestion state for document {document_id} does not exist")
        if existing.status is DocumentProcessingStatus.PROCESSING:
            # Resume: the job's claim guard is the single-writer lock, so a re-delivered job re-entering
            # `processing` is a crash replay, not a race. The dedup check below makes it a no-op when
            # the previous attempt already persisted.
            processing = existing
        else:
            assert_transition(existing.status, DocumentProcessingStatus.PROCESSING)
            processing = replace(
                existing, status=DocumentProcessingStatus.PROCESSING, last_job_id=job_id, updated_at=self._clock.now()
            )
            self._processing.save(processing)

        reference = self._object_references.find_latest_for_document(tenant_id, document_id)
        if reference is None:
            raise InvalidValue("document has no completed upload to ingest")
        assert_ingestible_content_type(reference.content_type)
        assert_ingestible_size(reference.size_bytes, max_bytes=self._max_ingest_bytes)

        # Integrity before decode: the bytes on storage must still be the bytes the upload hashed.
        # One pass: collect the chunks (the decode ladder needs the whole sequence) and hash them
        # incrementally, so the object is streamed from storage exactly once.
        parts = self._stream_and_verify(reference)
        original = b"".join(parts)
        # SG-2 (round-3 finding 20): the scan gates every persisting run, so a version already
        # persisted from these exact bytes was scanned once. A retry (crash replay, redelivery)
        # with the same bytes skips the rescan; the deterministic dedup check below confirms it.
        latest_version = self._canonical.latest_version(document_id)
        bytes_already_scanned = latest_version is not None and latest_version.original_sha256 == reference.sha256_hex
        if self._scanner is not None and not bytes_already_scanned:
            # SG-2 / ADR 0027 D4: the scan gates processing. Only an explicit clean verdict
            # continues; unavailable and infected both refuse before any decode or persistence.
            self._scanner.scan(original)

        if is_binary_content_type(reference.content_type):
            # Binary containers (DOCX now; EPUB/PDF next) never enter the decode ladder: their bytes
            # are the format, not a text encoding. The declared charset is accepted but unused
            # (ADR 0022 D2) — integrity was verified above, the bytes go to the binary extractor.
            result = self._binary_extractor.extract(original, content_type=reference.content_type)
            fallback_latin1 = False
        else:
            decoded = decode_original(original, processing.declared_charset)
            result = self._extractor.extract(decoded.text, content_type=reference.content_type)
            fallback_latin1 = decoded.fallback_latin1

        # `ready` promises readable content (CHECK section 2, finding: a book whose every chapter
        # is broken must never present token_count=0 as processed), so extraction that yields no
        # text at all is a failed ingestion for EVERY extractor — text and binary alike. Raising
        # here (after the extractor branch, before any persist or `ready` mark) lets the worker's
        # failure path record the readable reason through `mark_failed`; nothing is persisted.
        if not result.document.tokens:
            raise InvalidValue(
                "extraction produced no readable text (token_count=0) for this document: "
                "check that the source is not empty, DRM-protected, image-only, or entirely "
                "malformed, then re-upload or re-ingest readable content "
                f"(content type {reference.content_type}; "
                f"{len(result.report.unsupported_parts)} unsupported part(s), "
                f"{result.report.broken_chapters} broken chapter(s))"
            )

        # Persist FIRST, then mark ready: `ready` promises "a canonical version is persisted and
        # validated", so marking before persisting opened a window where a concurrent reader saw
        # `ready` but content answered 422 (found by the F9-05 load test, ADR 0051).
        outcome = self._persist_or_confirm(
            document_id=document_id,
            result=result,
            reference=reference,
            fallback_latin1=fallback_latin1,
            tenant_id=tenant_id,
            request_id=request_id,
            action="run_ingestion",
        )
        self._mark_ready(processing, job_id)
        return outcome

    def _persist_or_confirm(
        self,
        *,
        document_id: str,
        result: PipelineResult,
        reference: ObjectReference,
        fallback_latin1: bool,
        tenant_id: str,
        request_id: str | None,
        action: str,
        reason_suffix: str = "",
    ) -> IngestionOutcome:
        """Shared persistence tail of `run_ingestion` and `run_language_correction`.

        The deterministic dedup check confirms the latest version when the output is byte-identical
        for the same source bytes (F2-03's never-duplicate contract): same input, same canonical
        output, so a retry or a confirming correction can never add nodes or tokens. A changed
        declared charset that decodes differently produces different content and therefore persists
        as the next contiguous version. Returns the outcome either way.
        """
        document = result.document
        latest = self._canonical.latest_version(document_id)
        if (
            latest is not None
            and latest.original_sha256 == reference.sha256_hex
            and latest.document.to_json_bytes() == document.to_json_bytes()
        ):
            return IngestionOutcome(
                document_id=document_id,
                version=latest.version,
                skipped_persisting=True,
                language=document.language,
                token_count=len(document.tokens),
                fallback_latin1=fallback_latin1,
            )

        version = (latest.version if latest is not None else 0) + 1
        quality = derive_quality(result.report)
        self._canonical.save_version(
            document_id,
            document,
            version_id=self._identifiers.new_id(),
            version=version,
            original_sha256=reference.sha256_hex,
            created_at=self._clock.now(),
            quality_state=quality.state.value,
            quality_reasons=quality.reasons,
        )
        self._audit.record(
            action=action,
            outcome="allowed",
            reason=f"canonical version {version} persisted{reason_suffix}",
            actor_user_id=None,
            tenant_id=tenant_id,
            request_id=request_id,
            resource_type="document",
            resource_id=document_id,
        )
        return IngestionOutcome(
            document_id=document_id,
            version=version,
            skipped_persisting=False,
            language=document.language,
            token_count=len(document.tokens),
            fallback_latin1=fallback_latin1,
        )

    def _stream_and_verify(self, reference: ObjectReference) -> list[bytes]:
        """Stream the stored object once, verifying its digest against the reference (F2-03)."""
        digest = hashlib.sha256()
        parts: list[bytes] = []
        for chunk in self._storage.stream_object(bucket=self._bucket, key=reference.key, chunk_size=_STREAM_CHUNK_SIZE):
            digest.update(chunk)
            parts.append(chunk)
        if digest.hexdigest() != reference.sha256_hex:
            raise InvalidValue("stored object no longer matches its recorded digest; refusing to ingest")
        return parts

    def run_language_correction(
        self, *, tenant_id: str, document_id: str, language: str, request_id: str | None = None
    ) -> IngestionOutcome:
        """Re-extract the stored original with a language override and append the next version.

        Correction never mutates an existing version (ADR 0026 D4): the deterministic dedup check
        confirms the latest version when the corrected output is byte-identical, otherwise the
        result persists as the next contiguous version. The override extractors are composed here
        because the language override is per-correction, not per-deployment — a deliberate,
        documented layering exception for the application layer.
        """
        processing = self._processing.get(tenant_id, document_id)
        if processing is None:
            raise InvalidValue("ingestion has not been requested for this document")
        if processing.status is not DocumentProcessingStatus.READY:
            raise InvalidValue("correction requires a ready document")
        reference = self._object_references.find_latest_for_document(tenant_id, document_id)
        if reference is None:
            raise InvalidValue("document has no completed upload to ingest")
        parts = self._stream_and_verify(reference)
        override = PipelineConfig(language_override=language)
        if is_binary_content_type(reference.content_type):
            from app.adapters.routing_extractor import BinaryRoutingExtractor

            result = BinaryRoutingExtractor(config=override).extract(
                b"".join(parts), content_type=reference.content_type
            )
            fallback_latin1 = False
        else:
            from app.adapters.routing_extractor import RoutingExtractor

            decoded = decode_original(b"".join(parts), processing.declared_charset)
            result = RoutingExtractor(override).extract(decoded.text, content_type=reference.content_type)
            fallback_latin1 = decoded.fallback_latin1
        document = result.document

        latest = self._canonical.latest_version(document_id)
        if (
            latest is not None
            and latest.original_sha256 == reference.sha256_hex
            and latest.document.to_json_bytes() == document.to_json_bytes()
        ):
            # A correction that would produce exactly the latest content confirms it instead of
            # duplicating: the same never-duplicate contract as ingestion retries (F2-03).
            return IngestionOutcome(
                document_id=document_id,
                version=latest.version,
                skipped_persisting=True,
                language=document.language,
                token_count=len(document.tokens),
                fallback_latin1=fallback_latin1,
            )

        return self._persist_or_confirm(
            document_id=document_id,
            result=result,
            reference=reference,
            fallback_latin1=fallback_latin1,
            tenant_id=tenant_id,
            request_id=request_id,
            action="run_language_correction",
            reason_suffix=f" with language override {language}",
        )

    def mark_failed(
        self, *, document_id: str, tenant_id: str, error: str, job_id: str, request_id: str | None = None
    ) -> DocumentProcessing:
        """Record a bounded failure reason on the processing row; the state stays safe and resumable."""
        processing = self._processing.get(tenant_id, document_id)
        if processing is None:
            raise InvalidValue(f"ingestion state for document {document_id} does not exist")
        assert_transition(processing.status, DocumentProcessingStatus.FAILED)
        bounded = error if len(error) <= 500 else error[:497] + "..."
        updated = replace(
            processing,
            status=DocumentProcessingStatus.FAILED,
            last_error=bounded,
            last_job_id=job_id,
            updated_at=self._clock.now(),
        )
        self._processing.save(updated)
        self._audit.record(
            action="run_ingestion",
            outcome="denied",
            reason=bounded,
            actor_user_id=None,
            tenant_id=tenant_id,
            request_id=request_id,
            resource_type="document",
            resource_id=document_id,
        )
        return updated

    # ------------------------------------------------------------------ internals

    def _mark_ready(self, processing: DocumentProcessing, job_id: str) -> None:
        assert_transition(processing.status, DocumentProcessingStatus.READY)
        self._processing.save(
            replace(
                processing,
                status=DocumentProcessingStatus.READY,
                last_error=None,
                last_job_id=job_id,
                updated_at=self._clock.now(),
            )
        )

    def _owned_document(self, actor: Actor, document_id: str, *, request_id: str | None) -> Document:
        document = self._documents.get(actor.tenant_id, document_id)
        if document is None or document.owner_user_id != actor.user_id:
            self._audit.record(
                action="request_ingestion",
                outcome="denied",
                reason="document is absent or not owned by the actor",
                actor_user_id=actor.user_id,
                tenant_id=actor.tenant_id,
                request_id=request_id,
                resource_type="document",
                resource_id=document_id,
            )
            raise AuthorizationDenied()
        return document
