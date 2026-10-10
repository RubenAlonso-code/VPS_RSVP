"""Celery publisher adapter for the `JobPublisher` port.

The only place in this package that knows Celery exists on the enqueue side (package scope decision 3):
the service layer speaks the port, and unit tests stay hermetic behind the in-memory publisher. This
adapter translates a queued `Job` into one broker message.

What travels (package scope decision 1): the job's opaque id and its correlation id — nothing else. The
message is a pointer, not a payload; when a worker picks it up it loads the authoritative state from
PostgreSQL through the job service. A stale, duplicated, or replayed message therefore cannot resurrect
a decision the job row has already made: the guards refuse it.

Routing: one queue per job type (`jobs.{job_type}`), so a slow or poisoned type cannot starve the
others and per-type attempt ceilings have a place to live. The task name follows the
`app.workers.{job_type}.process` convention the worker modules register under (package scope decision
5); the Celery app itself is injected, never imported here, so this module can be composed with any
app — including a test app.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.domain.jobs import Job

if TYPE_CHECKING:
    from celery import Celery

DEFAULT_TASK_NAME_TEMPLATE = "app.workers.{job_type}.process"
DEFAULT_QUEUE_PREFIX = "jobs"


class CeleryJobPublisher:
    """Publishes queued jobs to their per-type queue through the injected Celery app."""

    def __init__(
        self,
        celery_app: Celery,
        *,
        task_name_template: str = DEFAULT_TASK_NAME_TEMPLATE,
        queue_prefix: str = DEFAULT_QUEUE_PREFIX,
    ) -> None:
        self._celery_app = celery_app
        self._task_name_template = task_name_template
        self._queue_prefix = queue_prefix

    def publish(self, job: Job) -> None:
        self._celery_app.send_task(
            self._task_name_template.format(job_type=job.job_type.value),
            args=[job.id],
            queue=f"{self._queue_prefix}.{job.job_type.value}",
            headers=self._headers(job),
        )

    @staticmethod
    def _headers(job: Job) -> dict[str, str]:
        headers = {"job_id": job.id, "job_type": job.job_type.value}
        if job.correlation_id is not None:
            headers["correlation_id"] = job.correlation_id
        return headers
