"""The deletion and dedup use cases over the in-memory adapters (package F2-05).

Hermetic unit tests. The tests pin:

- the closed deletion state machine and its refusals,
- exact-byte dedup at upload completion: identical bytes in the same tenant share one stored object
  through reference counting, while ownership (content type, upload, document) never merges, and
  bytes in another tenant are invisible to the lookup,
- the deletion sweep's idempotence: a re-delivered job against a completed tombstone is an honest
  no-op that repeats the original report, and a failed step followed by a retry converges,
- reference-counted storage deletion: an object shared by two documents survives the first
  deletion and dies with the second,
- the tombstone's honesty: it outlives the document and distinguishes live removal from the
  asynchronous backup expiry.

The durable half — the real repository queries and migration 0007 — is proven by
`test_deletion_container.py` against real PostgreSQL.

Run with: `PYTHONPATH=apps/api .venv/bin/python -m pytest apps/api/tests/test_deletion.py -q`
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from datetime import timedelta

import pytest
from app.adapters.memory.audit import RecordingAuditLog
from app.adapters.memory.identity import CountingIdGenerator, FixedClock
from app.adapters.memory.jobs import InMemoryJobPublisher, InMemoryJobRepository
from app.adapters.memory.reading import InMemoryReadingRepository
from app.adapters.memory.storage import InMemoryObjectStorage
from app.adapters.memory.uploads import (
    InMemoryDocumentDeletionRepository,
    InMemoryDocumentProcessingRepository,
    InMemoryDocumentRepository,
    InMemoryObjectReferenceRepository,
    InMemoryUploadRepository,
)
from app.application.deletion import DeletionService
from app.application.jobs import JobService
from app.application.ports import ObjectStorage
from app.application.uploads import UploadService
from app.domain.authorization import Actor
from app.domain.canonical import (
    CanonicalDocument,
    CanonicalToken,
    CanonicalVersionRecord,
    CanonicalVersionSummary,
    NodeType,
    ParagraphNode,
    SourceSpan,
    build_canonical_document,
)
from app.domain.deletion import DeletionStatus, assert_transition
from app.domain.errors import AuthorizationDenied, InvalidValue
from app.domain.identity import Role
from app.domain.ingestion import DocumentProcessing, DocumentProcessingStatus
from app.domain.jobs import is_retry_eligible
from app.domain.reading import (
    ReadingEvent,
    ReadingEventType,
    ReadingMode,
    ReadingPosition,
    ReadingSession,
    TokenPosition,
)
from app.domain.uploads import (
    CommittedPart,
    ObjectReference,
    Upload,
    UploadStatus,
    upload_object_key,
)
from app.domain.uploads import (
    Document as DocumentModel,
)
from tests.helpers import BASE_TIME

BUCKET = "test-bucket"
TENANT = "11111111-1111-1111-1111-111111111111"
OTHER_TENANT = "99999999-9999-9999-9999-999999999999"
OWNER = "22222222-2222-2222-2222-222222222222"
STRANGER = "33333333-3333-3333-3333-333333333333"


def _actor(tenant_id: str = TENANT, user_id: str = OWNER) -> Actor:
    return Actor(user_id=user_id, tenant_id=tenant_id, role=Role.OWNER)


# --------------------------------------------------------------------------- domain: state machine


def test_transition_vocabulary_is_closed() -> None:
    assert_transition(DeletionStatus.PENDING, DeletionStatus.RUNNING)
    assert_transition(DeletionStatus.RUNNING, DeletionStatus.COMPLETED)
    assert_transition(DeletionStatus.RUNNING, DeletionStatus.FAILED)
    assert_transition(DeletionStatus.RUNNING, DeletionStatus.RUNNING)  # crash replay
    assert_transition(DeletionStatus.FAILED, DeletionStatus.RUNNING)  # retry
    with pytest.raises(InvalidValue, match="cannot move"):
        assert_transition(DeletionStatus.PENDING, DeletionStatus.COMPLETED)
    with pytest.raises(InvalidValue, match="cannot move"):
        assert_transition(DeletionStatus.COMPLETED, DeletionStatus.RUNNING)
    with pytest.raises(InvalidValue, match="cannot move"):
        assert_transition(DeletionStatus.PENDING, DeletionStatus.PENDING)


# --------------------------------------------------------------------------- dedup


@dataclass
class UploadWorld:
    """An upload service wired to in-memory adapters, with the dedup flag configurable."""

    service: UploadService
    documents: InMemoryDocumentRepository
    uploads: InMemoryUploadRepository
    object_references: InMemoryObjectReferenceRepository
    storage: InMemoryObjectStorage
    clock: FixedClock


def build_upload_world(*, dedup_enabled: bool) -> UploadWorld:
    documents = InMemoryDocumentRepository()
    uploads = InMemoryUploadRepository()
    object_references = InMemoryObjectReferenceRepository()
    storage = InMemoryObjectStorage()
    clock = FixedClock(BASE_TIME)
    service = UploadService(
        documents=documents,
        uploads=uploads,
        object_references=object_references,
        storage=storage,
        identifiers=CountingIdGenerator(),
        clock=clock,
        audit=RecordingAuditLog(),
        bucket=BUCKET,
        max_upload_bytes=1024,
        upload_ttl=timedelta(hours=1),
        presign_ttl=timedelta(minutes=15),
        part_size=256,
        dedup_enabled=dedup_enabled,
    )
    return UploadWorld(
        service=service,
        documents=documents,
        uploads=uploads,
        object_references=object_references,
        storage=storage,
        clock=clock,
    )


def upload_bytes(world: UploadWorld, actor: Actor, payload: bytes):
    """Create a document, start an upload, deposit one part, and complete it."""
    document = world.service.create_document(actor=actor, title="Documento")
    started = world.service.create_upload(
        actor=actor, document_id=document.id, content_type="text/plain", expected_size_bytes=len(payload)
    )
    key = upload_object_key(actor.tenant_id, started.upload.id)
    assert started.upload.storage_upload_id is not None
    etag = world.storage.simulate_uploaded_part(
        bucket=BUCKET, key=key, storage_upload_id=started.upload.storage_upload_id, part_number=1, data=payload
    )
    completed = world.service.complete_upload(
        actor=actor, upload_id=started.upload.id, parts=[CommittedPart(part_number=1, etag=etag)]
    )
    return completed, key


def test_dedup_shares_bytes_but_never_ownership() -> None:
    world = build_upload_world(dedup_enabled=True)
    actor = _actor()
    payload = b"identical bytes for dedup"

    first, _ = upload_bytes(world, actor, payload)
    second, second_key = upload_bytes(world, actor, payload)

    # One stored object backs both references; the assembled copy is gone.
    assert second.object_reference.key == first.object_reference.key
    assert world.storage.head_object(bucket=BUCKET, key=second_key) is None
    assert world.storage.head_object(bucket=BUCKET, key=first.object_reference.key) is not None
    # Ownership never merges: different documents, different uploads, same bytes.
    assert second.object_reference.document_id != first.object_reference.document_id
    assert second.object_reference.upload_id != first.object_reference.upload_id
    assert second.object_reference.sha256_hex == first.object_reference.sha256_hex


def test_dedup_lookup_never_crosses_tenants() -> None:
    world = build_upload_world(dedup_enabled=True)
    payload = b"tenant-isolated bytes"
    upload_bytes(world, _actor(), payload)
    other = _actor(tenant_id=OTHER_TENANT, user_id="88888888-8888-8888-8888-888888888888")

    second, second_key = upload_bytes(world, other, payload)

    # The other tenant's identical bytes get their own object: the lookup is tenant-scoped.
    assert second.object_reference.key == second_key
    assert world.storage.head_object(bucket=BUCKET, key=second_key) is not None


def test_dedup_disabled_keeps_one_object_per_upload() -> None:
    world = build_upload_world(dedup_enabled=False)
    actor = _actor()
    payload = b"same bytes, no dedup"
    first, _ = upload_bytes(world, actor, payload)
    second, second_key = upload_bytes(world, actor, payload)
    assert second.object_reference.key == second_key
    assert second.object_reference.key != first.object_reference.key


# --------------------------------------------------------------------------- deletion sweep


class FakeCanonicalRepository:
    """The canonical repository port over in-memory versions, recording purges."""

    def __init__(self) -> None:
        self._versions: dict[tuple[str, int], CanonicalVersionRecord] = {}

    def add(self, document_id: str, document: CanonicalDocument) -> CanonicalVersionRecord:
        version = max((key[1] for key in self._versions if key[0] == document_id), default=0) + 1
        record = CanonicalVersionRecord(
            id=str(uuid.uuid4()),
            document_id=document_id,
            version=version,
            document=document,
            original_sha256="c" * 64,
            created_at=BASE_TIME,
        )
        self._versions[(document_id, version)] = record
        return record

    def purge_document(self, document_id: str) -> tuple[int, int]:
        removed = [key for key in self._versions if key[0] == document_id]
        tokens = sum(len(self._versions[key].document.tokens) for key in removed)
        for key in removed:
            del self._versions[key]
        return (len(removed), tokens)

    # --- unused port surface, present so the service's typing holds
    def save_version(self, *args: object, **kwargs: object) -> CanonicalVersionRecord:  # pragma: no cover
        raise NotImplementedError

    def get_version(self, document_id: str, version: int) -> CanonicalVersionRecord | None:
        return self._versions.get((document_id, version))

    def latest_version(self, document_id: str) -> CanonicalVersionRecord | None:
        number = self.latest_version_number(document_id)
        return self._versions.get((document_id, number)) if number is not None else None

    def tokens_in_range(self, *args: object, **kwargs: object) -> tuple[CanonicalToken, ...]:  # pragma: no cover
        return ()

    def version_summary(self, document_id: str, version: int) -> CanonicalVersionSummary | None:
        record = self.get_version(document_id, version)
        if record is None:
            return None
        return CanonicalVersionSummary(
            version_id=record.id,
            version=record.version,
            schema_version=record.document.schema_version,
            language=record.document.language,
            node_count=len(record.document.nodes),
            token_count=len(record.document.tokens),
            original_sha256=record.original_sha256,
            created_at=record.created_at,
        )

    def latest_version_number(self, document_id: str) -> int | None:
        numbers = [key[1] for key in self._versions if key[0] == document_id]
        return max(numbers) if numbers else None

    def has_node(self, *args: object, **kwargs: object) -> bool:  # pragma: no cover
        return False

    def content_page(self, *args: object, **kwargs: object):  # pragma: no cover
        return None


class FlakyStorage(InMemoryObjectStorage):
    """An object storage whose `delete_object` fails the first N times: retry convergence."""

    def __init__(self, failures_before_success: int) -> None:
        super().__init__()
        self._remaining_failures = failures_before_success

    def delete_object(self, *, bucket: str, key: str) -> None:
        if self._remaining_failures > 0:
            self._remaining_failures -= 1
            raise RuntimeError("storage delete transient failure")
        super().delete_object(bucket=bucket, key=key)


@dataclass
class DeletionWorld:
    """One deletion service over in-memory adapters, with seeded content to delete."""

    service: DeletionService
    documents: InMemoryDocumentRepository
    uploads: InMemoryUploadRepository
    object_references: InMemoryObjectReferenceRepository
    processing: InMemoryDocumentProcessingRepository
    canonical: FakeCanonicalRepository
    reading: InMemoryReadingRepository
    deletions: InMemoryDocumentDeletionRepository
    storage: ObjectStorage
    jobs: JobService
    document_id: str


def build_deletion_world(*, storage: ObjectStorage | None = None) -> DeletionWorld:
    documents = InMemoryDocumentRepository()
    uploads = InMemoryUploadRepository()
    object_references = InMemoryObjectReferenceRepository()
    processing = InMemoryDocumentProcessingRepository()
    canonical = FakeCanonicalRepository()
    reading = InMemoryReadingRepository()
    deletions = InMemoryDocumentDeletionRepository()
    resolved_storage = storage if storage is not None else InMemoryObjectStorage()
    audit = RecordingAuditLog()
    clock = FixedClock(BASE_TIME)
    identifiers = CountingIdGenerator()
    jobs = JobService(
        jobs=InMemoryJobRepository(),
        publisher=InMemoryJobPublisher(),
        identifiers=identifiers,
        clock=clock,
        audit=audit,
    )
    service = DeletionService(
        documents=documents,
        uploads=uploads,
        object_references=object_references,
        processing=processing,
        canonical=canonical,
        reading=reading,
        deletions=deletions,
        storage=resolved_storage,
        jobs=jobs,
        identifiers=identifiers,
        clock=clock,
        audit=audit,
        bucket=BUCKET,
    )
    document_id = "44444444-4444-4444-4444-444444444444"
    documents.add(
        DocumentModel(id=document_id, tenant_id=TENANT, owner_user_id=OWNER, title="Informe", created_at=BASE_TIME)
    )
    return DeletionWorld(
        service=service,
        documents=documents,
        uploads=uploads,
        object_references=object_references,
        processing=processing,
        canonical=canonical,
        reading=reading,
        deletions=deletions,
        storage=resolved_storage,
        jobs=jobs,
        document_id=document_id,
    )


def _seed_content(world: DeletionWorld, *, reference_key: str | None = None) -> ObjectReference:
    """Seed one canonical version, one reference, one processing row, and one upload row."""
    nodes = (
        ParagraphNode(
            type=NodeType.PARAGRAPH,
            stable_id="",
            ordinal=0,
            span=SourceSpan(start=0, end=9),
            original_text="contenido",
            normalized_text="contenido",
        ),
    )
    document = build_canonical_document(language="es", original_length=100, nodes=nodes)
    world.canonical.add(world.document_id, document)
    world.processing.add(
        DocumentProcessing(
            document_id=world.document_id,
            tenant_id=TENANT,
            status=DocumentProcessingStatus.READY,
            declared_charset=None,
            last_error=None,
            last_job_id=None,
            updated_at=BASE_TIME,
        )
    )
    reference = ObjectReference(
        id=str(uuid.uuid4()),
        tenant_id=TENANT,
        bucket=BUCKET,
        key=reference_key or f"{TENANT}/uploads/obj-1",
        size_bytes=9,
        content_type="text/plain",
        sha256_hex="d" * 64,
        upload_id=None,
        document_id=world.document_id,
        created_at=BASE_TIME,
    )
    world.object_references.add(reference)
    world.uploads.add(
        Upload(
            id=str(uuid.uuid4()),
            tenant_id=TENANT,
            document_id=world.document_id,
            owner_user_id=OWNER,
            status=UploadStatus.COMPLETED,
            content_type="text/plain",
            expected_size_bytes=9,
            bytes_received=9,
            part_numbers=(),
            storage_upload_id=None,
            created_at=BASE_TIME,
            expires_at=BASE_TIME,
            completed_at=BASE_TIME,
        )
    )
    return reference


def test_request_records_a_pending_tombstone_and_enqueues_the_sweep() -> None:
    world = build_deletion_world()
    requested = world.service.request_deletion(actor=_actor(), document_id=world.document_id)
    assert requested.status is DeletionStatus.PENDING
    assert requested.job_id is not None
    tombstone = world.service.describe_deletion(actor=_actor(), document_id=world.document_id)
    assert tombstone.status is DeletionStatus.PENDING
    # A repeat request collapses onto the same job: the tombstone does not move.
    again = world.service.request_deletion(actor=_actor(), document_id=world.document_id)
    assert again.job_id == requested.job_id


def _seed_reading(world: DeletionWorld) -> None:
    """Seed one session, one event, and one position on the world's document (F3-04 rows)."""
    now = BASE_TIME
    world.reading.register_session(
        ReadingSession(
            document_id=world.document_id,
            tenant_id=TENANT,
            session_id="sesion-1",
            device_id="dev-1",
            mode=ReadingMode.RSVP,
            created_at=now,
        )
    )
    world.reading.ingest_events(
        [
            ReadingEvent(
                document_id=world.document_id,
                tenant_id=TENANT,
                session_id="sesion-1",
                device_id="dev-1",
                event_id="evento-1",
                seq=1,
                type=ReadingEventType.PLAYBACK_STARTED,
                occurred_at=now,
            )
        ],
        recorded_at=now,
    )
    world.reading.upsert_position(
        ReadingPosition(
            document_id=world.document_id,
            tenant_id=TENANT,
            device_id="dev-1",
            position=TokenPosition(version=1, node_stable_id="n1", token_ordinal=0, mode=ReadingMode.RSVP),
            updated_at=now,
        )
    )


def test_request_denial_is_fixed_and_deterministic() -> None:
    world = build_deletion_world()
    stranger = _actor(user_id=STRANGER)
    with pytest.raises(AuthorizationDenied):
        world.service.request_deletion(actor=stranger, document_id=world.document_id)
    with pytest.raises(AuthorizationDenied):
        world.service.describe_deletion(actor=stranger, document_id=world.document_id)


def test_sweep_purges_everything_and_finalizes_the_report() -> None:
    world = build_deletion_world()
    reference = _seed_content(world)
    # Reading data (F3-04) is part of the document: sessions, events, and positions must go with it,
    # or the FK from reading_positions to documents refuses the delete (caught by the F3-06 E2E).
    _seed_reading(world)
    world.storage.put_object(bucket=BUCKET, key=reference.key, data=b"contenido", content_type="text/plain")
    requested = world.service.request_deletion(actor=_actor(), document_id=world.document_id)
    assert requested.job_id is not None

    report = world.service.run_deletion(document_id=world.document_id, tenant_id=TENANT, job_id=requested.job_id)

    assert report.canonical_versions_deleted == 1
    assert report.references_deleted == 1
    assert report.objects_deleted == 1
    assert report.objects_deferred == 0
    assert report.uploads_deleted == 1
    assert report.reading_rows_deleted == 3
    assert report.backups_pending is True
    # The document and its rows are really gone; the tombstone survives and is completed.
    assert world.documents.get(TENANT, world.document_id) is None
    assert world.processing.get(TENANT, world.document_id) is None
    assert world.canonical.get_version(world.document_id, 1) is None
    assert world.storage.head_object(bucket=BUCKET, key=reference.key) is None
    tombstone = world.deletions.get(TENANT, world.document_id)
    assert tombstone is not None and tombstone.status is DeletionStatus.COMPLETED
    assert tombstone.report is not None and tombstone.report == report


def test_sweep_never_deletes_a_shared_object_prematurely() -> None:
    world = build_deletion_world()
    reference = _seed_content(world)
    world.storage.put_object(bucket=BUCKET, key=reference.key, data=b"contenido", content_type="text/plain")
    # A second document in the same tenant shares the stored object (dedup refcount).
    other_document = "55555555-5555-5555-5555-555555555555"
    world.documents.add(
        DocumentModel(id=other_document, tenant_id=TENANT, owner_user_id=OWNER, title="Vecino", created_at=BASE_TIME)
    )
    world.object_references.add(
        ObjectReference(
            id=str(uuid.uuid4()),
            tenant_id=TENANT,
            bucket=BUCKET,
            key=reference.key,
            size_bytes=9,
            content_type="text/plain",
            sha256_hex="d" * 64,
            upload_id=None,
            document_id=other_document,
            created_at=BASE_TIME,
        )
    )

    requested = world.service.request_deletion(actor=_actor(), document_id=world.document_id)
    assert requested.job_id is not None
    report = world.service.run_deletion(document_id=world.document_id, tenant_id=TENANT, job_id=requested.job_id)

    # The shared object is deferred, not deleted: the surviving reference still names it.
    assert report.objects_deferred == 1
    assert report.objects_deleted == 0
    assert world.storage.head_object(bucket=BUCKET, key=reference.key) is not None
    # The other document is untouched.
    assert world.documents.get(TENANT, other_document) is not None


def test_sweep_is_idempotent_across_a_completed_run() -> None:
    world = build_deletion_world()
    reference = _seed_content(world)
    world.storage.put_object(bucket=BUCKET, key=reference.key, data=b"contenido", content_type="text/plain")
    requested = world.service.request_deletion(actor=_actor(), document_id=world.document_id)
    assert requested.job_id is not None
    first = world.service.run_deletion(document_id=world.document_id, tenant_id=TENANT, job_id=requested.job_id)

    # A re-delivered job against the completed tombstone is an honest no-op that repeats the
    # original report: the report — not the broker — is the authority for what happened.
    second = world.service.run_deletion(document_id=world.document_id, tenant_id=TENANT, job_id=requested.job_id)
    assert second == first
    tombstone = world.deletions.get(TENANT, world.document_id)
    assert tombstone is not None and tombstone.status is DeletionStatus.COMPLETED


def test_the_tombstone_stays_readable_after_the_document_is_gone() -> None:
    """The documented poll contract: GET deletion works once the document row is gone (R3 fix)."""
    world = build_deletion_world()
    reference = _seed_content(world)
    world.storage.put_object(bucket=BUCKET, key=reference.key, data=b"contenido", content_type="text/plain")
    requested = world.service.request_deletion(actor=_actor(), document_id=world.document_id)
    assert requested.job_id is not None
    world.service.run_deletion(document_id=world.document_id, tenant_id=TENANT, job_id=requested.job_id)
    # The document row is gone, and the tombstone is still readable by its requester.
    assert world.documents.get(TENANT, world.document_id) is None
    tombstone = world.service.describe_deletion(actor=_actor(), document_id=world.document_id)
    assert tombstone.status is DeletionStatus.COMPLETED
    assert tombstone.report is not None


def test_describe_deletion_denial_is_fixed_when_the_document_is_gone() -> None:
    """A stranger cannot read the tombstone after the document is gone: fixed denial, not 404."""
    world = build_deletion_world()
    reference = _seed_content(world)
    world.storage.put_object(bucket=BUCKET, key=reference.key, data=b"contenido", content_type="text/plain")
    requested = world.service.request_deletion(actor=_actor(), document_id=world.document_id)
    assert requested.job_id is not None
    world.service.run_deletion(document_id=world.document_id, tenant_id=TENANT, job_id=requested.job_id)
    with pytest.raises(AuthorizationDenied):
        world.service.describe_deletion(actor=_actor(user_id=STRANGER), document_id=world.document_id)


def test_deleting_a_deleted_document_is_a_completed_noop_after_the_row_is_gone() -> None:
    """The idempotent no-op survives the deletion: the tombstone resolves the request (R3 fix)."""
    world = build_deletion_world()
    reference = _seed_content(world)
    world.storage.put_object(bucket=BUCKET, key=reference.key, data=b"contenido", content_type="text/plain")
    requested = world.service.request_deletion(actor=_actor(), document_id=world.document_id)
    assert requested.job_id is not None
    world.service.run_deletion(document_id=world.document_id, tenant_id=TENANT, job_id=requested.job_id)

    again = world.service.request_deletion(actor=_actor(), document_id=world.document_id)

    assert again.status is DeletionStatus.COMPLETED
    assert again.job_id == requested.job_id
    # The no-op re-enqueued nothing: the sweep's canonical state is untouched.
    assert world.canonical.get_version(world.document_id, 1) is None


def test_a_failed_tombstone_with_the_document_still_present_refuses_the_reenqueue() -> None:
    """FAILED with the document row alive keeps the actionable dead-job refusal.

    In the real flow the tombstone and the job fail together, so the refusal needs the job dead:
    the test exhausts its attempts the way the worker would.
    """
    world = build_deletion_world()
    _seed_content(world)
    requested = world.service.request_deletion(actor=_actor(), document_id=world.document_id)
    assert requested.job_id is not None
    job = world.jobs.claim(job_id=requested.job_id, request_id=None)
    while True:
        job = world.jobs.fail(job_id=job.id, error="forced failure", request_id=None)
        if not is_retry_eligible(job):
            break
        world.jobs.retry(job_id=job.id, request_id=None)
        job = world.jobs.claim(job_id=job.id, request_id=None)
    existing = world.deletions.get(TENANT, world.document_id)
    assert existing is not None
    failed_tombstone = replace(existing, status=DeletionStatus.FAILED, last_error="forced failure")
    world.deletions.save(failed_tombstone)

    with pytest.raises(InvalidValue, match="ended in dead"):
        world.service.request_deletion(actor=_actor(), document_id=world.document_id)


def test_a_failed_tombstone_with_the_document_gone_reports_the_failure_honestly() -> None:
    """A FAILED tombstone whose document row is gone reports `failed`; no phantom re-enqueue."""
    flaky = FlakyStorage(failures_before_success=1)
    world = build_deletion_world(storage=flaky)
    reference = _seed_content(world)
    world.storage.put_object(bucket=BUCKET, key=reference.key, data=b"contenido", content_type="text/plain")
    requested = world.service.request_deletion(actor=_actor(), document_id=world.document_id)
    assert requested.job_id is not None
    with pytest.raises(RuntimeError, match="transient failure"):
        world.service.run_deletion(document_id=world.document_id, tenant_id=TENANT, job_id=requested.job_id)
    tombstone = world.deletions.get(TENANT, world.document_id)
    assert tombstone is not None and tombstone.status is DeletionStatus.FAILED

    # The retry converges (the honest orphan-object limitation is pinned by the convergence test).
    world.service.run_deletion(document_id=world.document_id, tenant_id=TENANT, job_id=requested.job_id)
    # After the retry the document row is gone; a re-request reports the tombstone's final state.
    again = world.service.request_deletion(actor=_actor(), document_id=world.document_id)
    assert again.status is DeletionStatus.COMPLETED


def test_a_failing_step_marks_failed_and_the_retry_converges() -> None:
    flaky = FlakyStorage(failures_before_success=1)
    world = build_deletion_world(storage=flaky)
    reference = _seed_content(world)
    world.storage.put_object(bucket=BUCKET, key=reference.key, data=b"contenido", content_type="text/plain")
    requested = world.service.request_deletion(actor=_actor(), document_id=world.document_id)
    assert requested.job_id is not None

    with pytest.raises(RuntimeError, match="transient failure"):
        world.service.run_deletion(document_id=world.document_id, tenant_id=TENANT, job_id=requested.job_id)
    tombstone = world.deletions.get(TENANT, world.document_id)
    assert tombstone is not None and tombstone.status is DeletionStatus.FAILED
    assert tombstone.last_error is not None and "transient" in tombstone.last_error

    # The retry: canonical rows are already gone, the reference row is gone (it was removed before
    # the storage failure), and the storage delete now succeeds. The report records what THIS sweep
    # did; the tombstone completes.
    report = world.service.run_deletion(document_id=world.document_id, tenant_id=TENANT, job_id=requested.job_id)
    assert report.references_deleted == 0
    assert report.canonical_versions_deleted == 0
    tombstone = world.deletions.get(TENANT, world.document_id)
    assert tombstone is not None and tombstone.status is DeletionStatus.COMPLETED
    # The storage object is NOT removed by the retry: the reference row was deleted before the
    # storage failure, so the retry finds nothing to delete. This is the sweep's documented honest
    # limitation (the DeletionService docstring and ADR 0019): metadata always converges —
    # tombstone, canonical rows, references, uploads, document — but an object orphaned by a crash
    # between the reference-row delete and the storage delete is not re-discovered; the object
    # remains unreachable by any surviving row and backup expiry is the final backstop.
