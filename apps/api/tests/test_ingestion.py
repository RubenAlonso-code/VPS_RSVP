"""The ingestion domain and service over in-memory adapters (package F2-03).

Hermetic unit tests: no database, no network, no broker. The tests pin:

- the decode ladder's honesty (BOM rungs, declared charset honored and failing loudly when wrong,
  strict UTF-8, flagged Latin-1 fallback),
- the closed processing-state machine and its refusals,
- the service's request path (ownership, content type, size, enqueue idempotency collapsing
  duplicates, charset override as the correction path),
- the run path (verify-then-decode-then-persist, version contiguity, the dedup contract that makes
  a retry unable to duplicate nodes or tokens, the bounded failure record).

Run with: `PYTHONPATH=apps/api .venv/bin/python -m pytest apps/api/tests/test_ingestion.py -q`
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from app.adapters.memory.audit import RecordingAuditLog
from app.adapters.memory.identity import FixedClock
from app.adapters.memory.jobs import InMemoryJobPublisher, InMemoryJobRepository
from app.adapters.memory.storage import InMemoryObjectStorage
from app.adapters.memory.uploads import (
    InMemoryDocumentProcessingRepository,
    InMemoryDocumentRepository,
    InMemoryObjectReferenceRepository,
)
from app.adapters.routing_extractor import BinaryRoutingExtractor, RoutingExtractor
from app.application.content import ContentService
from app.application.corrections import CorrectionService
from app.application.ingestion import IngestionService
from app.application.jobs import JobService
from app.application.ports import Clock, IdGenerator
from app.domain.authorization import Actor
from app.domain.canonical import CanonicalDocument, CanonicalToken, CanonicalVersionRecord
from app.domain.errors import AuthorizationDenied, InvalidValue
from app.domain.identity import Role
from app.domain.ingestion import (
    DocumentProcessing,
    DocumentProcessingStatus,
    assert_ingestible_size,
    assert_transition,
    decode_original,
)
from app.domain.jobs import JobStatus
from app.domain.uploads import Document, ObjectReference

BASE_TIME = datetime(2026, 10, 11, 12, 0, tzinfo=UTC)
TENANT = "11111111-1111-1111-1111-111111111111"
OWNER = "22222222-2222-2222-2222-222222222222"
OTHER_USER = "33333333-3333-3333-3333-333333333333"
DOCUMENT = "44444444-4444-4444-4444-444444444444"
BUCKET = "rsvp-private"
KEY = f"{TENANT}/uploads/{DOCUMENT}"

DEFAULT_ORIGINAL = "Informe de pruebas.\n\nSegundo párrafo.\n".encode()


def _actor(user_id: str = OWNER) -> Actor:
    return Actor(user_id=user_id, tenant_id=TENANT, role=Role.OWNER)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _seed_document(documents: InMemoryDocumentRepository) -> Document:
    document = Document(id=DOCUMENT, tenant_id=TENANT, owner_user_id=OWNER, title="Informe", created_at=BASE_TIME)
    documents.add(document)
    return document


def _seed_reference(
    references: InMemoryObjectReferenceRepository, data: bytes, content_type: str = "text/plain"
) -> ObjectReference:
    reference = ObjectReference(
        id=str(uuid.uuid4()),
        tenant_id=TENANT,
        bucket=BUCKET,
        key=KEY,
        size_bytes=len(data),
        content_type=content_type,
        sha256_hex=_sha256(data),
        upload_id=str(uuid.uuid4()),
        document_id=DOCUMENT,
        created_at=BASE_TIME,
    )
    references.add(reference)
    return reference


class RecordingCanonicalRepository:
    """An in-memory canonical repository that records what was persisted, for the dedup contract."""

    def __init__(self) -> None:
        self.saved: list[tuple[str, int, str]] = []
        self._versions: dict[tuple[str, int], CanonicalVersionRecord] = {}

    def save_version(
        self,
        document_id: str,
        document: CanonicalDocument,
        *,
        version_id: str,
        version: int,
        original_sha256: str,
        created_at: datetime,
        quality_state: str | None = None,
        quality_reasons: tuple[str, ...] = (),
    ) -> CanonicalVersionRecord:
        if (document_id, version) in self._versions:
            raise ValueError(f"version {version} of document {document_id} already exists")
        record = CanonicalVersionRecord(
            id=version_id,
            document_id=document_id,
            version=version,
            document=document,
            original_sha256=original_sha256,
            created_at=created_at,
            quality_state=quality_state,
            quality_reasons=quality_reasons,
        )
        self._versions[(document_id, version)] = record
        self.saved.append((document_id, version, original_sha256))
        return record

    def get_version(self, document_id: str, version: int) -> CanonicalVersionRecord | None:
        return self._versions.get((document_id, version))

    def get_version_by_id(self, document_id: str, version_id: str) -> CanonicalVersionRecord | None:
        try:
            uuid.UUID(version_id)
        except ValueError:
            return None
        for record in self._versions.values():
            if record.id == version_id and record.document_id == document_id:
                return record
        return None

    def latest_version(self, document_id: str) -> CanonicalVersionRecord | None:
        versions = [key[1] for key in self._versions if key[0] == document_id]
        return self._versions[(document_id, max(versions))] if versions else None

    def tokens_in_range(
        self, document_id: str, version: int, node_stable_id: str, *, first_ordinal: int, last_ordinal: int
    ) -> tuple[CanonicalToken, ...]:
        return ()


class _UuidIds:
    """The IdGenerator port with real uuid4 identifiers."""

    def new_id(self) -> str:
        return str(uuid.uuid4())


class IngestionWorld:
    """One composed service over in-memory adapters, plus the knobs each test turns."""

    def __init__(self, original: bytes = DEFAULT_ORIGINAL, *, content_type: str = "text/plain") -> None:
        self.documents = InMemoryDocumentRepository()
        self.references = InMemoryObjectReferenceRepository()
        self.processing = InMemoryDocumentProcessingRepository()
        self.canonical = RecordingCanonicalRepository()
        self.storage = InMemoryObjectStorage()
        self.audit = RecordingAuditLog()
        self.clock: Clock = FixedClock(start=BASE_TIME)
        self.identifiers: IdGenerator = _UuidIds()
        self.job_rows = InMemoryJobRepository()
        self.jobs = JobService(
            jobs=self.job_rows,
            publisher=InMemoryJobPublisher(),
            identifiers=self.identifiers,
            clock=self.clock,
            audit=self.audit,
        )
        self.service = IngestionService(
            documents=self.documents,
            object_references=self.references,
            processing=self.processing,
            canonical=self.canonical,  # type: ignore[arg-type] - the recording fake implements the port
            storage=self.storage,
            jobs=self.jobs,
            extractor=RoutingExtractor(),
            binary_extractor=BinaryRoutingExtractor(),
            identifiers=self.identifiers,
            clock=self.clock,
            audit=self.audit,  # type: ignore[arg-type] - the recording fake implements the port
            bucket=BUCKET,
            max_ingest_bytes=1024 * 1024,
        )
        self.original = original
        _seed_document(self.documents)
        self.storage.put_object(bucket=BUCKET, key=KEY, data=original, content_type=content_type)
        _seed_reference(self.references, original, content_type=content_type)

    def reseed_object(self, data: bytes) -> None:
        """Replace the stored object with new bytes, as a second upload would: new key, newest reference."""
        self.reseed_object_with_type(data, "text/plain")

    def content_service(self) -> ContentService:
        """A content service wired to the world's adapters, including source-preview storage."""
        return ContentService(
            documents=self.documents,
            canonical=self.canonical,  # type: ignore[arg-type] - the recording fake implements the port
            audit=self.audit,  # type: ignore[arg-type] - the recording fake implements the port
            object_references=self.references,
            storage=self.storage,
            bucket=BUCKET,
        )

    def correction_service(self) -> CorrectionService:
        """A correction service wired to the world's job queue and document repository."""
        return CorrectionService(jobs=self.jobs, documents=self.documents, audit=self.audit)  # type: ignore[arg-type] - the recording fake implements the port

    def reseed_object_with_type(self, data: bytes, content_type: str) -> None:
        """Replace the stored object with new bytes of a declared type: new key, newest reference."""
        key = f"{TENANT}/uploads/{uuid.uuid4()}"
        self.storage.put_object(bucket=BUCKET, key=key, data=data, content_type=content_type)
        reference = ObjectReference(
            id=str(uuid.uuid4()),
            tenant_id=TENANT,
            bucket=BUCKET,
            key=key,
            size_bytes=len(data),
            content_type=content_type,
            sha256_hex=_sha256(data),
            upload_id=str(uuid.uuid4()),
            document_id=DOCUMENT,
            created_at=BASE_TIME + timedelta(minutes=1),
        )
        self.references.add(reference)


@pytest.fixture()
def world() -> Iterator[IngestionWorld]:
    yield IngestionWorld()


# ------------------------------------------------------------------------------- decode ladder


def test_markdown_ingestion_routes_to_the_markdown_extractor(world: IngestionWorld) -> None:
    """A text/markdown upload ingests with the markdown path (ADR 0021): heading nodes survive."""
    markdown = b"# T\xc3\xadtulo\n\nP\xc3\xa1rrafo de prueba.\n"
    world.reseed_object_with_type(markdown, "text/markdown")
    requested = world.service.request_ingestion(actor=_actor(), document_id=DOCUMENT)
    world.jobs.claim(job_id=requested.job_id)
    outcome = world.service.run_ingestion(document_id=DOCUMENT, tenant_id=TENANT, job_id=requested.job_id)
    assert outcome.version == 1
    stored = world.canonical.latest_version(DOCUMENT)
    assert stored is not None
    node_types = [node.type.value for node in stored.document.nodes]
    assert "heading" in node_types
    assert any("Párrafo de prueba" in node.normalized_text for node in stored.document.nodes)


def test_unsupported_content_type_is_refused_before_any_state_changes(world: IngestionWorld) -> None:
    """A non-ingestible declared type is denied at request time, with no job and no persisted version."""
    world.reseed_object_with_type(b"PK archive bytes", "application/zip")
    with pytest.raises(InvalidValue, match="not ingestible"):
        world.service.request_ingestion(actor=_actor(), document_id=DOCUMENT)
    assert world.canonical.latest_version(DOCUMENT) is None


def test_router_refuses_a_broken_extractor_with_a_typed_error() -> None:
    """R3-assert-in-production-router (cleanup P1 item 10): a misbehaving adapter is refused
    with a typed error -- a production `assert` would vanish under python -O."""
    from app.domain.ingestion import TXT_CONTENT_TYPE

    router = RoutingExtractor()

    class Broken:
        def extract(self, text: str, content_type: str) -> object:
            return "not a pipeline result"

    router._instances[TXT_CONTENT_TYPE] = Broken()
    with pytest.raises(InvalidValue, match="did not produce a pipeline result"):
        router.extract("body", content_type="text/plain")


def test_decode_ladder_sniffs_boms_first() -> None:
    assert decode_original("\ufeffhola".encode("utf-8")).encoding == "utf-8-sig"
    utf16 = decode_original("hola".encode("utf-16"))
    assert utf16.bom_sniffed is True
    assert utf16.encoding == "utf-16"


def test_decode_ladder_prefers_strict_utf8_over_fallback() -> None:
    decoded = decode_original("pájaro".encode())
    assert decoded.encoding == "utf-8"
    assert decoded.fallback_latin1 is False


def test_decode_ladder_flags_the_latin1_fallback_and_stays_reversible() -> None:
    raw = "pájaro".encode("cp1252")
    decoded = decode_original(raw)
    assert decoded.fallback_latin1 is True
    assert decoded.encoding == "latin-1"
    # Latin-1 is byte-transparent: the original bytes are recoverable from the text.
    assert decoded.text.encode("latin-1") == raw


def test_declared_charset_is_honored_and_wins_over_the_ladder() -> None:
    raw = "café".encode("cp1252")
    decoded = decode_original(raw, declared_charset="cp1252")
    assert decoded.text == "café"
    assert decoded.declared_charset_used is True
    assert decoded.fallback_latin1 is False


def test_declared_charset_that_cannot_decode_fails_instead_of_guessing() -> None:
    # 0x81 has no cp1252 mapping: the declaration cannot decode, and the ladder refuses instead of
    # silently substituting another codec.
    with pytest.raises(InvalidValue, match="cannot decode"):
        decode_original(b"\x81rest", declared_charset="cp1252")


def test_a_wrong_but_decodable_declaration_wins_and_is_reversible() -> None:
    # cp1252 decodes almost every byte sequence, so a *wrong* declaration usually "succeeds" with
    # mojibake. That is the contract: an explicit declaration is an instruction, not a guess, and
    # reversibility keeps the bytes recoverable.
    raw = "pájaro".encode()
    decoded = decode_original(raw, declared_charset="cp1252")
    assert decoded.declared_charset_used is True
    assert decoded.text.encode("cp1252") == raw


def test_unknown_declared_charset_is_refused() -> None:
    with pytest.raises(InvalidValue, match="not one of"):
        decode_original(b"x", declared_charset="iso-2022-jp")


def test_content_type_and_size_policies() -> None:
    assert_ingestible_size(1, max_bytes=10)
    with pytest.raises(InvalidValue, match="exceeds the ingestion bound"):
        assert_ingestible_size(11, max_bytes=10)
    with pytest.raises(InvalidValue, match="not ingestible"):
        assert_ingestible_size(0, max_bytes=10)


# ------------------------------------------------------------------------------ state machine


def test_transition_vocabulary_is_closed() -> None:
    assert_transition(DocumentProcessingStatus.PENDING, DocumentProcessingStatus.PROCESSING)
    assert_transition(DocumentProcessingStatus.PENDING, DocumentProcessingStatus.PENDING)  # re-arm
    assert_transition(DocumentProcessingStatus.PROCESSING, DocumentProcessingStatus.READY)
    assert_transition(DocumentProcessingStatus.PROCESSING, DocumentProcessingStatus.FAILED)
    assert_transition(DocumentProcessingStatus.PROCESSING, DocumentProcessingStatus.PROCESSING)  # resume
    assert_transition(DocumentProcessingStatus.FAILED, DocumentProcessingStatus.PENDING)
    assert_transition(DocumentProcessingStatus.READY, DocumentProcessingStatus.PENDING)
    assert_transition(DocumentProcessingStatus.READY, DocumentProcessingStatus.PROCESSING)  # replay
    with pytest.raises(InvalidValue, match="cannot move"):
        assert_transition(DocumentProcessingStatus.PENDING, DocumentProcessingStatus.READY)
    with pytest.raises(InvalidValue, match="cannot move"):
        assert_transition(DocumentProcessingStatus.READY, DocumentProcessingStatus.FAILED)
    with pytest.raises(InvalidValue, match="cannot move"):
        assert_transition(DocumentProcessingStatus.FAILED, DocumentProcessingStatus.READY)


def test_processing_row_bounds_its_error_and_validates_its_charset() -> None:
    with pytest.raises(ValueError, match="last_error"):
        DocumentProcessing(
            document_id=DOCUMENT, tenant_id=TENANT, status=DocumentProcessingStatus.FAILED, last_error="x" * 501
        )
    with pytest.raises(ValueError, match="declared charset"):
        DocumentProcessing(
            document_id=DOCUMENT, tenant_id=TENANT, status=DocumentProcessingStatus.PENDING, declared_charset="big5"
        )


# ------------------------------------------------------------------------------ request path


def test_request_ingestion_queues_the_job_and_creates_the_state(world: IngestionWorld) -> None:
    requested = world.service.request_ingestion(actor=_actor(), document_id=DOCUMENT)
    assert requested.status is DocumentProcessingStatus.PENDING
    job = world.job_rows.get(requested.job_id)
    assert job is not None and job.status is JobStatus.QUEUED
    row = world.processing.get(TENANT, DOCUMENT)
    assert row is not None and row.status is DocumentProcessingStatus.PENDING
    assert row.last_job_id == requested.job_id


def test_request_ingestion_collapses_onto_the_same_bytes_job(world: IngestionWorld) -> None:
    first = world.service.request_ingestion(actor=_actor(), document_id=DOCUMENT)
    second = world.service.request_ingestion(actor=_actor(), document_id=DOCUMENT)
    assert second.job_id == first.job_id


def test_request_ingestion_requires_ownership(world: IngestionWorld) -> None:
    with pytest.raises(AuthorizationDenied):
        world.service.request_ingestion(actor=_actor(OTHER_USER), document_id=DOCUMENT)


def test_request_ingestion_refuses_non_text_declarations() -> None:
    zip_world = IngestionWorld(b"PK archive bytes", content_type="application/zip")
    with pytest.raises(InvalidValue, match="text/plain"):
        zip_world.service.request_ingestion(actor=_actor(), document_id=DOCUMENT)


def test_charset_override_is_the_correction_path(world: IngestionWorld) -> None:
    world.service.request_ingestion(actor=_actor(), document_id=DOCUMENT)
    corrected = world.service.request_ingestion(actor=_actor(), document_id=DOCUMENT, charset_override="cp1252")
    row = world.processing.get(TENANT, DOCUMENT)
    assert corrected.status is DocumentProcessingStatus.PENDING
    assert row is not None and row.declared_charset == "cp1252"


def test_unknown_charset_override_is_refused(world: IngestionWorld) -> None:
    with pytest.raises(InvalidValue, match="not one of"):
        world.service.request_ingestion(actor=_actor(), document_id=DOCUMENT, charset_override="big5")


def test_rerequest_of_already_ingested_bytes_is_a_no_op(world: IngestionWorld) -> None:
    requested = world.service.request_ingestion(actor=_actor(), document_id=DOCUMENT)
    world.jobs.claim(job_id=requested.job_id)
    world.service.run_ingestion(document_id=DOCUMENT, tenant_id=TENANT, job_id=requested.job_id)
    again = world.service.request_ingestion(actor=_actor(), document_id=DOCUMENT)
    assert again.status is DocumentProcessingStatus.READY
    assert again.job_id == requested.job_id
    # No new job: the collapse would have been a dead end, so the request short-circuits instead.
    assert len(world.canonical.saved) == 1


# ------------------------------------------------------------------------------ run path


def test_run_ingestion_persists_version_one_and_marks_ready(world: IngestionWorld) -> None:
    requested = world.service.request_ingestion(actor=_actor(), document_id=DOCUMENT)
    world.jobs.claim(job_id=requested.job_id)
    outcome = world.service.run_ingestion(document_id=DOCUMENT, tenant_id=TENANT, job_id=requested.job_id)
    assert outcome.version == 1
    assert outcome.skipped_persisting is False
    assert outcome.fallback_latin1 is False
    row = world.processing.get(TENANT, DOCUMENT)
    assert row is not None and row.status is DocumentProcessingStatus.READY
    stored = world.canonical.latest_version(DOCUMENT)
    assert stored is not None
    assert stored.original_sha256 == _sha256(world.original)
    # The pipeline's own product: the document exists, so the model's validators passed.
    assert stored.document.original_length == len(world.original)


def test_run_ingestion_persists_canonical_before_marking_ready(world: IngestionWorld) -> None:
    """Order contract: `ready` may only become visible after the canonical version is committed.

    Found by the F9-05 load test: the worker marked processing READY before persisting the
    canonical version, so a concurrent reader saw `ready` and then content 422
    ("document has no canonical versions yet") until the persistence transaction landed.
    """

    events: list[str] = []
    real_save_version = world.canonical.save_version

    def save_version_recorder(*args: object, **kwargs: object) -> object:
        events.append("save_version")
        return real_save_version(*args, **kwargs)  # type: ignore[arg-type]

    world.canonical.save_version = save_version_recorder  # type: ignore[method-assign]

    real_processing_save = world.processing.save

    def processing_save_recorder(processing: object) -> None:
        if processing.status.value == "ready":
            events.append("mark_ready")
        real_processing_save(processing)  # type: ignore[arg-type]

    world.processing.save = processing_save_recorder  # type: ignore[method-assign]

    requested = world.service.request_ingestion(actor=_actor(), document_id=DOCUMENT)
    world.jobs.claim(job_id=requested.job_id)
    world.service.run_ingestion(document_id=DOCUMENT, tenant_id=TENANT, job_id=requested.job_id)

    assert events == ["save_version", "mark_ready"]


def test_rerun_of_persisted_bytes_never_duplicates(world: IngestionWorld) -> None:
    requested = world.service.request_ingestion(actor=_actor(), document_id=DOCUMENT)
    world.jobs.claim(job_id=requested.job_id)
    world.service.run_ingestion(document_id=DOCUMENT, tenant_id=TENANT, job_id=requested.job_id)
    # Simulate the crash-replay: the same job runs again over the same bytes.
    outcome = world.service.run_ingestion(document_id=DOCUMENT, tenant_id=TENANT, job_id=requested.job_id)
    assert outcome.skipped_persisting is True
    assert outcome.version == 1
    assert len(world.canonical.saved) == 1


def test_changed_bytes_ingest_as_the_next_version(world: IngestionWorld) -> None:
    requested = world.service.request_ingestion(actor=_actor(), document_id=DOCUMENT)
    world.jobs.claim(job_id=requested.job_id)
    world.service.run_ingestion(document_id=DOCUMENT, tenant_id=TENANT, job_id=requested.job_id)

    new_bytes = b"Informe de pruebas revisado.\n\nContenido nuevo.\n"
    world.reseed_object(new_bytes)
    second = world.service.request_ingestion(actor=_actor(), document_id=DOCUMENT)
    assert second.job_id != requested.job_id  # different bytes: a different job, not a collapse
    world.jobs.claim(job_id=second.job_id)
    outcome = world.service.run_ingestion(document_id=DOCUMENT, tenant_id=TENANT, job_id=second.job_id)
    assert outcome.version == 2
    assert outcome.skipped_persisting is False


def test_digest_mismatch_refuses_to_ingest(world: IngestionWorld) -> None:
    requested = world.service.request_ingestion(actor=_actor(), document_id=DOCUMENT)
    world.jobs.claim(job_id=requested.job_id)
    # Bit rot between upload and ingestion: the object changed under the reference's hash.
    world.storage.put_object(bucket=BUCKET, key=KEY, data=b"tampered bytes", content_type="text/plain")
    with pytest.raises(InvalidValue, match="digest"):
        world.service.run_ingestion(document_id=DOCUMENT, tenant_id=TENANT, job_id=requested.job_id)
    row = world.processing.get(TENANT, DOCUMENT)
    assert row is not None and row.status is DocumentProcessingStatus.PROCESSING
    world.service.mark_failed(
        document_id=DOCUMENT,
        tenant_id=TENANT,
        error="ValueError: stored object no longer matches its recorded digest; refusing to ingest",
        job_id=requested.job_id,
    )
    row = world.processing.get(TENANT, DOCUMENT)
    assert row is not None and row.status is DocumentProcessingStatus.FAILED
    assert row.last_error is not None and "digest" in row.last_error


def test_declared_charset_rescues_a_fallback_decode() -> None:
    # cp1252 bytes with no declaration: the ladder flags the reversible Latin-1 fallback...
    cp1252_bytes = "Informe con \u20ac y año.\n".encode("cp1252")
    fallback_world = IngestionWorld(cp1252_bytes)
    first = fallback_world.service.request_ingestion(actor=_actor(), document_id=DOCUMENT)
    fallback_world.jobs.claim(job_id=first.job_id)
    outcome = fallback_world.service.run_ingestion(document_id=DOCUMENT, tenant_id=TENANT, job_id=first.job_id)
    assert outcome.fallback_latin1 is True
    # ...and the correction path re-decodes honestly into the next version.
    fallback_world.service.request_ingestion(actor=_actor(), document_id=DOCUMENT, charset_override="cp1252")
    row = fallback_world.processing.get(TENANT, DOCUMENT)
    assert row is not None and row.declared_charset == "cp1252"
    corrected_job = row.last_job_id
    assert corrected_job is not None
    fallback_world.jobs.claim(job_id=corrected_job)
    corrected = fallback_world.service.run_ingestion(document_id=DOCUMENT, tenant_id=TENANT, job_id=corrected_job)
    assert corrected.fallback_latin1 is False
    assert corrected.version == 2
    stored = fallback_world.canonical.get_version(DOCUMENT, 2)
    assert stored is not None
    assert any("\u20ac" in node.normalized_text for node in stored.document.nodes)


def test_extraction_with_no_text_fails_ingestion_with_a_readable_reason(world: IngestionWorld) -> None:
    """S2 (CHECK secciones 2 y 5): extraction that yields zero tokens — every chapter broken,
    an empty or whitespace-only source, an image-only PDF — must end `failed` with a readable,
    actionable reason, never `ready` with an empty document. The rule is generic: it sits after
    the extractor branch, so text and binary extractors are both covered."""
    world.reseed_object(b"   \n\t\n   ")
    requested = world.service.request_ingestion(actor=_actor(), document_id=DOCUMENT)
    world.jobs.claim(job_id=requested.job_id)
    with pytest.raises(InvalidValue, match="no readable text") as excinfo:
        world.service.run_ingestion(document_id=DOCUMENT, tenant_id=TENANT, job_id=requested.job_id)
    # The worker's failure path records this same reason through `mark_failed`: the document
    # ends `failed` with the readable message, never `ready`.
    world.service.mark_failed(
        document_id=DOCUMENT,
        tenant_id=TENANT,
        error=f"{type(excinfo.value).__name__}: {excinfo.value}",
        job_id=requested.job_id,
    )
    row = world.processing.get(TENANT, DOCUMENT)
    assert row is not None and row.status is DocumentProcessingStatus.FAILED
    assert row.last_error is not None and "no readable text" in row.last_error
    assert world.canonical.latest_version(DOCUMENT) is None
