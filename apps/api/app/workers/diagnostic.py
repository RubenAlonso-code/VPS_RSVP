"""The diagnostic task: the first real job type, and the reference implementation of the lifecycle.

What the task does is deliberately trivial — hash a marker string, no external I/O — so that the
package's real subject, the lifecycle, can be exercised end to end without depending on anything that
can fail. Everything a later task type needs is here: claim from the queue, run through the service,
succeed, or fail and let the service's policy decide between a scheduled retry and `dead`.

The delivery contract (package F1-04): the broker message is a pointer — the job's opaque id and its
correlation id in the headers — never a payload. Authoritative state lives in PostgreSQL (package scope
decision 1), so the task's first act is to claim the job through the `JobService`, whose transition
guards refuse a second claim of the same row. Duplicate deliveries, stragglers, and replays therefore
become logged no-ops, not duplicated work.

Retry policy (package scope decision 4) is owned by the service, not by Celery: `task_acks_late` aside,
no Celery retry is configured. On failure the task records the attempt through `fail` — which counts it
and dead-letters at the ceiling — and, only while attempts remain, requeues through `retry` and
schedules its own redelivery with a jittered exponential backoff. The row is moved to `queued` before
the retry message exists, so the row-before-publish ordering holds for retries exactly as for enqueues.

At worker start a self check proves the job store answers before the worker accepts traffic; a
configured store that does not respond is a boot failure, because a worker that cannot read
authoritative state must not pretend to run.
"""

from __future__ import annotations

import hashlib
import logging
import random
from typing import Any

from celery import Task
from celery.signals import worker_init
from sqlalchemy import create_engine, text

from app.adapters.runtime import build_job_service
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
    "diagnostic_digest",
    "job_service",
    "process",
    "schedule_retry",
    "use_job_service",
]

logger = logging.getLogger(__name__)

# The registered task name and its queue follow the conventions the enqueue publisher routes by
# (package scope decision 5): one queue per job type, so a slow or poisoned type cannot starve others.
TASK_NAME = "app.workers.diagnostic.process"
TASK_QUEUE = "jobs.diagnostic"

# Retry backoff: exponential with jitter, owned here because the service owns the policy decision and
# this module owns only the delay. Base doubles per recorded attempt, capped so a poisoned type cannot
# schedule deliveries arbitrarily far into the future; jitter decorrelates concurrent failures.
BACKOFF_BASE_SECONDS = 2.0
BACKOFF_JITTER_FRACTION = 0.25
BACKOFF_MAX_SECONDS = 600.0

# The work itself: a deterministic marker hash. Nothing else — this task exists to prove the lifecycle.
MARKER_PREFIX = "rsvp:diagnostic:"

# A documented failure probe: a delivery whose correlation id is exactly this value fails on purpose
# after a successful claim. It exists so the real fail -> retry -> dead path can be verified through a
# live broker (make test-jobs); production code never sends it.
POISON_CORRELATION_ID = "poison"

# The process-wide service, composed once on first use from the settings. Tests (and any alternative
# composition) install their own through `use_job_service`.
_job_service: JobService | None = None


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


def diagnostic_digest(job_id: str) -> str:
    """The diagnostic work itself: hash a marker string. Deterministic, no external I/O."""
    return hashlib.sha256(f"{MARKER_PREFIX}{job_id}".encode()).hexdigest()


def backoff_seconds(attempt: int) -> float:
    """Return the jittered exponential delay before the redelivery following attempt N.

    Grows with the recorded attempt count and is capped at `BACKOFF_MAX_SECONDS` plus jitter, so the
    worst-case delay stays bounded however many attempts a ceiling allows.
    """
    base = min(BACKOFF_BASE_SECONDS * (2 ** max(0, attempt - 1)), BACKOFF_MAX_SECONDS)
    return base + random.uniform(0, base * BACKOFF_JITTER_FRACTION)


def schedule_retry(job: Job, *, correlation_id: str | None, countdown: float, queue: str) -> None:
    """Re-deliver this task for a job the service has already requeued.

    Called only after `retry` moved the row to `queued`, so the row-before-publish ordering holds: a
    retry message that never reaches the broker strands a visible queued job that the idempotency-key
    heal (or an operator) can redeliver — the same recovery path an enqueue publish failure has. The
    redelivery returns to the queue the failed delivery was consumed from, so retries stay inside the
    queue family their worker serves instead of leaking to another deployment's queue.
    """
    celery_app.send_task(
        TASK_NAME,
        args=[job.id],
        queue=queue,
        countdown=countdown,
        headers=_headers(job.id, correlation_id),
    )


def assert_job_store_reachable(database_url: str) -> None:
    """Prove the job store accepts connections, or refuse to let the worker run.

    A configured store that does not answer raises: the worker's every decision would otherwise be
    made against a store it cannot read. No configured URL is the in-memory development posture —
    logged loudly, but not fatal, because nothing durable is being promised.
    """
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
    """One delivery of a diagnostic job: claim, hash the marker, succeed — or fail with policy.

    Returns the marker digest on success, the job id when the delivery was refused as a no-op by the
    guards, and a description of the retry decision when the attempt failed. The return value is a log
    convenience only: no application decision ever reads Celery's result backend (package scope
    decision 1).
    """
    service = job_service()
    correlation_id = _correlation_id_of(self.request)
    # Retries must return to the queue this delivery was consumed from (the routing key of a direct
    # exchange is the queue name), never to a statically assumed one.
    delivery_queue = str((getattr(self.request, "delivery_info", None) or {}).get("routing_key") or TASK_QUEUE)
    extras = {"job_id": job_id, "correlation_id": correlation_id, "task": TASK_NAME, "queue": delivery_queue}
    try:
        claimed = service.claim(job_id=job_id, request_id=correlation_id)
    except InvalidJobState:
        # A non-queued job: a duplicate delivery, a straggler after a retry, or a job cancelled while
        # queued. The guards refused the second claim, so the delivery is a logged no-op — never
        # duplicated work, and never an error the broker would punish.
        logger.info("diagnostic job not claimable; delivery is a no-op", extra=extras)
        return job_id
    except InvalidValue:
        # A pointer to a row that does not exist is an invariant violation, not a delivery accident.
        # Failing loudly here is the point: silence would hide a publishing or retention bug.
        logger.error("diagnostic delivery for an unknown job id", extra=extras)
        raise
    try:
        # The poison probe reads the correlation id from the authoritative row (the claimed job), not
        # from transport headers: the row is what every participant agrees on.
        if claimed.correlation_id == POISON_CORRELATION_ID:
            raise RuntimeError("canned diagnostic failure probe")
        digest = diagnostic_digest(job_id)
    except Exception as error:
        return _record_failure(service, job_id, error, correlation_id, queue=delivery_queue)
    service.succeed(job_id=job_id, request_id=correlation_id)
    logger.info("diagnostic job succeeded", extra={**extras, "digest": digest})
    return digest


def _record_failure(
    service: JobService, job_id: str, error: Exception, correlation_id: str | None, *, queue: str
) -> str:
    """Record the failed attempt and schedule the retry the policy allows, if any.

    The service decides: `fail` counts the attempt and dead-letters at the ceiling, and `retry` re-arms
    a failed job only while attempts remain. This module decides only the delay. Celery's own retry
    machinery is deliberately unused — the row, not the broker, is the authority.
    """
    extras = {"job_id": job_id, "correlation_id": correlation_id, "task": TASK_NAME}
    try:
        failed = service.fail(job_id=job_id, error=f"{type(error).__name__}: {error}", request_id=correlation_id)
    except InvalidJobState:
        # The job left `running` under us — a cancel won the race. The guards refuse the failure
        # record; the delivery ends as a logged no-op, same as a refused claim.
        logger.info("job left running before its failure was recorded; delivery is a no-op", extra=extras)
        return job_id
    if not is_retry_eligible(failed):
        logger.info(
            "diagnostic job attempt failed with no retry available; job rests in %s",
            failed.status.value,
            extra={**extras, "error": str(error)},
        )
        return f"attempt failed; job rests in {failed.status.value}"
    countdown = backoff_seconds(failed.attempts)
    service.retry(job_id=job_id, request_id=correlation_id)  # failed -> queued before the message exists
    schedule_retry(failed, correlation_id=correlation_id, countdown=countdown, queue=queue)
    logger.info(
        "diagnostic job attempt failed; retry scheduled",
        extra={**extras, "attempt": failed.attempts, "countdown_seconds": countdown},
    )
    return f"attempt {failed.attempts} failed; retry scheduled in {countdown:.1f}s"


def _correlation_id_of(request: Any) -> str | None:
    """Extract the correlation id the publisher put in the delivery headers, or None."""
    headers = getattr(request, "headers", None) or {}
    value = headers.get("correlation_id")
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _headers(job_id: str, correlation_id: str | None) -> dict[str, str]:
    """Headers for a self-scheduled redelivery, mirroring the enqueue publisher's convention."""
    headers = {"job_id": job_id, "job_type": "diagnostic"}
    if correlation_id:
        headers["correlation_id"] = correlation_id
    return headers
