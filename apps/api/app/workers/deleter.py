"""The document deletion task: claim, sweep, finalize the tombstone (package F2-05).

The lifecycle reference implementation lives in `app.workers.diagnostic` and the first task with
real side effects in `app.workers.ingest`; everything they proved applies here unchanged: the
delivery is a pointer (the job's opaque id), the first act is a claim through the `JobService`
whose guards refuse duplicate work, and the row — not the broker — is the authority. No Celery
retry is configured; on failure the task records the attempt through `fail`, and only while
attempts remain requeues through `retry` and schedules its own redelivery with jittered backoff,
back to the queue the delivery was consumed from.

What is new here is the *deletion sweep's* idempotence contract (F2-05 scope decision 4): every
step tolerates already-deleted state, so a retry after a partial failure converges — canonical
rows purged twice are the same as purged once, references gone are a no-op, and the tombstone
carries the report that says what the successful sweep removed. The tombstone — not the broker —
is what a client polls afterwards.
"""

from __future__ import annotations

import logging
import random
from typing import Any

from celery import Task
from celery.signals import worker_init
from sqlalchemy import create_engine, text

from app.adapters.runtime import build_deletion_service, build_job_service
from app.application.deletion import DeletionService
from app.application.jobs import JobService
from app.domain.errors import InvalidJobState, InvalidValue
from app.domain.jobs import Job, is_retry_eligible
from app.settings.config import get_settings
from app.worker import celery_app

__all__ = [
    "TASK_NAME",
    "TASK_QUEUE",
    "assert_job_store_reachable",
    "backoff_seconds",
    "deletion_service",
    "job_service",
    "process",
    "schedule_retry",
    "use_deletion_service",
    "use_job_service",
]

logger = logging.getLogger(__name__)

# One queue per job type (ADR 0013): a poisoned deletion cannot starve ingestions or diagnostics,
# and deletion is exactly the work you want isolated from everything else.
TASK_NAME = "app.workers.deleter.process"
TASK_QUEUE = "jobs.delete"

# Retry backoff: exponential with jitter, owned here because the service owns the policy decision and
# this module owns only the delay. Deletion failures are usually transient (storage hiccups), so the
# ceiling is what stops pathological loops; the backoff just decorrelates.
BACKOFF_BASE_SECONDS = 2.0
BACKOFF_JITTER_FRACTION = 0.25
BACKOFF_MAX_SECONDS = 600.0

_job_service: JobService | None = None
_deletion_service: DeletionService | None = None


def job_service() -> JobService:
    """Return the worker's job service, composing it from the settings on first use."""
    global _job_service
    if _job_service is None:
        # redis_url wires the progress bus: without it the worker's transitions would never publish
        # progress events, and the SSE stream subscribers watch would stay silent.
        settings = get_settings()
        _job_service = build_job_service(database_url=settings.database_url, redis_url=settings.redis_url)
    return _job_service


def use_job_service(service: JobService | None) -> None:
    """Install (or clear, passing None) the process-wide job service: a composition seam for tests."""
    global _job_service
    _job_service = service


def deletion_service() -> DeletionService:
    """Return the worker's deletion service, composing it from the settings on first use.

    The job service instance is shared with the job lifecycle: one authority per process for job
    state, exactly as the composition docstrings promise.
    """
    global _deletion_service
    if _deletion_service is None:
        settings = get_settings()
        _deletion_service = build_deletion_service(
            database_url=settings.database_url,
            storage_endpoint=settings.object_storage_endpoint,
            storage_region=settings.object_storage_region,
            storage_bucket=settings.object_storage_bucket,
            storage_access_key=settings.object_storage_access_key,
            storage_secret_key=settings.object_storage_secret_key,
            storage_force_path_style=settings.object_storage_force_path_style,
            jobs=job_service(),
        )
    return _deletion_service


def use_deletion_service(service: DeletionService | None) -> None:
    """Install (or clear, passing None) the process-wide deletion service: a composition seam for tests."""
    global _deletion_service
    _deletion_service = service


def backoff_seconds(attempt: int) -> float:
    """Return the jittered exponential delay before the redelivery following attempt N."""
    base = min(BACKOFF_BASE_SECONDS * (2 ** max(0, attempt - 1)), BACKOFF_MAX_SECONDS)
    return base + random.uniform(0, base * BACKOFF_JITTER_FRACTION)


def schedule_retry(job: Job, *, correlation_id: str | None, countdown: float, queue: str) -> None:
    """Re-deliver this task for a job the service has already requeued (row-before-publish holds)."""
    celery_app.send_task(
        TASK_NAME,
        args=[job.id],
        queue=queue,
        countdown=countdown,
        headers=_headers(job.id, correlation_id),
    )


def assert_job_store_reachable(database_url: str) -> None:
    """Prove the job store accepts connections, or refuse to let the worker run."""
    if not database_url:
        logger.warning("no DATABASE_URL configured; job state is in-memory and will not survive a restart")
        return
    engine = create_engine(database_url)
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception as error:
        raise RuntimeError("the job store is unreachable at worker start; refusing to run") from error
    finally:
        engine.dispose()


@worker_init.connect
def _verify_job_store_at_boot(**kwargs: Any) -> None:
    """Run the self check before the worker starts; a failure here aborts the boot, loudly."""
    assert_job_store_reachable(get_settings().database_url)


@celery_app.task(name=TASK_NAME, bind=True)
def process(self: Task, job_id: str) -> str:
    """One delivery of a deletion job: claim, sweep, succeed — or fail with policy.

    Returns a description of the outcome as a log convenience only: no application decision ever
    reads Celery's result backend (package scope decision 1).
    """
    jobs = job_service()
    deletion = deletion_service()
    correlation_id = _correlation_id_of(self.request)
    # Retries must return to the queue this delivery was consumed from (the routing key of a direct
    # exchange is the queue name), never to a statically assumed one.
    delivery_queue = str((getattr(self.request, "delivery_info", None) or {}).get("routing_key") or TASK_QUEUE)
    extras = {"job_id": job_id, "correlation_id": correlation_id, "task": TASK_NAME, "queue": delivery_queue}
    try:
        claimed = jobs.claim(job_id=job_id, request_id=correlation_id)
    except InvalidJobState:
        logger.info("deletion job not claimable; delivery is a no-op", extra=extras)
        return job_id
    except InvalidValue:
        logger.error("deletion delivery for an unknown job id", extra=extras)
        raise
    try:
        if claimed.tenant_id is None:
            raise InvalidValue("delete_document jobs are tenant-owned; a tenantless row is an invariant violation")
        report = deletion.run_deletion(
            document_id=_document_id_of(claimed),
            tenant_id=claimed.tenant_id,
            job_id=claimed.id,
        )
    except Exception as error:
        _record_failure(jobs, claimed, error, correlation_id, queue=delivery_queue)
        return _failure_description(claimed.id, error)
    jobs.succeed(job_id=job_id, request_id=correlation_id)
    logger.info(
        "deletion job succeeded",
        extra={
            **extras,
            "document_id": _document_id_of(claimed),
            "versions": report.canonical_versions_deleted,
            "objects_deleted": report.objects_deleted,
            "objects_deferred": report.objects_deferred,
        },
    )
    return f"document {_document_id_of(claimed)} deleted ({report.objects_deleted} objects removed)"


def _document_id_of(job: Job) -> str:
    """Resolve the document the job points at.

    The broker message carries only the job id, so the document lives in the authoritative row. The
    idempotency key (`delete:{document_id}`) is the only place the linkage exists today; parsing it
    is deliberate and bounded — an unparseable key is an invariant violation, refused loudly rather
    than guessed.
    """
    prefix = "delete:"
    if not job.idempotency_key.startswith(prefix):
        raise InvalidValue(f"delete_document job {job.id} has an unrecognizable idempotency key")
    document_id = job.idempotency_key[len(prefix) :]
    if not document_id:
        raise InvalidValue(f"delete_document job {job.id} has an idempotency key without a document id")
    return document_id


def _record_failure(
    jobs: JobService,
    claimed: Job,
    error: Exception,
    correlation_id: str | None,
    *,
    queue: str,
) -> None:
    """Record the failed attempt and schedule policy's retry, if any.

    The tombstone's `failed` state was already written by the service (the sweep's own failure
    path), so this only owns the job row and the redelivery.
    """
    try:
        try:
            failed = jobs.fail(job_id=claimed.id, error=f"{type(error).__name__}: {error}", request_id=correlation_id)
        except InvalidJobState:
            logger.info(
                "job left running before its failure was recorded; delivery is a no-op",
                extra={"job_id": claimed.id, "task": TASK_NAME},
            )
            return
        if not is_retry_eligible(failed):
            logger.info(
                "deletion job attempt failed with no retry available; job rests in %s",
                failed.status.value,
                extra={"job_id": claimed.id, "task": TASK_NAME, "error": str(error)},
            )
            return
        countdown = backoff_seconds(failed.attempts)
        jobs.retry(job_id=claimed.id, request_id=correlation_id)  # failed -> queued before the message exists
        schedule_retry(failed, correlation_id=correlation_id, countdown=countdown, queue=queue)
        logger.info(
            "deletion job attempt failed; retry scheduled",
            extra={"job_id": claimed.id, "task": TASK_NAME, "attempt": failed.attempts, "countdown_seconds": countdown},
        )
    except Exception:  # pragma: no cover - the failure path must never mask the original error
        logger.exception("failed to record the deletion failure", extra={"job_id": claimed.id, "task": TASK_NAME})


def _failure_description(job_id: str, error: Exception) -> str:
    return f"deletion for job {job_id} failed: {type(error).__name__}: {error}"


def _correlation_id_of(request: Any) -> str | None:
    """Extract the correlation id the publisher put in the delivery headers, or None."""
    headers = getattr(request, "headers", None) or {}
    value = headers.get("correlation_id")
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _headers(job_id: str, correlation_id: str | None) -> dict[str, str]:
    """Headers for a self-scheduled redelivery, mirroring the enqueue publisher's convention."""
    headers = {"job_id": job_id, "job_type": "delete_document"}
    if correlation_id:
        headers["correlation_id"] = correlation_id
    return headers
