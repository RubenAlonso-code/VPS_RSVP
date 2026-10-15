#!/usr/bin/env python3
"""Container tests for the TXT ingestion pipeline against real PostgreSQL (package F2-03).

Following the `test_canonical_persistence.py` throwaway-database pattern: executed inside the API
container against real PostgreSQL (`make test-ingestion` mounts apps/api and runs this file), and
SKIPPED in the hermetic unit gate when no `DATABASE_URL` is configured. The tests never touch the
database named in the URL — they create a throwaway database on the same server, run the Alembic
migrations (0001..0006) against it, and drop it afterwards.

Storage is the in-memory adapter on purpose: the S3 adapter's contract is already proven by
`make test-storage`, and the broker's delivery semantics by `make test-jobs`. What needs a database
that the unit tests cannot prove is the durable half of the ingestion contract:

- the migration's CHECK constraints accept the `ingest_document` job type and the processing
  vocabulary (a job row inserts, the state row moves),
- a full request -> claim -> run cycle persists the canonical version and leaves `ready`,
- duplicate execution of the same bytes never duplicates versions (the dedup contract, durable),
- the encoding matrix round-trips through real persistence (UTF-8, BOM, declared cp1252, flagged
  Latin-1 fallback),
- a malformed declaration (non-text content type) never creates processing state.

Run with: `PYTHONPATH=apps/api .venv/bin/python -m pytest apps/api/tests/test_ingestion_container.py -q`
(skips without DATABASE_URL, as the hermetic gate expects).
"""

from __future__ import annotations

import hashlib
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
from app.adapters.routing_extractor import BinaryRoutingExtractor
from app.adapters.sqlalchemy_repos import (
    SqlAlchemyDocumentProcessingRepository,
    SqlAlchemyDocumentRepository,
    SqlAlchemyJobRepository,
    SqlAlchemyObjectReferenceRepository,
    SqlAlchemyTenantRepository,
    SqlAlchemyUploadRepository,
    SqlAlchemyUserRepository,
)
from app.adapters.txt_extractor import TxtExtractor
from app.application.ingestion import IngestionService
from app.application.jobs import JobService
from app.domain.authorization import Actor
from app.domain.errors import InvalidValue
from app.domain.identity import Role, Tenant, User, UserStatus
from app.domain.ingestion import DocumentProcessingStatus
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
        self.name = f"rsvp_ingest_test_{os.getpid()}_{uuid.uuid4().hex[:8]}"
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
    so the variable is swapped for the duration of the run and restored afterwards; whatever the
    caller had configured is left exactly as it was.
    """
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    # Documentation of intent; env.py takes the URL from the environment variable set below.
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


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class _UuidIds:
    """The IdGenerator port with real uuid4 identifiers."""

    def new_id(self) -> str:
        return str(uuid.uuid4())


@unittest.skipUnless(_configured(), "a reachable PostgreSQL via TEST_DATABASE_URL or DATABASE_URL is required")
class IngestionContainerTest(unittest.TestCase):
    db: ThrowawayDatabase | None = None
    engine: sa.Engine | None = None
    tenant_id: str = ""
    user_id: str = ""
    bucket: str = BUCKET

    @classmethod
    def setUpClass(cls) -> None:
        assert _database_url() is not None
        cls.db = ThrowawayDatabase(_database_url())  # type: ignore[arg-type]
        with _alembic_config(cls.db.url) as config:
            command.upgrade(config, "head")
        cls.engine = sa.create_engine(cls.db.url)

        tenants = SqlAlchemyTenantRepository(cls.engine)
        users = SqlAlchemyUserRepository(cls.engine)
        tenant = Tenant(id=str(uuid.uuid4()), slug="ingest-test", created_at=BASE_TIME)
        tenants.add(tenant)
        user = User(
            id=str(uuid.uuid4()),
            tenant_id=tenant.id,
            email="ingest@example.invalid",
            display_name="Ingestion Tester",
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

    def _world(self) -> tuple[IngestionService, JobService, InMemoryObjectStorage, SqlAlchemyObjectReferenceRepository]:
        """One composed service against the real database, storage in memory (see module docstring)."""
        assert self.engine is not None
        documents = SqlAlchemyDocumentRepository(self.engine)
        references = SqlAlchemyObjectReferenceRepository(self.engine)
        processing = SqlAlchemyDocumentProcessingRepository(self.engine)
        canonical = SqlAlchemyCanonicalRepository(self.engine)
        storage = InMemoryObjectStorage()
        audit = RecordingAuditLog()
        clock = FixedClock(start=BASE_TIME)
        identifiers = _UuidIds()
        job_rows = SqlAlchemyJobRepository(self.engine)
        jobs = JobService(
            jobs=job_rows,
            publisher=InMemoryJobPublisher(),
            identifiers=identifiers,
            clock=clock,
            audit=audit,
        )
        service = IngestionService(
            documents=documents,
            object_references=references,
            processing=processing,
            canonical=canonical,
            storage=storage,
            jobs=jobs,
            extractor=TxtExtractor(),
            binary_extractor=BinaryRoutingExtractor(),
            identifiers=identifiers,
            clock=clock,
            audit=audit,
            bucket=self.bucket,
            max_ingest_bytes=1024 * 1024,
        )
        return service, jobs, storage, references

    def _add_document(self) -> str:
        assert self.engine is not None
        document_id = str(uuid.uuid4())
        SqlAlchemyDocumentRepository(self.engine).add(
            Document(
                id=document_id,
                tenant_id=self.tenant_id,
                owner_user_id=self.user_id,
                title="Ingestion round trip",
                created_at=BASE_TIME,
            )
        )
        return document_id

    def _seed_original(
        self,
        storage: InMemoryObjectStorage,
        references: SqlAlchemyObjectReferenceRepository,
        document_id: str,
        data: bytes,
        *,
        content_type: str = "text/plain",
    ) -> None:
        assert self.engine is not None
        key = f"{self.tenant_id}/uploads/{uuid.uuid4()}"
        storage.put_object(bucket=self.bucket, key=key, data=data, content_type=content_type)
        upload_id = str(uuid.uuid4())
        # The reference's FK expects the upload row the real flow creates first.
        SqlAlchemyUploadRepository(self.engine).add(
            Upload(
                id=upload_id,
                tenant_id=self.tenant_id,
                document_id=document_id,
                owner_user_id=self.user_id,
                status=UploadStatus.COMPLETED,
                content_type=content_type,
                expected_size_bytes=len(data),
                bytes_received=len(data),
                part_numbers=(),
                storage_upload_id=str(uuid.uuid4()),
                created_at=BASE_TIME,
                expires_at=BASE_TIME,
                completed_at=BASE_TIME,
            )
        )
        references.add(
            ObjectReference(
                id=str(uuid.uuid4()),
                tenant_id=self.tenant_id,
                bucket=self.bucket,
                key=key,
                size_bytes=len(data),
                content_type=content_type,
                sha256_hex=_sha256(data),
                upload_id=upload_id,
                document_id=document_id,
                created_at=BASE_TIME,
            )
        )

    def _actor(self) -> Actor:
        return Actor(user_id=self.user_id, tenant_id=self.tenant_id, role=Role.OWNER)

    def _version_count(self, document_id: str) -> int:
        assert self.engine is not None
        with self.engine.connect() as connection:
            row = connection.execute(
                sa.text("SELECT count(*) FROM document_versions WHERE document_id = :id"),
                {"id": uuid.UUID(document_id)},
            ).scalar()
            return int(row)

    # ---------------------------------------------------------------------------- tests

    def test_full_cycle_reaches_ready_and_persists_the_canonical_version(self) -> None:
        service, jobs, storage, references = self._world()
        document_id = self._add_document()
        original = "Informe de pruebas.\n\nSegundo párrafo.\n".encode()
        self._seed_original(storage, references, document_id, original)

        requested = service.request_ingestion(actor=self._actor(), document_id=document_id)
        self.assertEqual(requested.status, DocumentProcessingStatus.PENDING)
        jobs.claim(job_id=requested.job_id)

        outcome = service.run_ingestion(document_id=document_id, tenant_id=self.tenant_id, job_id=requested.job_id)
        self.assertEqual(outcome.version, 1)
        self.assertFalse(outcome.skipped_persisting)
        processing = service.describe_processing(actor=self._actor(), document_id=document_id)
        self.assertEqual(processing.status, DocumentProcessingStatus.READY)
        stored = SqlAlchemyCanonicalRepository(self.engine).get_version(document_id, 1)
        self.assertIsNotNone(stored)
        assert stored is not None
        self.assertEqual(stored.original_sha256, _sha256(original))

    def test_duplicate_execution_never_duplicates_versions(self) -> None:
        service, jobs, storage, references = self._world()
        document_id = self._add_document()
        self._seed_original(storage, references, document_id, "Contenido único para deduplicar.\n".encode())
        requested = service.request_ingestion(actor=self._actor(), document_id=document_id)
        jobs.claim(job_id=requested.job_id)
        service.run_ingestion(document_id=document_id, tenant_id=self.tenant_id, job_id=requested.job_id)

        # The crash-replay: the same job runs again against the durable state.
        outcome = service.run_ingestion(document_id=document_id, tenant_id=self.tenant_id, job_id=requested.job_id)
        self.assertTrue(outcome.skipped_persisting)
        self.assertEqual(outcome.version, 1)
        self.assertEqual(self._version_count(document_id), 1)

    def test_encoding_matrix_round_trips_through_durable_state(self) -> None:
        cases = (
            ("utf-8", "Texto en UTF-8 con acentos: energía.\n".encode(), None, False),
            ("utf-8-bom", "\ufeffTexto con BOM explícito.\n".encode("utf-8-sig"), None, False),
            ("cp1252", "Texto Windows-1252 con euro: 100 €.\n".encode("cp1252"), "cp1252", False),
            ("latin-1-fallback", "Texto sin declaración con euro: 100 €.\n".encode("cp1252"), None, True),
        )
        for name, data, declared, expect_fallback in cases:
            with self.subTest(case=name):
                service, jobs, storage, references = self._world()
                document_id = self._add_document()
                self._seed_original(storage, references, document_id, data)
                requested = service.request_ingestion(
                    actor=self._actor(), document_id=document_id, charset_override=declared
                )
                jobs.claim(job_id=requested.job_id)
                outcome = service.run_ingestion(
                    document_id=document_id, tenant_id=self.tenant_id, job_id=requested.job_id
                )
                self.assertEqual(outcome.version, 1)
                self.assertEqual(outcome.fallback_latin1, expect_fallback)
                stored = SqlAlchemyCanonicalRepository(self.engine).get_version(document_id, 1)
                assert stored is not None
                # The euro sign proves the declared rung decoded: the flagged fallback would have
                # rendered U+0080 in its place, and the canonical JSON round-trips what was stored.
                if declared == "cp1252":
                    self.assertTrue(any("€" in node.normalized_text for node in stored.document.nodes))

    def test_malformed_content_type_never_creates_processing_state(self) -> None:
        service, _jobs, storage, references = self._world()
        document_id = self._add_document()
        self._seed_original(
            storage, references, document_id, b"%PDF-1.7 not text at all", content_type="application/pdf"
        )
        with self.assertRaises(InvalidValue):
            service.request_ingestion(actor=self._actor(), document_id=document_id)
        processing = SqlAlchemyDocumentProcessingRepository(self.engine)
        self.assertIsNone(processing.get(self.tenant_id, document_id))


if __name__ == "__main__":
    unittest.main()
