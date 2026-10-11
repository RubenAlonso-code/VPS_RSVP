#!/usr/bin/env python3
"""Broker integration tests for the job lifecycle against real Redis and PostgreSQL (F1-04).

Executed directly inside the API container, where the compose network can reach both:

    make test-jobs           # mounts apps/api into the container and runs this file
    # equivalently:
    docker compose run --rm --no-deps -T -v "$(PWD)/apps/api:/src:ro" api \
        sh -c "cd /src && python tests/test_jobs_broker.py"

`make test` (the hermetic unit gate) also collects this file under pytest; there it SKIPS, because a
host without `DATABASE_URL`/`CELERY_BROKER_URL` — or without a reachable broker — cannot run it. The
tests say so instead of faking a broker.

Isolation story, three layers:
- PostgreSQL: a throwaway database on the same server as the configured URL (the `test_schema`
  pattern); the live `rsvp` database is never touched. The worker subprocess and the test process
  both point at it through `DATABASE_URL`.
- Broker queue: the publisher here routes to `jobs-test.*`, a queue the compose worker does not
  consume, so the stack's long-running worker can never steal or double-claim these deliveries.
- Worker process: a dedicated `celery worker --pool=solo` subprocess is started per run and
  terminated afterwards.

This module pins the plan's F1-04 verification subjects that need a live broker: end-to-end
delivery, duplicate delivery refusing to duplicate work, the poison path through real
fail -> retry -> dead redeliveries, and a delivery racing a cancellation. The Redis-restart
resilience check is a compose-level operation (`docker compose restart redis`) and is documented in
`docs/architecture/jobs-and-workers.md` rather than automated here.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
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
from app.adapters.celery_publisher import CeleryJobPublisher
from app.adapters.redis_progress import RedisProgressBus
from app.adapters.sqlalchemy_repos import SqlAlchemyJobRepository
from app.application.jobs import JobService
from app.application.ports import PROGRESS_STREAM_START
from app.worker import celery_app
from sqlalchemy.engine import make_url

API_ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS_DIR = API_ROOT / "migrations"
MAINTENANCE_DATABASE = "postgres"

# The isolated test queue: the compose worker consumes `jobs.diagnostic` and never this one.
TEST_QUEUE_PREFIX = "jobs-test"

# Polling budget for a full delivery (solo worker, real broker). The poison path needs several
# redeliveries with real backoff (2 s, 4 s, ...), hence the larger ceiling.
DELIVERY_TIMEOUT_SECONDS = 60.0
POLL_INTERVAL_SECONDS = 0.25


def _database_url() -> str | None:
    return os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL") or None


def _broker_url() -> str | None:
    return os.environ.get("CELERY_BROKER_URL") or None


class ThrowawayDatabase:
    """The `test_schema` throwaway-database pattern, self-contained for this module."""

    def __init__(self, base_url: str) -> None:
        self._base_url = base_url
        self.name = f"rsvp_jobs_test_{os.getpid()}_{uuid.uuid4().hex[:8]}"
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


class _RealClock:
    """The one place wall-clock time is honest: these are live-broker tests."""

    def now(self) -> datetime:
        return datetime.now(UTC)


class _UuidIdentifiers:
    def new_id(self) -> str:
        return str(uuid.uuid4())


class _QuietAuditLog:
    """The integration suite asserts on job rows, not on the audit trail; keep the writes no-op."""

    def record(self, **_: object) -> None:
        return None


def _configured() -> bool:
    base = _database_url()
    broker = _broker_url()
    if not base or not broker:
        return False
    try:
        ThrowawayDatabase(base).drop()
    except Exception:
        return False
    try:
        probe = celery_app.connection_for_read()
        probe.ensure_connection(max_retries=1, timeout=1)
        probe.release()
    except Exception:
        return False
    return True


def _wait_until(condition, timeout: float, message: str) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(POLL_INTERVAL_SECONDS)
    raise AssertionError(f"timed out after {timeout:.0f}s waiting for {message}")


@unittest.skipUnless(_configured(), "DATABASE_URL and CELERY_BROKER_URL with reachable services are required")
class BrokerLifecycleTest(unittest.TestCase):
    worker_process: subprocess.Popen[str] | None = None
    db: ThrowawayDatabase | None = None
    service: JobService | None = None

    @classmethod
    def setUpClass(cls) -> None:
        cls.db = ThrowawayDatabase(_database_url())
        with _alembic_config(cls.db.url) as config:
            command.upgrade(config, "head")

        engine = sa.create_engine(cls.db.url)
        publisher = CeleryJobPublisher(celery_app, queue_prefix=TEST_QUEUE_PREFIX)
        cls.service = JobService(
            jobs=SqlAlchemyJobRepository(engine),
            publisher=publisher,
            identifiers=_UuidIdentifiers(),
            clock=_RealClock(),
            audit=_QuietAuditLog(),
            default_max_attempts=3,
        )

        # A dedicated solo worker bound to the throwaway database and the isolated test queue.
        environment = dict(os.environ)
        environment["DATABASE_URL"] = cls.db.url
        cls.worker_process = subprocess.Popen(
            [
                "celery",
                "-A",
                "app.worker",
                "worker",
                "--pool=solo",
                "--concurrency=1",
                "-Q",
                f"{TEST_QUEUE_PREFIX}.diagnostic",
                "--loglevel=warning",
                "--without-gossip",
                "--without-mingle",
                "--without-heartbeat",
            ],
            cwd=API_ROOT,
            env=environment,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        _wait_until(
            lambda: bool(celery_app.control.inspect(timeout=0.5).ping()),
            30.0,
            "the test worker to answer an inspect ping",
        )

    @classmethod
    def tearDownClass(cls) -> None:
        if cls.worker_process is not None:
            cls.worker_process.terminate()
            try:
                cls.worker_process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                cls.worker_process.kill()
                cls.worker_process.wait(timeout=10)
        if cls.db is not None:
            cls.db.drop()

    def _enqueue(self, **kwargs: object):
        assert self.service is not None
        merged = {"job_type": "diagnostic", "idempotency_key": f"it-{uuid.uuid4().hex}"}
        merged.update(kwargs)
        return self.service.enqueue(**merged)

    def _job_row(self, job_id: str):
        assert self.service is not None
        return self.service.get(job_id)

    def test_enqueued_job_runs_to_succeeded_with_one_attempt(self) -> None:
        job = self._enqueue()
        _wait_until(
            lambda: (row := self._job_row(job.id)) is not None and row.status.value == "succeeded",
            DELIVERY_TIMEOUT_SECONDS,
            f"job {job.id} to reach succeeded",
        )
        row = self._job_row(job.id)
        assert row is not None
        # `attempts` counts failures, not deliveries: a first-try success has zero.
        self.assertEqual(row.attempts, 0)
        self.assertIsNotNone(row.started_at)
        self.assertIsNotNone(row.finished_at)

    def test_duplicate_delivery_does_not_duplicate_work(self) -> None:
        job = self._enqueue()
        # A second pointer for the same row, as a broker redelivery or a replaying publisher produces.
        celery_app.send_task(
            "app.workers.diagnostic.process",
            args=[job.id],
            queue=f"{TEST_QUEUE_PREFIX}.diagnostic",
            headers={"job_id": job.id, "job_type": "diagnostic"},
        )
        _wait_until(
            lambda: (row := self._job_row(job.id)) is not None and row.status.value == "succeeded",
            DELIVERY_TIMEOUT_SECONDS,
            f"job {job.id} to reach succeeded despite the duplicate delivery",
        )
        row = self._job_row(job.id)
        assert row is not None
        self.assertEqual(row.attempts, 0)

        # A repeat enqueue with the same idempotency key collapses onto the same row as well.
        again = self.service.enqueue(job_type="diagnostic", idempotency_key=job.idempotency_key)
        self.assertEqual(again.id, job.id)

    def test_poison_job_dead_after_ceiling_through_real_redeliveries(self) -> None:
        job = self._enqueue(correlation_id="poison", max_attempts=3)
        deadline = time.monotonic() + 120.0
        row = self._job_row(job.id)
        while time.monotonic() < deadline:
            row = self._job_row(job.id)
            assert row is not None
            if row.status.value == "dead":
                break
            time.sleep(POLL_INTERVAL_SECONDS)
        else:
            assert row is not None
            self.fail(
                "poison job never dead-lettered; "
                f"final status={row.status.value} attempts={row.attempts} "
                f"last_error={row.last_error!r}"
            )
        row = self._job_row(job.id)
        assert row is not None
        self.assertEqual(row.attempts, 3)
        self.assertIn("canned diagnostic failure probe", row.last_error or "")

    def test_delivery_racing_a_cancellation_is_a_noop(self) -> None:
        job = self._enqueue()
        cancelled = self.service.cancel(job_id=job.id, reason="broker race test")
        self.assertEqual(cancelled.status.value, "cancelled")
        # A delivery that was already in flight when the cancel landed: the guards refuse the claim.
        celery_app.send_task(
            "app.workers.diagnostic.process",
            args=[job.id],
            queue=f"{TEST_QUEUE_PREFIX}.diagnostic",
            headers={"job_id": job.id, "job_type": "diagnostic"},
        )
        time.sleep(3.0)
        row = self._job_row(job.id)
        assert row is not None
        self.assertEqual(row.status.value, "cancelled")
        self.assertEqual(row.attempts, 0)

    def test_job_transitions_stream_progress_through_real_redis(self) -> None:
        """The worker's transitions publish progress events; the stream replays them monotonic."""
        bus = RedisProgressBus(os.environ["REDIS_URL"])
        job = self._enqueue()
        _wait_until(
            lambda: (row := self._job_row(job.id)) is not None and row.status.value == "succeeded",
            DELIVERY_TIMEOUT_SECONDS,
            f"job {job.id} to reach succeeded",
        )

        # Full history from the stream start: the worker's claim (running) and succeed transitions.
        replayed = list(bus.read(job.id, after=PROGRESS_STREAM_START, block_seconds=0))
        self.assertGreaterEqual(len(replayed), 2)
        statuses = [event.status.value for _, event in replayed]
        self.assertEqual(statuses[0], "running")
        self.assertEqual(statuses[-1], "succeeded")
        ids = [stream_id for stream_id, _ in replayed]
        self.assertEqual(ids, sorted(ids))  # monotonic, lexicographically increasing
        for _, event in replayed:
            # Structural payload policy: every event belongs to the subscribed job.
            self.assertEqual(event.job_id, job.id)

        # Resuming after the first id yields only the strictly-later events.
        resumed = list(bus.read(job.id, after=ids[0], block_seconds=0))
        self.assertEqual([stream_id for stream_id, _ in resumed], ids[1:])

        # Each job has its own stream: the other job's id never appears on this one.
        other = self._enqueue()
        self.assertNotEqual(other.id, job.id)
        for _, event in replayed:
            self.assertNotEqual(event.job_id, other.id)


if __name__ == "__main__":
    unittest.main()
