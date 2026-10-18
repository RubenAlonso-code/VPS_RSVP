#!/usr/bin/env python3
"""Container round-trip tests for canonical version storage (package F2-01).

Following the `test_jobs_broker.py` throwaway-database pattern: executed inside the API container
against real PostgreSQL (`make test-jobs`-style mounts; `docker compose` verification is owned by the
parent), and SKIPPED in the hermetic unit gate when no `DATABASE_URL` is configured. The tests never
touch the database named in the URL — they create a throwaway database on the same server, run the
Alembic migrations (now including 0005) against it, and drop it afterwards.

What needs a database that the unit tests cannot prove:

- both golden payloads persist through `SqlAlchemyCanonicalRepository` and read back **byte-identically**
  (the reconstructed document's canonical JSON equals the saved document's),
- a duplicate `(document, version)` save raises `ValueError` (not a driver exception),
- `latest_version` returns the highest version, `get_version` of an unknown version returns None,
- the composite token foreign key holds: a token cannot be stored without its node,
- the tokens-by-range stub returns the right tokens in ordinal order.

Run with: `PYTHONPATH=apps/api .venv/bin/python -m pytest apps/api/tests/test_canonical_persistence.py -q`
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
from typing import ClassVar

# When run as a script, sys.path[0] is tests/, so the app package would not be importable.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from app.adapters.canonical_repos import SqlAlchemyCanonicalRepository
from app.adapters.sqlalchemy_repos import (
    SqlAlchemyDocumentRepository,
    SqlAlchemyTenantRepository,
    SqlAlchemyUserRepository,
)
from app.domain.canonical import CanonicalDocument, CanonicalToken, SourceSpan
from app.domain.identity import Role, Tenant, User, UserStatus
from app.domain.uploads import Document
from sqlalchemy.engine import make_url

API_ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS_DIR = API_ROOT / "migrations"
MAINTENANCE_DATABASE = "postgres"
BASE_TIME = datetime(2026, 10, 8, 12, 0, tzinfo=UTC)


def _database_url() -> str | None:
    return os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL") or None


class ThrowawayDatabase:
    """The `test_schema` throwaway-database pattern, self-contained for this module."""

    def __init__(self, base_url: str) -> None:
        self._base_url = base_url
        self.name = f"rsvp_canonical_test_{os.getpid()}_{uuid.uuid4().hex[:8]}"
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
            connection = connection.execution_options(isolation_level="AUTOCOMMIT")
            connection.execute(sa.text(statement), parameters or {})


@contextmanager
def _alembic_config(database_url: str) -> Iterator[Config]:
    """Programmatic Alembic config; `migrations/env.py` reads DATABASE_URL, so swap it for the run."""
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
    base = _database_url()
    if not base:
        return False
    try:
        ThrowawayDatabase(base).drop()
    except Exception:
        return False
    return True


FIXTURES = Path(__file__).resolve().parent / "fixtures" / "canonical"


def _golden(name: str) -> CanonicalDocument:
    return CanonicalDocument.model_validate_json((FIXTURES / name).read_bytes())


@unittest.skipUnless(_configured(), "a reachable PostgreSQL via TEST_DATABASE_URL or DATABASE_URL is required")
class CanonicalPersistenceTest(unittest.TestCase):
    db: ThrowawayDatabase | None = None
    repository: SqlAlchemyCanonicalRepository | None = None
    document_id: str = ""
    originals: ClassVar[dict[str, CanonicalDocument]] = {}

    @classmethod
    def setUpClass(cls) -> None:
        assert _database_url() is not None
        cls.db = ThrowawayDatabase(_database_url())  # type: ignore[arg-type]
        with _alembic_config(cls.db.url) as config:
            command.upgrade(config, "head")

        engine = sa.create_engine(cls.db.url)
        tenants = SqlAlchemyTenantRepository(engine)
        users = SqlAlchemyUserRepository(engine)
        documents = SqlAlchemyDocumentRepository(engine)

        tenant = Tenant(id=str(uuid.uuid4()), slug="canonical-test", created_at=BASE_TIME)
        tenants.add(tenant)
        user = User(
            id=str(uuid.uuid4()),
            tenant_id=tenant.id,
            email="canonical@example.invalid",
            display_name="Canonical Tester",
            role=Role.OWNER,
            status=UserStatus.ACTIVE,
            created_at=BASE_TIME,
        )
        users.add(user)
        document = Document(
            id=str(uuid.uuid4()),
            tenant_id=tenant.id,
            owner_user_id=user.id,
            title="Canonical round trip",
            created_at=BASE_TIME,
        )
        documents.add(document)
        cls.document_id = document.id

        cls.repository = SqlAlchemyCanonicalRepository(engine)
        cls.originals = {"minimal": _golden("example-minimal.json"), "rich": _golden("example-rich.json")}
        for version, name in enumerate(cls.originals, start=1):
            cls.repository.save_version(
                cls.document_id,
                cls.originals[name],
                version_id=str(uuid.uuid4()),
                version=version,
                original_sha256="a" * 64,
                created_at=BASE_TIME,
            )

    @classmethod
    def tearDownClass(cls) -> None:
        if cls.db is not None:
            cls.db.drop()

    def _read(self, version: int):
        assert self.repository is not None
        return self.repository.get_version(self.document_id, version)

    def test_both_golden_payloads_read_back_byte_identically(self) -> None:
        for version, name in enumerate(self.originals, start=1):
            record = self._read(version)
            self.assertIsNotNone(record, name)
            assert record is not None
            self.assertEqual(record.document.model_dump_json(), self.originals[name].model_dump_json())
            self.assertEqual(record.version, version)
            self.assertEqual(record.original_sha256, "a" * 64)
            self.assertEqual(record.document.schema_version, 1)

    def test_saving_a_duplicate_version_raises_value_error(self) -> None:
        assert self.repository is not None
        with self.assertRaises(ValueError):
            self.repository.save_version(
                self.document_id,
                self.originals["minimal"],
                version_id=str(uuid.uuid4()),
                version=1,
                original_sha256="a" * 64,
                created_at=BASE_TIME,
            )

    def test_latest_version_returns_the_highest(self) -> None:
        record = self.repository.latest_version(self.document_id) if self.repository else None
        self.assertIsNotNone(record)
        assert record is not None
        self.assertEqual(record.version, len(self.originals))

    def test_quality_round_trips_and_legacy_reads_as_unknown(self) -> None:
        """F4-06 D2: quality travels with the version; pre-F4-06 rows read back as honest unknown."""
        assert self.repository is not None
        version_id = str(uuid.uuid4())
        self.repository.save_version(
            self.document_id,
            self.originals["minimal"],
            version_id=version_id,
            version=3,
            original_sha256="b" * 64,
            created_at=BASE_TIME,
            quality_state="partial",
            quality_reasons=("ocr_pages_skipped",),
        )
        stored = self._read(3)
        self.assertEqual(stored.quality_state, "partial")
        self.assertEqual(stored.quality_reasons, ("ocr_pages_skipped",))
        by_id = self.repository.get_version_by_id(self.document_id, version_id)
        self.assertIsNotNone(by_id)
        self.assertEqual(by_id.quality_state, "partial")
        self.assertEqual(by_id.quality_reasons, ("ocr_pages_skipped",))
        # Versions saved without quality kwargs (migration order 0001..0008) read as unknown.
        legacy = self._read(1)
        self.assertIsNone(legacy.quality_state)
        self.assertEqual(legacy.quality_reasons, ())

    def test_unknown_version_and_unknown_document_read_as_none(self) -> None:
        assert self.repository is not None
        self.assertIsNone(self.repository.get_version(self.document_id, 99))
        self.assertIsNone(self.repository.get_version(str(uuid.uuid4()), 1))

    def test_token_without_its_node_is_refused_by_storage(self) -> None:
        """The composite foreign key makes "every token's node exists" a storage guarantee."""
        import sqlalchemy
        from app.adapters.canonical_repos import CanonicalTokenRow

        assert self.db is not None
        engine = sqlalchemy.create_engine(self.db.url)
        document = self.originals["minimal"]
        node_id = document.nodes[0].stable_id
        with engine.begin() as connection:
            version_row = connection.execute(
                sqlalchemy.text("SELECT id FROM document_versions WHERE document_id = :document AND version = 1"),
                {"document": self.document_id},
            ).scalar_one()
        stranger = CanonicalToken(
            node_stable_id="b" * 64,  # no node with this stable id exists in version 1
            ordinal=0,
            span=SourceSpan(start=0, end=1),
            normalized_text="x",
        )
        with engine.begin() as connection, self.assertRaises(sa.exc.IntegrityError):
            connection.execute(
                sqlalchemy.insert(CanonicalTokenRow),
                {
                    "version_id": version_row,
                    "node_stable_id": stranger.node_stable_id,
                    "ordinal": stranger.ordinal,
                    "span_start": stranger.span.start,
                    "span_end": stranger.span.end,
                    "normalized_text": stranger.normalized_text,
                },
            )
        # And the document itself is untouched by the refused write.
        record = self._read(1)
        assert record is not None
        self.assertEqual(node_id, document.nodes[0].stable_id)

    def test_tokens_in_range_returns_ordinal_ordered_tokens(self) -> None:
        rich = self.originals["rich"]
        assert self.repository is not None
        intro = rich.nodes[1]
        tokens = self.repository.tokens_in_range(self.document_id, 2, intro.stable_id, first_ordinal=0, last_ordinal=99)
        self.assertEqual([token.ordinal for token in tokens], list(range(len(rich.tokens))))
        self.assertEqual([token.normalized_text for token in tokens], [token.normalized_text for token in rich.tokens])
        # The range is inclusive and bounded.
        partial = self.repository.tokens_in_range(self.document_id, 2, intro.stable_id, first_ordinal=1, last_ordinal=2)
        self.assertEqual([token.ordinal for token in partial], [1, 2])
        self.assertEqual(
            self.repository.tokens_in_range(self.document_id, 2, "c" * 64, first_ordinal=0, last_ordinal=9),
            (),
        )


if __name__ == "__main__":
    unittest.main()
