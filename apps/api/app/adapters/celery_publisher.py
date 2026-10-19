"""Celery publisher adapter for the `JobPublisher` port.

The only place in this package that knows Celery exists on the enqueue side (package scope decision 3):
the service layer speaks the port, and unit tests stay hermetic behind the in-memory publisher. This
adapter translates a queued `Job` into one broker message.

What travels (package scope decision 1): the job's opaque id and its correlation id — nothing else. The
message is a pointer, not a payload; when a worker picks it up it loads the authoritative state from
PostgreSQL through the job service. A stale, duplicated, or replayed message therefore cannot resurrect
a decision the job row has already made: the guards refuse it.

Routing: one queue per job type (`jobs.{task_module}`), so a slow or poisoned type cannot starve the
others and per-type attempt ceilings have a place to live. The task name follows the
`app.workers.{task_module}.process` convention the worker modules register under (package scope
decision 5); the Celery app itself is injected, never imported here, so this module can be composed
with any app — including a test app.

The mapping from a `JobType` value to its worker module is explicit, not a template: the job-type
vocabulary is open (`ingest_document`), while the worker modules are short and closed (`ingest`,
`deleter`). A template over the raw value silently routes to a task nobody registers — exactly the
gap the VS1 end-to-end journey exists to catch (package F3-06).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.domain.jobs import Job, JobType

if TYPE_CHECKING:
    from celery import Celery

DEFAULT_TASK_NAME_TEMPLATE = "app.workers.{task_module}.process"
DEFAULT_QUEUE_PREFIX = "jobs"

# Job type -> (worker module that registered the task, broker queue it consumes). The compose -Q
# wiring consumes the queue names; the queue keeps its short F2-03 name (`jobs.delete`) even though
# the module is `deleter`, so routing and consumption are pinned here, next to each other.
_TASK_ROUTES: dict[JobType, tuple[str, str]] = {
    JobType.DIAGNOSTIC: ("diagnostic", "diagnostic"),
    JobType.INGEST_DOCUMENT: ("ingest", "ingest"),
    JobType.DELETE_DOCUMENT: ("deleter", "delete"),
    JobType.CORRECT_DOCUMENT: ("ingest", "correct"),
    JobType.EXPORT_ACTIVITY: ("ingest", "export"),
    JobType.NLP_FEATURES: ("nlp_features", "nlp"),
    JobType.ENRICH_DOCUMENT: ("enrich", "enrich"),
}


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
        task_module, queue_name = _TASK_ROUTES[job.job_type]
        self._celery_app.send_task(
            self._task_name_template.format(task_module=task_module),
            args=[job.id],
            queue=f"{self._queue_prefix}.{queue_name}",
            headers=self._headers(job),
        )

    @staticmethod
    def _headers(job: Job) -> dict[str, str]:
        headers = {"job_id": job.id, "job_type": job.job_type.value}
        if job.correlation_id is not None:
            headers["correlation_id"] = job.correlation_id
        return headers
