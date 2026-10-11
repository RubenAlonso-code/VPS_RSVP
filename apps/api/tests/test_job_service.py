"""The job service over HTTP-free in-memory adapters: guards, idempotency, ordering.

The API and worker behavior is proven in `test_jobs_api.py` and `test_diagnostic_task.py`; these tests
prove the rules those layers inherit: every state change passes a guard, one
`(job_type, idempotency_key)` pair is exactly one job, the row exists before the publish (so a broker
failure leaves a visible `queued` row, never a phantom job), and the retry ceiling dead-letters in the
service, not in a broker queue.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest
from app.adapters.memory.audit import RecordingAuditLog
from app.adapters.memory.identity import CountingIdGenerator, FixedClock
from app.adapters.memory.jobs import InMemoryJobPublisher, InMemoryJobRepository
from app.adapters.memory.progress import InMemoryJobProgressBus
from app.application.jobs import JobService
from app.domain.errors import InvalidJobState, InvalidValue
from app.domain.jobs import JobStatus

BASE_TIME = datetime(2026, 10, 8, 12, 0, tzinfo=UTC)
TENANT = "tenant-1"


@dataclass
class JobHarness:
    """The job service wired to in-memory adapters, plus the adapters a test asserts against."""

    service: JobService
    jobs: InMemoryJobRepository
    publisher: InMemoryJobPublisher
    clock: FixedClock
    audit: RecordingAuditLog
    progress: InMemoryJobProgressBus | None = None


def build_job_harness(*, default_max_attempts: int = 3, progress: InMemoryJobProgressBus | None = None) -> JobHarness:
    jobs = InMemoryJobRepository()
    publisher = InMemoryJobPublisher()
    clock = FixedClock(BASE_TIME)
    audit = RecordingAuditLog()
    service = JobService(
        jobs=jobs,
        publisher=publisher,
        identifiers=CountingIdGenerator(prefix="job"),
        clock=clock,
        audit=audit,
        default_max_attempts=default_max_attempts,
        progress=progress,
    )
    return JobHarness(service=service, jobs=jobs, publisher=publisher, clock=clock, audit=audit, progress=progress)


def enqueue(
    harness: JobHarness,
    key: str = "key-1",
    *,
    tenant_id: str | None = TENANT,
    correlation_id: str | None = None,
    max_attempts: int | None = None,
):
    return harness.service.enqueue(
        job_type="diagnostic",
        idempotency_key=key,
        tenant_id=tenant_id,
        correlation_id=correlation_id,
        max_attempts=max_attempts,
    )


# --------------------------------------------------------------------- the guarded happy path


def test_a_job_claims_from_queued_and_runs_to_succeeded() -> None:
    harness = build_job_harness()
    job = enqueue(harness)

    assert job.status is JobStatus.QUEUED
    claimed = harness.service.claim(job_id=job.id)
    assert claimed.status is JobStatus.RUNNING
    assert claimed.started_at == BASE_TIME

    harness.clock.advance(timedelta(minutes=1))
    completed = harness.service.succeed(job_id=job.id)
    assert completed.status is JobStatus.SUCCEEDED
    assert completed.finished_at == BASE_TIME + timedelta(minutes=1)
    assert harness.jobs.get(job.id).status is JobStatus.SUCCEEDED


def test_a_terminal_job_refuses_every_operational_transition() -> None:
    harness = build_job_harness()
    job = enqueue(harness)
    harness.service.claim(job_id=job.id)
    harness.service.succeed(job_id=job.id)

    with pytest.raises(InvalidJobState):
        harness.service.claim(job_id=job.id)
    with pytest.raises(InvalidJobState):
        harness.service.succeed(job_id=job.id)
    with pytest.raises(InvalidJobState):
        harness.service.fail(job_id=job.id, error="late failure")
    with pytest.raises(InvalidJobState):
        harness.service.retry(job_id=job.id)


# --------------------------------------------------------------------- cancel vs complete, both orders


def test_a_cancel_that_wins_the_race_blocks_completion() -> None:
    harness = build_job_harness()
    job = enqueue(harness)
    harness.service.claim(job_id=job.id)
    cancelled = harness.service.cancel(job_id=job.id, reason="operator stopped it")
    assert cancelled.status is JobStatus.CANCELLED

    with pytest.raises(InvalidJobState):
        harness.service.succeed(job_id=job.id)
    with pytest.raises(InvalidJobState):
        harness.service.claim(job_id=job.id)
    with pytest.raises(InvalidJobState):
        harness.service.fail(job_id=job.id, error="boom")
    assert harness.jobs.get(job.id).status is JobStatus.CANCELLED


def test_a_cancel_that_loses_the_race_is_a_recorded_noop() -> None:
    harness = build_job_harness()
    job = enqueue(harness)
    harness.service.claim(job_id=job.id)
    harness.service.succeed(job_id=job.id)

    # Second writer must not fail, and must never overwrite the terminal state.
    unchanged = harness.service.cancel(job_id=job.id)
    assert unchanged.status is JobStatus.SUCCEEDED
    assert unchanged.finished_at is not None
    assert harness.jobs.get(job.id).status is JobStatus.SUCCEEDED
    noop = [r for r in harness.audit.records if r.action == "cancel_job"]
    assert [r.outcome for r in noop] == ["noop"]
    assert "already succeeded" in noop[0].reason


def test_a_queued_job_can_be_cancelled_without_running() -> None:
    harness = build_job_harness()
    job = enqueue(harness)
    cancelled = harness.service.cancel(job_id=job.id)
    assert cancelled.status is JobStatus.CANCELLED
    with pytest.raises(InvalidJobState):
        harness.service.claim(job_id=job.id)


# --------------------------------------------------------------------- duplicate delivery


def test_a_second_claim_of_a_running_job_is_refused() -> None:
    """The duplicate-delivery guard: two workers cannot both hold one job."""
    harness = build_job_harness()
    job = enqueue(harness)
    harness.service.claim(job_id=job.id)

    with pytest.raises(InvalidJobState):
        harness.service.claim(job_id=job.id)
    assert harness.jobs.get(job.id).status is JobStatus.RUNNING
    # The first holder completes; the duplicate's refusal did not disturb the attempt.
    assert harness.service.succeed(job_id=job.id).status is JobStatus.SUCCEEDED


# --------------------------------------------------------------------- idempotency


def test_a_duplicate_enqueue_collapses_onto_the_same_job() -> None:
    harness = build_job_harness()
    first = enqueue(harness, "same-key")
    second = enqueue(harness, "same-key")

    assert second.id == first.id
    # The collapse republished the still-queued job: two deliveries of one job, one row.
    assert len(harness.publisher.pending) == 2
    assert all(published.id == first.id for published in harness.publisher.pending)
    # A different key is a different job, not a collapse.
    other = enqueue(harness, "other-key")
    assert other.id != first.id


def test_keys_are_normalized_but_blanks_and_unknown_types_are_refused() -> None:
    harness = build_job_harness()
    keyed = enqueue(harness, "  padded-key  ")
    assert enqueue(harness, "padded-key").id == keyed.id

    with pytest.raises(InvalidValue):
        enqueue(harness, "   ")
    with pytest.raises(InvalidValue):
        harness.service.enqueue(job_type="no-such-type", idempotency_key="k")


def test_republish_on_queued_heals_a_failed_publish() -> None:
    """The recovery path for a broker failure: retry the enqueue, collapse, and deliver what was lost."""
    harness = build_job_harness()
    harness.publisher.fail_next_publish_with = RuntimeError("broker down")
    with pytest.raises(RuntimeError, match="broker down"):
        enqueue(harness, "heal-me")

    # The row exists and is queued: the caller was told about the failure, the job was not lost.
    stranded = harness.service.find_by_idempotency_key(job_type="diagnostic", idempotency_key="heal-me")
    assert stranded is not None
    assert stranded.status is JobStatus.QUEUED

    healed = enqueue(harness, "heal-me")
    assert healed.id == stranded.id
    assert [published.id for published in harness.publisher.drain()] == [stranded.id]
    failures = [r for r in harness.audit.records if r.outcome == "failed"]
    assert any("publish failed" in r.reason for r in failures)


# --------------------------------------------------------------------- fail, retry, dead


def test_failure_then_retry_then_failure_exhausts_the_ceiling() -> None:
    harness = build_job_harness()
    job = enqueue(harness, "retry-me", max_attempts=2)

    harness.service.claim(job_id=job.id)
    failed = harness.service.fail(job_id=job.id, error="boom")
    assert failed.status is JobStatus.FAILED
    assert failed.attempts == 1
    assert failed.last_error == "boom"
    assert failed.finished_at is not None

    requeued = harness.service.retry(job_id=job.id)
    assert requeued.status is JobStatus.QUEUED
    assert requeued.attempts == 1
    assert requeued.started_at is None and requeued.finished_at is None

    harness.service.claim(job_id=job.id)
    dead = harness.service.fail(job_id=job.id, error="boom again")
    assert dead.status is JobStatus.DEAD
    assert dead.attempts == 2

    # Dead is terminal: the guards refuse everything, including the retry operation.
    with pytest.raises(InvalidJobState):
        harness.service.retry(job_id=job.id)
    with pytest.raises(InvalidJobState):
        harness.service.claim(job_id=job.id)


def test_a_single_attempt_ceiling_dead_letters_on_the_first_failure() -> None:
    harness = build_job_harness()
    job = enqueue(harness, "fragile", max_attempts=1)
    harness.service.claim(job_id=job.id)

    dead = harness.service.fail(job_id=job.id, error="poison")
    assert dead.status is JobStatus.DEAD
    assert dead.attempts == 1


def test_a_recorded_failure_requires_an_error_message() -> None:
    harness = build_job_harness()
    job = enqueue(harness, "message")
    harness.service.claim(job_id=job.id)

    with pytest.raises(InvalidValue):
        harness.service.fail(job_id=job.id, error="   ")
    assert harness.jobs.get(job.id).attempts == 0
    assert harness.jobs.get(job.id).status is JobStatus.RUNNING


def test_last_error_is_flattened_and_bounded() -> None:
    harness = build_job_harness()
    job = enqueue(harness, "noise", max_attempts=1)
    harness.service.claim(job_id=job.id)

    failed = harness.service.fail(job_id=job.id, error="line one\nline two\t with  gaps")
    assert failed.last_error == "line one line two with gaps"


def test_correlation_and_timing_travel_with_the_job() -> None:
    harness = build_job_harness()
    job = enqueue(harness, "corr", correlation_id="req-9")
    assert job.correlation_id == "req-9"
    assert job.created_at == BASE_TIME
    claimed = harness.service.claim(job_id=job.id)
    assert claimed.started_at == BASE_TIME


# --------------------------------------------------------------------- progress broadcasts (F1-05)


def test_progress_events_are_broadcast_after_the_row_is_saved() -> None:
    bus = InMemoryJobProgressBus()
    harness = build_job_harness(progress=bus)
    job = enqueue(harness)
    # Enqueue itself broadcasts nothing: the bus carries transitions, not creation.
    assert bus.history(job.id) == ()

    harness.service.claim(job_id=job.id)
    events = bus.history(job.id)
    assert [(streamed[1].status, streamed[1].attempts) for streamed in events] == [(JobStatus.RUNNING, 0)]
    assert events[0][1].job_id == job.id
    assert events[0][1].job_type is job.job_type
    # The row already agrees with the last broadcast: the save precedes the publish, never the reverse.
    assert harness.jobs.get(job.id).status is JobStatus.RUNNING

    harness.clock.advance(timedelta(minutes=1))
    harness.service.succeed(job_id=job.id)
    assert [streamed[1].status for streamed in bus.history(job.id)] == [
        JobStatus.RUNNING,
        JobStatus.SUCCEEDED,
    ]


def test_progress_events_carry_the_recorded_attempt_count() -> None:
    bus = InMemoryJobProgressBus()
    harness = build_job_harness(progress=bus)
    job = enqueue(harness)
    harness.service.claim(job_id=job.id)
    harness.service.fail(job_id=job.id, error="attempt failed")

    statuses = [(streamed[1].status, streamed[1].attempts) for streamed in bus.history(job.id)]
    assert statuses == [(JobStatus.RUNNING, 0), (JobStatus.FAILED, 1)]


def test_an_exploding_progress_bus_never_fails_a_transition() -> None:
    class ExplodingBus:
        """A broker outage, simulated: every publish raises."""

        def publish(self, job_id, event):
            raise RuntimeError("broker down")

        def read(self, *args, **kwargs):
            return iter(())

    harness = build_job_harness(progress=ExplodingBus())  # type: ignore[arg-type]
    job = enqueue(harness)

    claimed = harness.service.claim(job_id=job.id)
    assert claimed.status is JobStatus.RUNNING
    assert harness.jobs.get(job.id).status is JobStatus.RUNNING

    harness.clock.advance(timedelta(minutes=1))
    succeeded = harness.service.succeed(job_id=job.id)
    assert succeeded.status is JobStatus.SUCCEEDED
    assert harness.jobs.get(job.id).status is JobStatus.SUCCEEDED
