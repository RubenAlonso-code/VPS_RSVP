"""The TXT ingestion task: claim, verify, decode, extract, persist, mark ready (F2-03).

The lifecycle reference implementation lives in `app.workers.diagnostic`; this task is the first one
with real side effects, so everything the diagnostic proved applies here unchanged: the delivery is
a pointer (the job's opaque id), the first act is a claim through the `JobService` whose guards
refuse duplicate work, and the row — not the broker — is the authority. No Celery retry is
configured; on failure the task records the attempt through `fail`, and only while attempts remain
requeues through `retry` and schedules its own redelivery with jittered backoff, back to the queue
the delivery was consumed from.

What is new here is the *document state machine* (package F2-03): the task moves the document's
processing row through `processing -> ready | failed` via the `IngestionService`, so a crash leaves
an honest, resumable row rather than a document that pretends to be processed. The service owns the
idempotency/dedup contract: a re-run whose bytes were already persisted confirms and marks ready —
it never duplicates canonical rows.

At worker start the same self check proves the job store answers; a store that cannot answer must
not preside over persistent document state.
"""

from __future__ import annotations

import logging
import random
from typing import Any

from celery import Task
from celery.signals import worker_init
from sqlalchemy import create_engine, text

from app.adapters.runtime import build_export_service, build_ingestion_service, build_job_service
from app.application.exports import ExportService
from app.application.ingestion import IngestionService
from app.application.jobs import JobService
from app.domain.errors import InvalidJobState, InvalidValue
from app.domain.jobs import Job, JobType, is_retry_eligible
from app.settings.config import get_settings
from app.worker import celery_app

__all__ = [
    "TASK_NAME",
    "TASK_QUEUE",
    "assert_job_store_reachable",
    "backoff_seconds",
    "ingestion_service",
    "job_service",
    "process",
    "schedule_retry",
    "use_ingestion_service",
    "use_job_service",
]

logger = logging.getLogger(__name__)

# One queue per job type (ADR 0013): a poisoned ingestion cannot starve diagnostics or vice versa.
TASK_NAME = "app.workers.ingest.process"
TASK_QUEUE = "jobs.ingest"

# Retry backoff: exponential with jitter, owned here because the service owns the policy decision and
# this module owns only the delay. Ingestion failures are usually deterministic (bad input), so the
# ceiling — not optimism about the next attempt — is what stops them; the backoff just decorrelates.
BACKOFF_BASE_SECONDS = 2.0
BACKOFF_JITTER_FRACTION = 0.25
BACKOFF_MAX_SECONDS = 600.0

_job_service: JobService | None = None
_ingestion_service: IngestionService | None = None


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


def ingestion_service() -> IngestionService:
    """Return the worker's ingestion service, composing it from the settings on first use.

    The job service instance is shared with the job lifecycle: one authority per process for job
    state, exactly as the composition docstrings promise.
    """
    global _ingestion_service
    if _ingestion_service is None:
        settings = get_settings()
        _ingestion_service = build_ingestion_service(
            database_url=settings.database_url,
            storage_endpoint=settings.object_storage_endpoint,
            storage_region=settings.object_storage_region,
            storage_bucket=settings.object_storage_bucket,
            storage_access_key=settings.object_storage_access_key,
            storage_secret_key=settings.object_storage_secret_key,
            storage_force_path_style=settings.object_storage_force_path_style,
            max_ingest_bytes=settings.upload_max_bytes,
            jobs=job_service(),
        )
    return _ingestion_service


def use_ingestion_service(service: IngestionService | None) -> None:
    """Install (or clear, passing None) the process-wide ingestion service: a composition seam for tests."""
    global _ingestion_service
    _ingestion_service = service


_exports_service: ExportService | None = None


def exports_service() -> ExportService:
    """Return the worker's export service, composing it from the settings on first use.

    The job service instance is shared with the job lifecycle: one authority per process for job
    state, exactly as the composition docstrings promise.
    """
    global _exports_service
    if _exports_service is None:
        settings = get_settings()
        _exports_service = build_export_service(
            database_url=settings.database_url,
            storage_endpoint=settings.object_storage_endpoint,
            storage_region=settings.object_storage_region,
            storage_bucket=settings.object_storage_bucket,
            storage_access_key=settings.object_storage_access_key,
            storage_secret_key=settings.object_storage_secret_key,
            storage_force_path_style=settings.object_storage_force_path_style,
            jobs=job_service(),
        )
    return _exports_service


def use_exports_service(service: ExportService | None) -> None:
    """Install (or clear, passing None) the process-wide export service: a composition seam for tests."""
    global _exports_service
    _exports_service = service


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
    """One delivery of an ingestion job: claim, ingest, succeed — or fail with policy.

    Returns a description of the outcome as a log convenience only: no application decision ever
    reads Celery's result backend (package scope decision 1).
    """
    jobs = job_service()
    ingestion = ingestion_service()
    correlation_id = _correlation_id_of(self.request)
    # Retries must return to the queue this delivery was consumed from (the routing key of a direct
    # exchange is the queue name), never to a statically assumed one.
    delivery_queue = str((getattr(self.request, "delivery_info", None) or {}).get("routing_key") or TASK_QUEUE)
    extras = {"job_id": job_id, "correlation_id": correlation_id, "task": TASK_NAME, "queue": delivery_queue}
    try:
        claimed = jobs.claim(job_id=job_id, request_id=correlation_id)
    except InvalidJobState:
        logger.info("ingestion job not claimable; delivery is a no-op", extra=extras)
        return job_id
    except InvalidValue:
        logger.error("ingestion delivery for an unknown job id", extra=extras)
        raise
    try:
        if claimed.tenant_id is None:
            raise InvalidValue("worker jobs are tenant-owned; a tenantless row is an invariant violation")
        if claimed.job_type is JobType.EXPORT_ACTIVITY:
            # An export failure must not touch a document's processing state (there is none); the
            # job lifecycle records the attempt and the retry policy applies unchanged.
            try:
                export = exports_service().run_export(export_id=_export_id_of(claimed), request_id=correlation_id)
            except Exception as error:
                _record_export_failure(jobs, claimed, error, correlation_id, queue=delivery_queue)
                return _failure_description(claimed.id, error)
            jobs.succeed(job_id=job_id, request_id=correlation_id)
            logger.info("export job succeeded", extra={**extras, "export_id": export.export_id})
            return f"export {export.export_id} ready"
        if claimed.job_type is JobType.CORRECT_DOCUMENT:
            # A correction re-runs the extraction with a language override and appends the next
            # version (ADR 0026 D4); the failure policy is the same as ingestion's.
            document_id, language = _correction_target_of(claimed)
            outcome = ingestion.run_language_correction(
                document_id=document_id,
                tenant_id=claimed.tenant_id,
                language=language,
                request_id=correlation_id,
            )
        else:
            outcome = ingestion.run_ingestion(
                document_id=_document_id_of(claimed),
                tenant_id=claimed.tenant_id,
                job_id=claimed.id,
                request_id=correlation_id,
            )
    except Exception as error:
        _record_failure(ingestion, jobs, claimed, error, correlation_id, queue=delivery_queue)
        return _failure_description(claimed.id, error)
    jobs.succeed(job_id=job_id, request_id=correlation_id)
    logger.info(
        "ingestion job succeeded",
        extra={
            **extras,
            "document_id": outcome.document_id,
            "version": outcome.version,
            "skipped_persisting": outcome.skipped_persisting,
            "tokens": outcome.token_count,
        },
    )
    return f"document {outcome.document_id} ready at version {outcome.version}"


def _correction_target_of(job: Job) -> tuple[str, str]:
    """Resolve the (document, language) a correction job points at (ADR 0026 D4).

    The idempotency key (`correct_document:{document_id}:{language}`) is the only place the
    linkage exists; parsing it is deliberate and bounded. BCP-47 tags never contain a colon, so
    the split is unambiguous — an unparseable key is an invariant violation, refused loudly.
    """
    prefix = "correct_document:"
    if not job.idempotency_key.startswith(prefix):
        raise InvalidValue(f"correct_document job {job.id} has an unrecognizable idempotency key")
    document_id, separator, language = job.idempotency_key[len(prefix) :].partition(":")
    if not document_id or not separator or not language:
        raise InvalidValue(f"correct_document job {job.id} has an unrecognizable idempotency key")
    return document_id, language


def _document_id_of(job: Job) -> str:
    """Resolve the document the job points at.

    The broker message carries only the job id, so the document lives in the authoritative row. The
    idempotency key (`ingest:{document_id}:{sha256}`) is the only place the linkage exists today;
    parsing it is deliberate and bounded — an unparseable key is an invariant violation, refused
    loudly rather than guessed.
    """
    prefix = "ingest:"
    if not job.idempotency_key.startswith(prefix):
        raise InvalidValue(f"ingest_document job {job.id} has an unrecognizable idempotency key")
    remainder = job.idempotency_key[len(prefix) :]
    document_id = remainder.split(":", 1)[0]
    if not document_id:
        raise InvalidValue(f"ingest_document job {job.id} has an idempotency key without a document id")
    return document_id


def _export_id_of(job: Job) -> str:
    """Resolve the export a job points at (ADR 0033 D2).

    The idempotency key (`export_activity:{export_id}`) is the only place the linkage exists;
    parsing it is deliberate and bounded, exactly like `_correction_target_of`. An unparseable key
    is an invariant violation, refused loudly.
    """
    prefix = "export_activity:"
    if not job.idempotency_key.startswith(prefix):
        raise InvalidValue(f"export job with unexpected idempotency key: {job.idempotency_key}")
    return job.idempotency_key[len(prefix) :]


def _record_export_failure(
    jobs: JobService,
    claimed: Job,
    error: Exception,
    correlation_id: str | None,
    *,
    queue: str,
) -> None:
    """Record the export attempt and schedule policy's retry, if any.

    Exports have no document processing state to mark failed — unlike ingestion's path, this only
    moves the job lifecycle and schedules the retry.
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
                "export job attempt failed with no retry available; job rests in %s",
                failed.status.value,
                extra={"job_id": claimed.id, "task": TASK_NAME, "error": str(error)},
            )
            return
        countdown = backoff_seconds(failed.attempts)
        jobs.retry(job_id=claimed.id, request_id=correlation_id)  # failed -> queued before the message exists
        schedule_retry(failed, correlation_id=correlation_id, countdown=countdown, queue=queue)
        logger.info(
            "export job attempt failed; retry scheduled",
            extra={"job_id": claimed.id, "task": TASK_NAME, "attempt": failed.attempts, "countdown_seconds": countdown},
        )
    except Exception:  # pragma: no cover - the failure path must never mask the original error
        logger.exception("failed to record the export failure", extra={"job_id": claimed.id, "task": TASK_NAME})


def _record_failure(
    ingestion: IngestionService,
    jobs: JobService,
    claimed: Job,
    error: Exception,
    correlation_id: str | None,
    *,
    queue: str,
) -> None:
    """Move the document state to `failed`, record the attempt, and schedule policy's retry, if any."""
    try:
        if claimed.tenant_id is not None:
            try:
                ingestion.mark_failed(
                    document_id=_document_id_of(claimed),
                    tenant_id=claimed.tenant_id,
                    error=f"{type(error).__name__}: {error}",
                    job_id=claimed.id,
                    request_id=correlation_id,
                )
            except InvalidValue as state_error:
                # The state row may legitimately be absent (e.g. the failure preceded its creation);
                # the job lifecycle still records the attempt below.
                logger.info("processing state not marked failed: %s", state_error)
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
                "ingestion job attempt failed with no retry available; job rests in %s",
                failed.status.value,
                extra={"job_id": claimed.id, "task": TASK_NAME, "error": str(error)},
            )
            return
        countdown = backoff_seconds(failed.attempts)
        jobs.retry(job_id=claimed.id, request_id=correlation_id)  # failed -> queued before the message exists
        schedule_retry(failed, correlation_id=correlation_id, countdown=countdown, queue=queue)
        logger.info(
            "ingestion job attempt failed; retry scheduled",
            extra={"job_id": claimed.id, "task": TASK_NAME, "attempt": failed.attempts, "countdown_seconds": countdown},
        )
    except Exception:  # pragma: no cover - the failure path must never mask the original error
        logger.exception("failed to record the ingestion failure", extra={"job_id": claimed.id, "task": TASK_NAME})


def _failure_description(job_id: str, error: Exception) -> str:
    return f"ingestion for job {job_id} failed: {type(error).__name__}: {error}"


def _correlation_id_of(request: Any) -> str | None:
    """Extract the correlation id the publisher put in the delivery headers, or None."""
    headers = getattr(request, "headers", None) or {}
    value = headers.get("correlation_id")
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _headers(job_id: str, correlation_id: str | None) -> dict[str, str]:
    """Headers for a self-scheduled redelivery, mirroring the enqueue publisher's convention."""
    headers = {"job_id": job_id, "job_type": "ingest_document"}
    if correlation_id:
        headers["correlation_id"] = correlation_id
    return headers
