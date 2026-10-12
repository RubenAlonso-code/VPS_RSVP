#!/usr/bin/env python3
"""Container tests for the content range reads against real PostgreSQL (package F2-04).

The `test_canonical_persistence.py` throwaway-database pattern: executed inside the API container
(`make test-content`) against real PostgreSQL with migrations 0001-0006 applied, and SKIPPED in the
hermetic gate without `DATABASE_URL`. What the container proves that the fake-repository unit tests
cannot:

- `content_page` orders top-level nodes by `(span_start, stable_id)` over real rows and expands
  real subtrees by parent sets,
- `version_summary`/`latest_version_number`/`has_node` answer from the real version tables,
- the full service flow — manifest, pagination to the end via cursors, token ranges, Markdown
  export — runs against the durable repository the API composes in production.

Run with: `PYTHONPATH=apps/api .venv/bin/python -m pytest apps/api/tests/test_content_container.py -q`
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
from app.adapters.observability.audit import LoggingAuditLog
from app.adapters.sqlalchemy_repos import (
    SqlAlchemyDocumentRepository,
    SqlAlchemyTenantRepository,
    SqlAlchemyUserRepository,
)
from app.application.content import ContentService
from app.domain.authorization import Actor
from app.domain.identity import Role, Tenant, User, UserStatus
from app.domain.pipeline import build_document_from_text
from app.domain.uploads import Document
from sqlalchemy.engine import make_url

API_ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS_DIR = API_ROOT / "migrations"
MAINTENANCE_DATABASE = "postgres"
BASE_TIME = datetime(2026, 10, 11, 12, 0, tzinfo=UTC)

# Twelve paragraphs: enough pages to paginate, small enough to stay fast.
PARAGRAPH_TEXTS = [f"Párrafo número {ordinal} con contenido de prueba." for ordinal in range(12)]
ORIGINAL_TEXT = "\n\n".join(PARAGRAPH_TEXTS) + "\n"


def _database_url() -> str | None:
    return os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL") or None


class ThrowawayDatabase:
    """The `test_schema` throwaway-database pattern, self-contained for this module."""

    def __init__(self, base_url: str) -> None:
        self._base_url = base_url
        self.name = f"rsvp_content_test_{os.getpid()}_{uuid.uuid4().hex[:8]}"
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


@unittest.skipUnless(_configured(), "a reachable PostgreSQL via TEST_DATABASE_URL or DATABASE_URL is required")
class ContentContainerTest(unittest.TestCase):
    db: ThrowawayDatabase | None = None
    engine: sa.Engine | None = None
    tenant_id: str = ""
    user_id: str = ""
    document_id: str = ""
    repository: SqlAlchemyCanonicalRepository | None = None

    @classmethod
    def setUpClass(cls) -> None:
        assert _database_url() is not None
        cls.db = ThrowawayDatabase(_database_url())  # type: ignore[arg-type]
        with _alembic_config(cls.db.url) as config:
            command.upgrade(config, "head")
        cls.engine = sa.create_engine(cls.db.url)

        tenants = SqlAlchemyTenantRepository(cls.engine)
        users = SqlAlchemyUserRepository(cls.engine)
        documents = SqlAlchemyDocumentRepository(cls.engine)
        tenant = Tenant(id=str(uuid.uuid4()), slug="content-test", created_at=BASE_TIME)
        tenants.add(tenant)
        user = User(
            id=str(uuid.uuid4()),
            tenant_id=tenant.id,
            email="content@example.invalid",
            display_name="Content Tester",
            role=Role.OWNER,
            status=UserStatus.ACTIVE,
            created_at=BASE_TIME,
        )
        users.add(user)
        document = Document(
            id=str(uuid.uuid4()),
            tenant_id=tenant.id,
            owner_user_id=user.id,
            title="Informe de contenido",
            created_at=BASE_TIME,
        )
        documents.add(document)
        cls.tenant_id = tenant.id
        cls.user_id = user.id
        cls.document_id = document.id
        cls.repository = SqlAlchemyCanonicalRepository(cls.engine)

        result = build_document_from_text(ORIGINAL_TEXT)
        cls.repository.save_version(
            document.id,
            result.document,
            version_id=str(uuid.uuid4()),
            version=1,
            original_sha256="b" * 64,
            created_at=BASE_TIME,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        if cls.engine is not None:
            cls.engine.dispose()
        if cls.db is not None:
            cls.db.drop()

    def _actor(self) -> Actor:
        return Actor(user_id=self.user_id, tenant_id=self.tenant_id, role=Role.OWNER)

    def _service(self) -> ContentService:
        assert self.engine is not None and self.repository is not None
        return ContentService(
            documents=SqlAlchemyDocumentRepository(self.engine),
            canonical=self.repository,
            audit=LoggingAuditLog(),
        )

    # ---------------------------------------------------------------------------- tests

    def test_version_summary_and_latest_number_answer_from_the_version_row(self) -> None:
        assert self.repository is not None
        assert self.repository.latest_version_number(self.document_id) == 1
        summary = self.repository.version_summary(self.document_id, 1)
        self.assertIsNotNone(summary)
        assert summary is not None
        self.assertEqual(summary.version, 1)
        self.assertEqual(summary.node_count, len(PARAGRAPH_TEXTS))
        self.assertGreater(summary.token_count, 0)
        self.assertIsNone(self.repository.version_summary(self.document_id, 9))

    def test_content_page_orders_by_span_and_paginates(self) -> None:
        assert self.repository is not None
        first = self.repository.content_page(self.document_id, 1, after_span_start=-1, after_stable_id="", limit=5)
        assert first is not None
        self.assertEqual(len(first), 5)
        spans = [node.span.start for node in first]
        self.assertEqual(spans, sorted(spans))
        last = first[-1]

        second = self.repository.content_page(
            self.document_id, 1, after_span_start=last.span.start, after_stable_id=last.stable_id, limit=5
        )
        assert second is not None
        self.assertEqual(len(second), 5)
        # No overlap, no gap, and strictly increasing across pages.
        self.assertGreater(second[0].span.start, last.span.start)

        end = self.repository.content_page(
            self.document_id,
            1,
            after_span_start=second[-1].span.start,
            after_stable_id=second[-1].stable_id,
            limit=5,
        )
        assert end is not None
        self.assertEqual(len(end), 2)

        self.assertIsNone(
            self.repository.content_page(self.document_id, 9, after_span_start=-1, after_stable_id="", limit=5)
        )

    def test_has_node_distinguishes_nodes_by_stable_id(self) -> None:
        assert self.repository is not None
        page = self.repository.content_page(self.document_id, 1, after_span_start=-1, after_stable_id="", limit=1)
        assert page is not None
        real_id = page[0].stable_id
        self.assertTrue(self.repository.has_node(self.document_id, 1, real_id))
        self.assertFalse(self.repository.has_node(self.document_id, 1, "f" * 64))

    def test_full_service_flow_over_the_durable_repository(self) -> None:
        service = self._service()
        actor = self._actor()

        manifest = service.describe(actor=actor, document_id=self.document_id, requested_version=None)
        self.assertEqual(manifest.version, 1)
        self.assertEqual(manifest.node_count, len(PARAGRAPH_TEXTS))

        page = service.read_page(
            actor=actor, document_id=self.document_id, requested_version=None, cursor=None, limit=7
        )
        self.assertTrue(page.has_more)
        assert page.next_cursor is not None
        rest = service.read_page(
            actor=actor, document_id=self.document_id, requested_version=None, cursor=page.next_cursor, limit=7
        )
        self.assertFalse(rest.has_more)
        all_ordinals = [node.ordinal for node in page.nodes + rest.nodes]
        self.assertEqual(all_ordinals, sorted(all_ordinals))
        self.assertEqual(len(all_ordinals), len(PARAGRAPH_TEXTS))

        # A token range on a real paragraph node: the pipeline produced dense tokens from 0.
        paragraph = page.nodes[0]
        manifest, tokens = service.read_token_range(
            actor=actor,
            document_id=self.document_id,
            requested_version=None,
            node_stable_id=paragraph.stable_id,
            first_ordinal=0,
            last_ordinal=999,
        )
        self.assertGreater(len(tokens), 0)
        self.assertEqual([token.ordinal for token in tokens], list(range(len(tokens))))

        exported = service.export_markdown(actor=actor, document_id=self.document_id, requested_version=None)
        self.assertEqual(exported.version_id, manifest.version_id)
        self.assertIn("Párrafo número 0", exported.markdown)
        self.assertTrue(exported.filename.endswith(".md"))


if __name__ == "__main__":
    unittest.main()
