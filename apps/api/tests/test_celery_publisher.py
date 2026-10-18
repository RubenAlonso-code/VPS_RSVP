"""The Celery publisher routes every job type in the vocabulary.

The hermetic suite uses the in-memory publisher, so a missing route in `_TASK_ROUTES` only
surfaces on the live stack — it did, as a 500 on the first export request after F5-06 (the
broker integration tests here skip without a broker). These tests pin the routing through the
public `publish()` contract with a recording fake, and the completeness check makes the gap
class impossible: the job-type vocabulary is open, so an unknown type must fail loudly here
instead of in production.
"""

from __future__ import annotations

from datetime import UTC, datetime

from app.adapters.celery_publisher import CeleryJobPublisher
from app.domain.jobs import Job, JobStatus, JobType


class _RecordingCelery:
    """The slice of the Celery app the publisher uses, recording each dispatch."""

    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def send_task(
        self,
        name: str,
        args: list[str] | None = None,
        queue: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.calls.append({"name": name, "args": args, "queue": queue, "headers": headers})


def _job(job_type: JobType, key: str) -> Job:
    return Job(
        id=f"job-{key}",
        job_type=job_type,
        status=JobStatus.QUEUED,
        attempts=0,
        max_attempts=3,
        idempotency_key=key,
        tenant_id="tenant-1",
        correlation_id="req-1",
        created_at=datetime(2026, 1, 5, 10, 0, tzinfo=UTC),
        started_at=None,
        finished_at=None,
        last_error=None,
    )


def _publish(celery: _RecordingCelery, job_type: JobType, key: str) -> dict[str, object]:
    CeleryJobPublisher(celery).publish(_job(job_type, key))  # type: ignore[arg-type]
    return celery.calls[-1]


class TestRouting:
    def test_every_job_type_is_routable(self) -> None:
        celery = _RecordingCelery()
        for job_type in JobType:
            call = _publish(celery, job_type, f"key-{job_type.value}")
            assert call["name"], f"{job_type.value} must route to a registered task"
            assert call["queue"], f"{job_type.value} must route to a queue"

    def test_export_activity_routes_to_the_ingest_task_on_its_own_queue(self) -> None:
        call = _publish(_RecordingCelery(), JobType.EXPORT_ACTIVITY, "key-export")
        assert call["name"] == "app.workers.ingest.process"
        assert call["queue"] == "jobs.export"
        assert call["args"] == ["job-key-export"]

    def test_correct_document_routes_to_the_ingest_task_on_its_own_queue(self) -> None:
        call = _publish(_RecordingCelery(), JobType.CORRECT_DOCUMENT, "key-correct")
        assert call["name"] == "app.workers.ingest.process"
        assert call["queue"] == "jobs.correct"
        assert call["args"] == ["job-key-correct"]

    def test_existing_routes_are_untouched(self) -> None:
        celery = _RecordingCelery()
        ingest = _publish(celery, JobType.INGEST_DOCUMENT, "key-ingest")
        assert ingest["name"] == "app.workers.ingest.process"
        assert ingest["queue"] == "jobs.ingest"
        deleter = _publish(celery, JobType.DELETE_DOCUMENT, "key-delete")
        assert deleter["name"] == "app.workers.deleter.process"
        assert deleter["queue"] == "jobs.delete"
        diagnostic = _publish(celery, JobType.DIAGNOSTIC, "key-diagnostic")
        assert diagnostic["name"] == "app.workers.diagnostic.process"
        assert diagnostic["queue"] == "jobs.diagnostic"
