"""The diagnostic task run directly against an in-memory stack: no broker, no database.

The lifecycle rules are proven in `test_job_service.py`; these tests prove the task honors them at the
delivery boundary: a duplicate delivery is a logged no-op that does not duplicate work, a failure is
recorded through the service (which owns the retry policy — Celery's own retry machinery is unused),
a retry is scheduled only while the ceiling has room, and a job that exhausts its ceiling rests in
`dead`.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any

import pytest
from app.adapters.memory.audit import RecordingAuditLog
from app.adapters.memory.identity import CountingIdGenerator, FixedClock
from app.adapters.memory.jobs import InMemoryJobPublisher, InMemoryJobRepository
from app.application.jobs import JobService
from app.domain.errors import InvalidValue
from app.domain.jobs import Job, JobStatus
from app.workers import diagnostic
from tests.helpers import BASE_TIME

TENANT = "tenant-1"


def _marker_digest(job_id: str) -> str:
    return hashlib.sha256(f"{diagnostic.MARKER_PREFIX}{job_id}".encode()).hexdigest()


@dataclass
class TaskHarness:
    """The task's process-wide service swapped for an in-memory stack, plus the retry spy."""

    service: JobService
    jobs: InMemoryJobRepository
    publisher: InMemoryJobPublisher
    audit: RecordingAuditLog
    scheduled: list[dict] = field(default_factory=list)
    real_schedule_retry: Any = None  # the module's own `schedule_retry`, captured before the spy replaces it

    def enqueue(self, key: str, *, tenant_id: str | None = TENANT, max_attempts: int | None = None) -> Job:
        job = self.service.enqueue(
            job_type="diagnostic",
            idempotency_key=key,
            tenant_id=tenant_id,
            correlation_id=None,
            max_attempts=max_attempts,
        )
        self.publisher.drain()  # play the broker: the delivery the task receives is the job id
        return job

    def records(self, action: str, outcome: str) -> list:
        return [r for r in self.audit.records if r.action == action and r.outcome == outcome]


@pytest.fixture()
def harness(monkeypatch: pytest.MonkeyPatch) -> TaskHarness:
    jobs = InMemoryJobRepository()
    publisher = InMemoryJobPublisher()
    audit = RecordingAuditLog()
    service = JobService(
        jobs=jobs,
        publisher=publisher,
        identifiers=CountingIdGenerator(prefix="job"),
        clock=FixedClock(BASE_TIME),
        audit=audit,
    )
    monkeypatch.setattr(diagnostic, "_job_service", service)
    built = TaskHarness(
        service=service,
        jobs=jobs,
        publisher=publisher,
        audit=audit,
        real_schedule_retry=diagnostic.schedule_retry,
    )
    monkeypatch.setattr(
        diagnostic,
        "schedule_retry",
        lambda job, *, correlation_id=None, countdown=0.0, queue=diagnostic.TASK_QUEUE: built.scheduled.append(
            {"job_id": job.id, "correlation_id": correlation_id, "countdown": countdown, "queue": queue}
        ),
    )
    return built


# --------------------------------------------------------------------- the success path


def test_a_delivered_job_claims_runs_and_succeeds(harness: TaskHarness) -> None:
    job = harness.enqueue("happy")

    result = diagnostic.process(job.id)

    assert result == _marker_digest(job.id)
    stored = harness.jobs.get(job.id)
    assert stored.status is JobStatus.SUCCEEDED
    assert stored.started_at is not None and stored.finished_at is not None
    assert stored.last_error is None


def test_the_digest_is_deterministic_and_marks_the_job(harness: TaskHarness) -> None:
    first = harness.enqueue("digest-1")
    second = harness.enqueue("digest-2")
    assert diagnostic.diagnostic_digest(first.id) == _marker_digest(first.id)
    assert diagnostic.diagnostic_digest(first.id) != diagnostic.diagnostic_digest(second.id)


# --------------------------------------------------------------------- duplicate delivery


def test_a_duplicate_delivery_of_a_finished_job_is_a_noop(harness: TaskHarness) -> None:
    job = harness.enqueue("duplicate")
    diagnostic.process(job.id)

    result = diagnostic.process(job.id)  # the same message delivered twice (at-least-once broker)

    assert result == job.id  # the no-op returns the job, not a second digest
    assert harness.jobs.get(job.id).status is JobStatus.SUCCEEDED
    assert len(harness.records("claim_job", "denied")) == 1
    assert len(harness.records("succeed_job", "allowed")) == 1  # the work was not duplicated


def test_a_delivery_of_a_job_another_worker_holds_is_a_noop(harness: TaskHarness) -> None:
    job = harness.enqueue("held")
    harness.service.claim(job_id=job.id)  # another worker claimed it first

    result = diagnostic.process(job.id)

    assert result == job.id
    assert harness.jobs.get(job.id).status is JobStatus.RUNNING
    assert harness.service.succeed(job_id=job.id).status is JobStatus.SUCCEEDED


def test_a_delivery_for_an_unknown_job_fails_loudly(harness: TaskHarness) -> None:
    with pytest.raises(InvalidValue):
        diagnostic.process("no-such-job")


# --------------------------------------------------------------------- failure and retry policy


def test_a_failure_is_recorded_and_a_retry_is_scheduled(harness: TaskHarness, monkeypatch) -> None:
    job = harness.enqueue("flaky")  # default ceiling of 3 attempts
    original_digest = diagnostic.diagnostic_digest

    def poison(job_id: str) -> str:
        raise RuntimeError("boom")

    monkeypatch.setattr(diagnostic, "diagnostic_digest", poison)
    result = diagnostic.process(job.id)

    stored = harness.jobs.get(job.id)
    assert stored.status is JobStatus.QUEUED  # requeued by the service before the retry message exists
    assert stored.attempts == 1
    assert stored.last_error == "RuntimeError: boom"
    assert [entry["job_id"] for entry in harness.scheduled] == [job.id]
    assert harness.scheduled[0]["countdown"] > 0
    assert "retry" in result.lower()

    # The scheduled retry arrives and succeeds: same id, clean slate, no further scheduling.
    monkeypatch.setattr(diagnostic, "diagnostic_digest", original_digest)
    assert diagnostic.process(job.id) == _marker_digest(job.id)
    assert harness.jobs.get(job.id).status is JobStatus.SUCCEEDED
    assert len(harness.scheduled) == 1


def test_exhausting_the_ceiling_lands_the_job_in_dead_without_a_retry(
    harness: TaskHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = harness.enqueue("poison", max_attempts=2)

    def poison(job_id: str) -> str:
        raise ValueError("bad")

    monkeypatch.setattr(diagnostic, "diagnostic_digest", poison)

    diagnostic.process(job.id)  # first attempt: failed, then requeued, retry scheduled
    stored = harness.jobs.get(job.id)
    assert stored.status is JobStatus.QUEUED
    assert stored.attempts == 1
    assert len(harness.scheduled) == 1

    diagnostic.process(job.id)  # second delivery (the scheduled retry): the ceiling is reached
    stored = harness.jobs.get(job.id)
    assert stored.status is JobStatus.DEAD
    assert stored.attempts == 2
    assert stored.last_error == "ValueError: bad"
    assert len(harness.scheduled) == 1  # no retry message for the dead job

    diagnostic.process(job.id)  # a straggler delivery is a guard refusal, never a resurrection
    assert harness.jobs.get(job.id).status is JobStatus.DEAD
    assert len(harness.scheduled) == 1


def test_a_single_attempt_ceiling_dead_letters_on_the_first_failure(
    harness: TaskHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = harness.enqueue("fragile", max_attempts=1)

    def poison(job_id: str) -> str:
        raise ValueError("bad")

    monkeypatch.setattr(diagnostic, "diagnostic_digest", poison)

    diagnostic.process(job.id)

    assert harness.jobs.get(job.id).status is JobStatus.DEAD
    assert harness.scheduled == []


def test_backoff_grows_and_stays_bounded() -> None:
    ascending = [diagnostic.backoff_seconds(attempt) for attempt in (1, 2, 3, 4)]
    assert ascending == sorted(ascending)
    assert all(delay > 0 for delay in ascending)
    assert max(ascending) <= diagnostic.BACKOFF_MAX_SECONDS * (1 + diagnostic.BACKOFF_JITTER_FRACTION)


# --------------------------------------------------------------------- correlation and registration


def test_correlation_id_flows_from_headers_into_the_service(harness: TaskHarness) -> None:
    job = harness.service.enqueue(
        job_type="diagnostic",
        idempotency_key="correlated",
        tenant_id=TENANT,
        correlation_id="req-9",
    )
    harness.publisher.drain()

    diagnostic.process.apply(
        args=[job.id],
        headers={"job_id": job.id, "job_type": "diagnostic", "correlation_id": "req-9"},
    )

    stored = harness.jobs.get(job.id)
    assert stored.status is JobStatus.SUCCEEDED
    for action in ("claim_job", "succeed_job"):
        assert all(record.request_id == "req-9" for record in harness.audit.records if record.action == action)


def test_the_task_is_registered_under_the_publisher_convention() -> None:
    from app.worker import celery_app

    assert diagnostic.TASK_NAME == "app.workers.diagnostic.process"
    assert diagnostic.TASK_NAME in celery_app.tasks
    assert diagnostic.TASK_QUEUE == "jobs.diagnostic"


def test_schedule_retry_sends_a_delayed_self_delivery(harness: TaskHarness, monkeypatch) -> None:
    sent: list[dict] = []
    job = harness.enqueue("reschedule")
    monkeypatch.setattr(diagnostic.celery_app, "send_task", lambda *args, **kw: sent.append({"args": args, "kw": kw}))

    # The module's real scheduling path, not the fixture's spy: this test exists to prove what it sends.
    harness.real_schedule_retry(job, correlation_id="req-5", countdown=7.5, queue=diagnostic.TASK_QUEUE)

    assert len(sent) == 1
    call = sent[0]
    assert call["args"][0] == diagnostic.TASK_NAME
    assert call["kw"]["args"] == [job.id]
    assert call["kw"]["queue"] == diagnostic.TASK_QUEUE
    assert call["kw"]["countdown"] == 7.5
    assert call["kw"]["headers"]["correlation_id"] == "req-5"


# --------------------------------------------------------------------- the boot self check


def test_the_worker_startup_self_check_refuses_an_unreachable_store() -> None:
    with pytest.raises(RuntimeError, match="job store is unreachable"):
        diagnostic.assert_job_store_reachable("postgresql+psycopg://nobody:secret@localhost:1/none")


def test_the_worker_startup_self_check_accepts_a_reachable_store() -> None:
    # sqlite is a real SQLAlchemy engine answering SELECT 1: the happy path of the boot check.
    diagnostic.assert_job_store_reachable("sqlite:///:memory:")


def test_the_worker_startup_self_check_without_a_database_url_boots_with_a_warning() -> None:
    diagnostic.assert_job_store_reachable("")  # the in-memory posture: loud, but not fatal
