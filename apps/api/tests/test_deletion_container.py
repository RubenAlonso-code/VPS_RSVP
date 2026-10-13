#!/usr/bin/env python3
"""Container tests for deletion and dedup foundations against real PostgreSQL (package F2-05).

Following the `test_canonical_persistence.py` throwaway-database pattern: executed inside the API
container against real PostgreSQL (`make test-deletion` mounts apps/api and runs this file), and
SKIPPED in the hermetic unit gate when no `DATABASE_URL` is configured. Storage stays the in-memory
adapter on purpose: its contract is proven by `make test-storage`, and what needs a real database
is the durable half of the deletion contract:

- migration 0007 accepts the `delete_document` job type and creates the tombstone table that
  outlives the document (no foreign key back to it),
- the sweep's reference-counted removal is honest against real reference rows: an object shared
  by two documents survives the first deletion and dies with the second,
- object/database consistency: after a completed sweep every owned row (document, processing
  state, references, uploads, canonical versions) is really gone and the tombstone remains,
- a failing step marks the tombstone `failed` durably, and the retry converges to `completed`
  against real rows.

Run with: `PYTHONPATH=apps/api .venv/bin/python -m pytest apps/api/tests/test_deletion_container.py -q`
(skips without DATABASE_URL, as the hermetic gate expects).
"""

from __future__ import annotations

import os
import sys
import unittest
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

# When run as a script, sys.path[0] is tests/, so the app package would not be importable.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from app.adapters.canonical_repos import SqlAlchemyCanonicalRepository
from app.adapters.memory.audit import RecordingAuditLog
from app.adapters.memory.identity import FixedClock
from app.adapters.memory.jobs import InMemoryJobPublisher
from app.adapters.memory.storage import InMemoryObjectStorage
from app.adapters.sqlalchemy_repos import (
    SqlAlchemyDocumentDeletionRepository,
    SqlAlchemyDocumentProcessingRepository,
    SqlAlchemyDocumentRepository,
    SqlAlchemyJobRepository,
    SqlAlchemyObjectReferenceRepository,
    SqlAlchemyReadingRepository,
    SqlAlchemyTenantRepository,
    SqlAlchemyUploadRepository,
    SqlAlchemyUserRepository,
)
from app.application.deletion import DeletionService
from app.application.jobs import JobService
from app.application.ports import ObjectStorage
from app.domain.authorization import Actor
from app.domain.canonical import (
    NodeType,
    ParagraphNode,
    SourceSpan,
    build_canonical_document,
)
from app.domain.deletion import DeletionStatus
from app.domain.identity import Role, Tenant, User, UserStatus
from app.domain.ingestion import DocumentProcessing, DocumentProcessingStatus
from app.domain.jobs import JobType
from app.domain.uploads import Document, ObjectReference, Upload, UploadStatus
from sqlalchemy.engine import make_url

API_ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS_DIR = API_ROOT / "migrations"
MAINTENANCE_DATABASE = "postgres"
BASE_TIME = datetime(2026, 10, 11, 12, 0, tzinfo=UTC)
BUCKET = "rsvp-private"


def _database_url() -> str | None:
    return os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL") or None


class ThrowawayDatabase:
    """The `test_schema` throwaway-database pattern, self-contained for this module."""

    def __init__(self, base_url: str) -> None:
        self._base_url = base_url
        self.name = f"rsvp_delete_test_{os.getpid()}_{uuid.uuid4().hex[:8]}"
        self._admin_engine = sa.create_engine(
            make_url(base_url).set(database=MAINTENANCE_DATABASE).render_as_string(hide_password=False)
        )
        self._execute_admin(f'DROP DATABASE IF EXISTS "{self.name}"')
        self._execute_admin(f'CREATE DATABASE "{self.name}"')

    @property
    def url(self) -> str:
        return make_url(self._base_url).set(database=self.name).render_as_string(hide_password=False)

    def drop(self) -> None:
        self._execute_admin(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = :name AND pid <> pg_backend_pid()",
            {"name": self.name},
        )
        self._execute_admin(f'DROP DATABASE IF EXISTS "{self.name}"')
        self._admin_engine.dispose()

    def _execute_admin(self, statement: str, parameters: dict[str, str] | None = None) -> None:
        with self._admin_engine.connect() as connection:
            # CREATE/DROP DATABASE cannot run inside a transaction; autocommit is required.
            connection = connection.execution_options(isolation_level="AUTOCOMMIT")
            connection.execute(sa.text(statement), parameters or {})


@contextmanager
def _alembic_config(database_url: str) -> Iterator[Config]:
    """A programmatic Alembic configuration aimed at the mounted migrations and the throwaway DB.

    `migrations/env.py` ignores `sqlalchemy.url` and reads the `DATABASE_URL` environment variable,
    so the variable is swapped for the duration of the run and restored afterwards.
    """
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    config.set_main_option("sqlalchemy.url", database_url)
    previous = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = database_url
    try:
        yield config
    finally:
        if previous is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous


def _configured() -> bool:
    url = _database_url()
    if url is None:
        return False
    try:
        admin = sa.create_engine(make_url(url).set(database=MAINTENANCE_DATABASE).render_as_string(hide_password=False))
        with admin.connect() as connection:
            connection.execute(sa.text("SELECT 1"))
        admin.dispose()
        return True
    except Exception:
        return False


class _UuidIds:
    """The IdGenerator port with real uuid4 identifiers."""

    def new_id(self) -> str:
        return str(uuid.uuid4())


class FailingOnceStorage(InMemoryObjectStorage):
    """Storage whose `delete_object` fails the first time: the partial-deletion retry path."""

    def __init__(self) -> None:
        super().__init__()
        self.failed = False

    def delete_object(self, *, bucket: str, key: str) -> None:
        if not self.failed:
            self.failed = True
            raise RuntimeError("storage delete transient failure")
        super().delete_object(bucket=bucket, key=key)


@unittest.skipUnless(_configured(), "a reachable PostgreSQL via TEST_DATABASE_URL or DATABASE_URL is required")
class DeletionContainerTest(unittest.TestCase):
    db: ThrowawayDatabase | None = None
    engine: sa.Engine | None = None
    tenant_id: str = ""
    user_id: str = ""

    @classmethod
    def setUpClass(cls) -> None:
        assert _database_url() is not None
        cls.db = ThrowawayDatabase(_database_url())  # type: ignore[arg-type]
        with _alembic_config(cls.db.url) as config:
            command.upgrade(config, "head")
        cls.engine = sa.create_engine(cls.db.url)

        tenants = SqlAlchemyTenantRepository(cls.engine)
        users = SqlAlchemyUserRepository(cls.engine)
        tenant = Tenant(id=str(uuid.uuid4()), slug="delete-test", created_at=BASE_TIME)
        tenants.add(tenant)
        user = User(
            id=str(uuid.uuid4()),
            tenant_id=tenant.id,
            email="delete@example.invalid",
            display_name="Deletion Tester",
            role=Role.OWNER,
            status=UserStatus.ACTIVE,
            created_at=BASE_TIME,
        )
        users.add(user)
        cls.tenant_id = tenant.id
        cls.user_id = user.id

    @classmethod
    def tearDownClass(cls) -> None:
        if cls.engine is not None:
            cls.engine.dispose()
        if cls.db is not None:
            cls.db.drop()

    # ------------------------------------------------------------------ composition helpers

    def _world(self, *, storage: ObjectStorage | None = None) -> tuple[DeletionService, InMemoryObjectStorage]:
        """One composed service against the real database; storage injectable for fault tests."""
        assert self.engine is not None
        documents = SqlAlchemyDocumentRepository(self.engine)
        uploads = SqlAlchemyUploadRepository(self.engine)
        references = SqlAlchemyObjectReferenceRepository(self.engine)
        processing = SqlAlchemyDocumentProcessingRepository(self.engine)
        canonical = SqlAlchemyCanonicalRepository(self.engine)
        reading = SqlAlchemyReadingRepository(self.engine)
        deletions = SqlAlchemyDocumentDeletionRepository(self.engine)
        resolved_storage = storage if storage is not None else InMemoryObjectStorage()
        audit = RecordingAuditLog()
        clock = FixedClock(start=BASE_TIME)
        identifiers = _UuidIds()
        jobs = JobService(
            jobs=SqlAlchemyJobRepository(self.engine),
            publisher=InMemoryJobPublisher(),
            identifiers=identifiers,
            clock=clock,
            audit=audit,
        )
        service = DeletionService(
            documents=documents,
            uploads=uploads,
            object_references=references,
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
        return service, resolved_storage

    def _actor(self) -> Actor:
        return Actor(user_id=self.user_id, tenant_id=self.tenant_id, role=Role.OWNER)

    def _add_document(self, title: str) -> str:
        assert self.engine is not None
        document_id = str(uuid.uuid4())
        SqlAlchemyDocumentRepository(self.engine).add(
            Document(
                id=document_id,
                tenant_id=self.tenant_id,
                owner_user_id=self.user_id,
                title=title,
                created_at=BASE_TIME,
            )
        )
        return document_id

    def _seed_version(self, document_id: str) -> None:
        assert self.engine is not None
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
        SqlAlchemyCanonicalRepository(self.engine).save_version(
            document_id,
            document,
            version_id=str(uuid.uuid4()),
            version=1,
            original_sha256="c" * 64,
            created_at=BASE_TIME,
        )

    def _seed_processing(self, document_id: str) -> None:
        assert self.engine is not None
        SqlAlchemyDocumentProcessingRepository(self.engine).add(
            DocumentProcessing(
                document_id=document_id,
                tenant_id=self.tenant_id,
                status=DocumentProcessingStatus.READY,
                declared_charset=None,
                last_error=None,
                last_job_id=None,
                updated_at=BASE_TIME,
            )
        )

    def _seed_upload(self, document_id: str, upload_id: str) -> None:
        assert self.engine is not None
        SqlAlchemyUploadRepository(self.engine).add(
            Upload(
                id=upload_id,
                tenant_id=self.tenant_id,
                document_id=document_id,
                owner_user_id=self.user_id,
                status=UploadStatus.COMPLETED,
                content_type="text/plain",
                expected_size_bytes=9,
                bytes_received=9,
                part_numbers=(1,),
                storage_upload_id=None,
                created_at=BASE_TIME,
                expires_at=BASE_TIME,
                completed_at=BASE_TIME,
            )
        )

    def _seed_reference(self, document_id: str, key: str, upload_id: str | None) -> ObjectReference:
        assert self.engine is not None
        reference = ObjectReference(
            id=str(uuid.uuid4()),
            tenant_id=self.tenant_id,
            bucket=BUCKET,
            key=key,
            size_bytes=9,
            content_type="text/plain",
            sha256_hex="d" * 64,
            upload_id=upload_id,
            document_id=document_id,
            created_at=BASE_TIME,
        )
        SqlAlchemyObjectReferenceRepository(self.engine).add(reference)
        return reference

    def _seed_document_with_content(self, title: str, key: str, storage: InMemoryObjectStorage) -> str:
        """One document with a canonical version, processing row, upload row, reference, and object."""
        document_id = self._add_document(title)
        self._seed_version(document_id)
        self._seed_processing(document_id)
        upload_id = str(uuid.uuid4())
        self._seed_upload(document_id, upload_id)
        self._seed_reference(document_id, key=key, upload_id=upload_id)
        storage.put_object(bucket=BUCKET, key=key, data=b"contenido", content_type="text/plain")
        return document_id

    # ------------------------------------------------------------------ tests

    def test_shared_reference_survives_one_deletion_and_dies_with_the_second(self) -> None:
        service, storage = self._world()
        key = f"{self.tenant_id}/uploads/shared-{uuid.uuid4()}"
        document_a = self._seed_document_with_content("A — shard owner", key, storage)
        document_b = self._seed_document_with_content("B — shard owner", key, storage)

        requested_a = service.request_deletion(actor=self._actor(), document_id=document_a)
        assert requested_a.job_id is not None
        report_a = service.run_deletion(document_id=document_a, tenant_id=self.tenant_id, job_id=requested_a.job_id)

        # The shared object is deferred: document B's reference still names it.
        assert report_a.objects_deferred == 1
        assert report_a.objects_deleted == 0
        assert storage.head_object(bucket=BUCKET, key=key) is not None
        # Document B is entirely untouched.
        assert SqlAlchemyDocumentRepository(self.engine).get(self.tenant_id, document_b) is not None
        assert storage.head_object(bucket=BUCKET, key=key) is not None

        requested_b = service.request_deletion(actor=self._actor(), document_id=document_b)
        assert requested_b.job_id is not None
        report_b = service.run_deletion(document_id=document_b, tenant_id=self.tenant_id, job_id=requested_b.job_id)
        assert report_b.objects_deleted == 1
        assert report_b.objects_deferred == 0
        assert storage.head_object(bucket=BUCKET, key=key) is None

    def test_completed_sweep_leaves_object_database_state_consistent(self) -> None:
        service, storage = self._world()
        key = f"{self.tenant_id}/uploads/solo-{uuid.uuid4()}"
        document_id = self._seed_document_with_content("Solo", key, storage)
        requested = service.request_deletion(actor=self._actor(), document_id=document_id)
        assert requested.job_id is not None

        report = service.run_deletion(document_id=document_id, tenant_id=self.tenant_id, job_id=requested.job_id)

        assert (report.canonical_versions_deleted, report.references_deleted, report.uploads_deleted) == (1, 1, 1)
        assert report.objects_deleted == 1 and report.objects_deferred == 0
        # Every owned row is really gone; only the tombstone remains, completed.
        assert SqlAlchemyDocumentRepository(self.engine).get(self.tenant_id, document_id) is None
        assert SqlAlchemyDocumentProcessingRepository(self.engine).get(self.tenant_id, document_id) is None
        assert SqlAlchemyCanonicalRepository(self.engine).latest_version_number(document_id) is None
        tombstone = SqlAlchemyDocumentDeletionRepository(self.engine).get(self.tenant_id, document_id)
        assert tombstone is not None and tombstone.status is DeletionStatus.COMPLETED
        assert tombstone.report is not None and tombstone.report == report

    def test_a_failing_step_marks_failed_durably_and_the_retry_converges(self) -> None:
        storage = FailingOnceStorage()
        service, _ = self._world(storage=storage)
        key = f"{self.tenant_id}/uploads/flaky-{uuid.uuid4()}"
        document_id = self._seed_document_with_content("Flaky", key, storage)
        requested = service.request_deletion(actor=self._actor(), document_id=document_id)
        assert requested.job_id is not None

        with self.assertRaises(RuntimeError):
            service.run_deletion(document_id=document_id, tenant_id=self.tenant_id, job_id=requested.job_id)
        tombstone = SqlAlchemyDocumentDeletionRepository(self.engine).get(self.tenant_id, document_id)
        assert tombstone is not None and tombstone.status is DeletionStatus.FAILED
        assert tombstone.last_error is not None and "transient" in tombstone.last_error

        report = service.run_deletion(document_id=document_id, tenant_id=self.tenant_id, job_id=requested.job_id)
        assert report.references_deleted == 0
        tombstone = SqlAlchemyDocumentDeletionRepository(self.engine).get(self.tenant_id, document_id)
        assert tombstone is not None and tombstone.status is DeletionStatus.COMPLETED
        assert SqlAlchemyDocumentRepository(self.engine).get(self.tenant_id, document_id) is None

    def test_migration_accepts_the_delete_document_job_type(self) -> None:
        service, _ = self._world()
        document_id = self._add_document("Job-type probe")
        requested = service.request_deletion(actor=self._actor(), document_id=document_id)
        assert requested.job_id is not None
        # The row exists and the migration's CHECK accepted it (an insert violation would have raised).
        assert self.engine is not None
        with self.engine.connect() as connection:
            row = connection.execute(
                sa.text("SELECT job_type FROM jobs WHERE id = :id"), {"id": requested.job_id}
            ).one_or_none()
        assert row is not None and row[0] == JobType.DELETE_DOCUMENT.value


if __name__ == "__main__":
    unittest.main()
