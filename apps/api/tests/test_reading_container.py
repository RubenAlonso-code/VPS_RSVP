#!/usr/bin/env python3
"""Container tests for the reading store against real PostgreSQL (package F3-04).

Following the throwaway-database pattern (`make test-reading` runs this inside the API container;
the hermetic gate skips it without DATABASE_URL). What needs a real database is the durable half:

- migration 0008 creates the three reading tables and the per-device dedup key,
- a retried event batch is idempotent against real rows (PK + unique `(device_id, seq)`),
- late events are stored with `is_late` and never rewrite history,
- positions are per-device and last-write-wins,
- the summary recomputes from the event store.

Run with: `PYTHONPATH=apps/api .venv/bin/python -m pytest apps/api/tests/test_reading_container.py -q`
"""

from __future__ import annotations

import os
import sys
import unittest
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from app.adapters.sqlalchemy_repos import SqlAlchemyDocumentRepository, SqlAlchemyReadingRepository
from app.application.reading import ReadingService
from app.domain.reading import SUMMARY_COMPUTATION_VERSION
from sqlalchemy.engine import make_url

API_ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS_DIR = API_ROOT / "migrations"
MAINTENANCE_DATABASE = "postgres"
BASE_TIME = datetime(2026, 10, 11, 12, 0, tzinfo=UTC)


def _database_url() -> str | None:
    return os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL") or None


class ThrowawayDatabase:
    def __init__(self, base_url: str) -> None:
        self._base_url = base_url
        self.name = f"rsvp_reading_test_{os.getpid()}_{uuid.uuid4().hex[:8]}"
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


@unittest.skipUnless(_configured(), "a reachable PostgreSQL via TEST_DATABASE_URL or DATABASE_URL is required")
class ReadingContainerTest(unittest.TestCase):
    db: ThrowawayDatabase | None = None
    engine: sa.Engine | None = None
    tenant_id: str = ""
    user_id: str = ""
    document_id: str = ""

    @classmethod
    def setUpClass(cls) -> None:
        assert _database_url() is not None
        cls.db = ThrowawayDatabase(_database_url())  # type: ignore[arg-type]
        with _alembic_config(cls.db.url) as config:
            command.upgrade(config, "head")
        cls.engine = sa.create_engine(cls.db.url)
        with sa.create_engine(cls.db.url).connect() as connection:
            tenant_id = str(uuid.uuid4())
            user_id = str(uuid.uuid4())
            document_id = str(uuid.uuid4())
            connection.execute(
                sa.text("INSERT INTO tenants (id, slug, created_at) VALUES (:id, :slug, :created_at)"),
                {"id": tenant_id, "slug": "reading-test", "created_at": BASE_TIME},
            )
            connection.execute(
                sa.text(
                    "INSERT INTO users (id, tenant_id, email, display_name, role, status, created_at) "
                    "VALUES (:id, :tenant_id, :email, :name, 'owner', 'active', :created_at)"
                ),
                {
                    "id": user_id,
                    "tenant_id": tenant_id,
                    "email": "reading@example.invalid",
                    "name": "Reading Tester",
                    "created_at": BASE_TIME,
                },
            )
            connection.execute(
                sa.text(
                    "INSERT INTO documents (id, tenant_id, owner_user_id, title, created_at) "
                    "VALUES (:id, :tenant_id, :owner, 'Libro', :created_at)"
                ),
                {"id": document_id, "tenant_id": tenant_id, "owner": user_id, "created_at": BASE_TIME},
            )
            connection.commit()
        cls.tenant_id = tenant_id
        cls.user_id = user_id
        cls.document_id = document_id

    @classmethod
    def tearDownClass(cls) -> None:
        if cls.engine is not None:
            cls.engine.dispose()
        if cls.db is not None:
            cls.db.drop()

    def _service(self) -> ReadingService:
        assert self.engine is not None
        return ReadingService(
            documents=SqlAlchemyDocumentRepository(self.engine),
            reading=SqlAlchemyReadingRepository(self.engine),
            audit=_NullAudit(),
        )

    # ------------------------------------------------------------------ helpers

    def _register(self, service: ReadingService, session_id: str) -> None:
        service.register_session(
            actor=_actor(self.user_id, self.tenant_id),
            document_id=self.document_id,
            session_id=session_id,
            device_id="device-1",
            mode="rsvp",
            version=1,
        )

    def _batch(self, service: ReadingService, device_id: str, seqs: list[int]) -> tuple:
        events = [
            {
                "id": str(uuid.uuid4()),
                "seq": seq,
                "type": "position_report",
                "occurred_at": (BASE_TIME + timedelta(seconds=seq)).isoformat(),
                "payload": {"token": seq},
            }
            for seq in seqs
        ]
        return service.ingest_events(
            actor=_actor(self.user_id, self.tenant_id),
            document_id=self.document_id,
            session_id=str(uuid.uuid4()),
            device_id=device_id,
            events=events,
        )

    # ------------------------------------------------------------------ tests

    def test_retried_batch_is_idempotent_against_real_rows(self) -> None:
        service = self._service()
        actor = _actor(self.user_id, self.tenant_id)
        before = service.document_summary(actor=actor, document_id=self.document_id).event_count
        session_id = str(uuid.uuid4())
        self._register(service, session_id)
        events = self._batch_events(session_id, "device-1", [1, 2, 3])
        first = service.ingest_events(
            actor=_actor(self.user_id, self.tenant_id),
            document_id=self.document_id,
            session_id=session_id,
            device_id="device-1",
            events=events,
        )
        self.assertEqual(len(first.accepted), 3)
        retry = service.ingest_events(
            actor=_actor(self.user_id, self.tenant_id),
            document_id=self.document_id,
            session_id=session_id,
            device_id="device-1",
            events=events,
        )
        self.assertEqual(retry.accepted, ())
        self.assertEqual(len(retry.duplicates), 3)
        summary = service.document_summary(actor=actor, document_id=self.document_id)
        self.assertEqual(summary.event_count, before + 3)

    def test_late_events_are_stored_flagged_and_history_is_intact(self) -> None:
        service = self._service()
        session_id = str(uuid.uuid4())
        self._register(service, session_id)
        service.ingest_events(
            actor=_actor(self.user_id, self.tenant_id),
            document_id=self.document_id,
            session_id=session_id,
            device_id="device-late",
            events=self._batch_events(session_id, "device-late", [1, 5]),
        )
        result = service.ingest_events(
            actor=_actor(self.user_id, self.tenant_id),
            document_id=self.document_id,
            session_id=session_id,
            device_id="device-late",
            events=self._batch_events(session_id, "device-late", [3]),
        )
        self.assertEqual(len(result.accepted), 1)
        self.assertEqual(len(result.late), 1)
        summary = service.document_summary(actor=_actor(self.user_id, self.tenant_id), document_id=self.document_id)
        self.assertGreaterEqual(summary.event_count, 3)

    def test_positions_are_per_device_last_write_wins_with_honest_empty(self) -> None:
        service = self._service()
        actor = _actor(self.user_id, self.tenant_id)
        self.assertIsNone(service.get_position(actor=actor, document_id=self.document_id, device_id="device-ghost"))
        service.upsert_position(
            actor=actor,
            document_id=self.document_id,
            device_id="device-a",
            version=1,
            node_stable_id="node-9",
            token_ordinal=10,
            mode="rsvp",
            detail=None,
        )
        service.upsert_position(
            actor=actor,
            document_id=self.document_id,
            device_id="device-b",
            version=1,
            node_stable_id="node-4",
            token_ordinal=99,
            mode="traditional",
            detail={"anchor": "p3"},
        )
        service.upsert_position(
            actor=actor,
            document_id=self.document_id,
            device_id="device-a",
            version=1,
            node_stable_id="node-9",
            token_ordinal=20,
            mode="rsvp",
            detail=None,
        )
        a = service.get_position(actor=actor, document_id=self.document_id, device_id="device-a")
        b = service.get_position(actor=actor, document_id=self.document_id, device_id="device-b")
        assert a is not None and b is not None
        self.assertEqual(a.position.token_ordinal, 20)
        self.assertEqual(b.position.token_ordinal, 99)

    def test_stale_position_write_cannot_overwrite_a_newer_one(self) -> None:
        # The repository contract: a row's updated_at is the ordering authority, so a stale PUT
        # that commits after a newer one must not win (review advisory position-race, F3-04).
        from datetime import timedelta

        from app.domain.reading import ReadingMode, ReadingPosition, TokenPosition

        repo = SqlAlchemyReadingRepository(self.engine)
        position = lambda ordinal, at: ReadingPosition(  # noqa: E731
            document_id=self.document_id,
            tenant_id=self.tenant_id,
            device_id="device-race",
            position=TokenPosition(version=1, node_stable_id="node-9", token_ordinal=ordinal, mode=ReadingMode.RSVP),
            updated_at=at,
        )
        repo.upsert_position(position(200, BASE_TIME + timedelta(seconds=10)))
        repo.upsert_position(position(100, BASE_TIME))
        stored = repo.get_position(self.document_id, "device-race")
        assert stored is not None and stored.position.token_ordinal == 200

    def test_integrity_failure_is_a_contract_error_not_a_duplicate(self) -> None:
        # Only a unique violation is a dedup replay. Any other integrity failure — here a tenant
        # FK violation — is a contract error and must surface, not masquerade as a duplicate
        # (review advisory sql-dedup-catchall, F3-04).
        from datetime import timedelta

        from app.domain.reading import InvalidReading, ReadingEvent, ReadingEventType

        repo = SqlAlchemyReadingRepository(self.engine)
        event = ReadingEvent(
            document_id=self.document_id,
            tenant_id=str(uuid.uuid4()),  # a tenant that was never registered: FK violation
            session_id=str(uuid.uuid4()),
            device_id="device-1",
            event_id=str(uuid.uuid4()),
            seq=1,
            type=ReadingEventType.POSITION_REPORT,
            occurred_at=BASE_TIME + timedelta(seconds=1),
        )
        with self.assertRaises(InvalidReading):
            repo.ingest_events([event], recorded_at=BASE_TIME)

    def test_summary_carries_the_computation_version(self) -> None:
        service = self._service()
        summary = service.document_summary(actor=_actor(self.user_id, self.tenant_id), document_id=self.document_id)
        self.assertEqual(summary.computation_version, SUMMARY_COMPUTATION_VERSION)
        self.assertGreaterEqual(summary.session_count, 0)

    # ------------------------------------------------------------------ batch builder

    def _batch_events(self, session_id: str, device_id: str, seqs: list[int]) -> list[dict]:
        return [
            {
                "id": str(uuid.uuid4()),
                "seq": seq,
                "type": "position_report",
                "occurred_at": (BASE_TIME + timedelta(seconds=seq)).isoformat(),
                "payload": {"token": seq, "device": device_id, "session": session_id},
            }
            for seq in seqs
        ]


def _actor(user_id: str, tenant_id: str):
    from app.domain.authorization import Actor, Role

    return Actor(user_id=user_id, tenant_id=tenant_id, role=Role.OWNER)


class _NullAudit:
    """A recording audit stub for the container composition (denials are never expected here)."""

    def record(self, **kwargs) -> None:
        return None


if __name__ == "__main__":
    unittest.main()
