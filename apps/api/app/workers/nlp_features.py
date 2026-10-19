"""The NLP feature-extraction task: claim, load the canonical text, extract, persist (F7-02).

The lifecycle reference implementation lives in `app.workers.ingest`; this task follows it
unchanged: the delivery is a pointer (the job's opaque id), the first act is a claim through the
`JobService` whose guards refuse duplicate work, and the row — not the broker — is the authority.
What is new is the artifact contract (ADR 0039 D4/D5): the task computes the deterministic
features of one document version with the pinned model and persists one artifact keyed by
(document, content_version, model_version, schema_version). Extraction is additive by design —
this module imports no document-state service and never touches a document's processing state,
so a feature-job failure can never alter what a reader may open (S6).

No Celery retry is configured; on failure the task records the attempt through `fail`, and the
service's explicit `retry` operation re-arms it while attempts remain, as everywhere else.
"""

from __future__ import annotations

import logging
from typing import Any

from celery import Task
from sqlalchemy import create_engine

from app.adapters.canonical_repos import SqlAlchemyCanonicalRepository
from app.adapters.memory.nlp import InMemoryNlpArtifactRepository
from app.application.jobs import JobService
from app.domain.canonical import CanonicalVersionRecord, iter_nodes
from app.domain.errors import InvalidJobState, InvalidValue
from app.domain.jobs import Job, JobType
from app.domain.nlp import (
    NLP_MODEL_VERSION,
    features_to_json,
    model_for_version,
)
from app.settings.config import get_settings
from app.worker import celery_app

__all__ = [
    "TASK_NAME",
    "TASK_QUEUE",
    "artifact_repository",
    "document_text_of",
    "feature_target_of",
    "job_service",
    "process",
    "run",
    "use_artifact_repository",
    "use_job_service",
]

logger = logging.getLogger(__name__)

# One queue per job type (ADR 0013): feature extraction cannot starve ingestion or vice versa.
TASK_NAME = "app.workers.nlp_features.process"
TASK_QUEUE = "jobs.nlp"

_job_service: JobService | None = None
_artifact_repository: InMemoryNlpArtifactRepository | None = None
_canonical_repository: SqlAlchemyCanonicalRepository | None = None


def job_service() -> JobService:
    """Return the worker's job service, composing it from the settings on first use."""
    global _job_service
    if _job_service is None:
        from app.adapters.runtime import build_job_service

        settings = get_settings()
        _job_service = build_job_service(database_url=settings.database_url, redis_url=settings.redis_url)
    return _job_service


def use_job_service(service: JobService | None) -> None:
    """Install (or clear, passing None) the process-wide job service: a composition seam for tests."""
    global _job_service
    _job_service = service


def artifact_repository() -> InMemoryNlpArtifactRepository:
    """Return the worker's feature-artifact store, composing it on first use (ADR 0039 D4)."""
    global _artifact_repository
    if _artifact_repository is None:
        _artifact_repository = InMemoryNlpArtifactRepository()
    return _artifact_repository


def use_artifact_repository(repository: InMemoryNlpArtifactRepository | None) -> None:
    """Install (or clear, passing None) the process-wide artifact store: a composition seam for tests."""
    global _artifact_repository
    _artifact_repository = repository


def _canonical() -> SqlAlchemyCanonicalRepository:
    """Return the canonical-text source, composing it from the settings on first use."""
    global _canonical_repository
    if _canonical_repository is None:
        engine = create_engine(get_settings().database_url)
        _canonical_repository = SqlAlchemyCanonicalRepository(engine)
    return _canonical_repository


def document_text_of(record: CanonicalVersionRecord) -> tuple[str, str | None]:
    """Return a canonical version's plain text (leaf blocks, in order) and its language."""
    leaves = [node.normalized_text for node in iter_nodes(record.document.nodes) if not getattr(node, "children", ())]
    return "\n\n".join(part for part in leaves if part), record.document.language


def feature_target_of(job: Job) -> tuple[str, int]:
    """Resolve the (document, content version) a feature job points at (ADR 0039 D5).

    The idempotency key (`nlp_features:{document_id}:{content_version}`) is the only place the
    linkage exists; parsing it is deliberate and bounded. BCP-47 tags never contain a colon, so
    the split is unambiguous — an unparseable key is an invariant violation, refused loudly.
    """
    prefix = f"{JobType.NLP_FEATURES.value}:"
    remainder = job.idempotency_key.removeprefix(prefix)
    if remainder == job.idempotency_key:
        raise InvalidValue("an NLP features job's idempotency key must name its document")
    document_id, separator, version = remainder.rpartition(":")
    if not document_id or not separator or not version.isdigit():
        raise InvalidValue("an NLP features job's idempotency key is malformed")
    return document_id, int(version)


def run(
    *,
    document_id: str,
    content_version: int,
    text: str,
    language: str | None,
    repository: InMemoryNlpArtifactRepository,
    model_version: str = NLP_MODEL_VERSION,
) -> str:
    """Extract and persist one artifact for one document version with the pinned model (D2/D4).

    Returns `"saved"`, or `"refused"` when the model version is unknown — the registry never
    guesses, and an unknown version persists nothing.
    """
    extractor = model_for_version(model_version)
    if extractor is None:
        return "refused"
    features = extractor(text, language)
    repository.save(
        document_id=document_id,
        content_version=content_version,
        artifact=features_to_json(features),
    )
    return "saved"


def _correlation_id_of(request: Any) -> str | None:
    headers = getattr(request, "headers", None) or {}
    value = headers.get("correlation_id") or headers.get("correlation-id")
    return value if isinstance(value, str) and value.strip() else None


@celery_app.task(name=TASK_NAME, bind=True)
def process(self: Task, job_id: str) -> str:
    """One delivery of a feature job: claim, load the canonical text, extract, persist.

    Returns a description of the outcome as a log convenience only: no application decision ever
    reads Celery's result backend (package scope decision 1).
    """
    jobs = job_service()
    correlation_id = _correlation_id_of(self.request)
    extras = {"job_id": job_id, "correlation_id": correlation_id, "task": TASK_NAME, "queue": TASK_QUEUE}
    try:
        claimed = jobs.claim(job_id=job_id, request_id=correlation_id)
    except InvalidJobState:
        logger.info("feature job not claimable; delivery is a no-op", extra=extras)
        return job_id
    except InvalidValue:
        logger.error("feature delivery for an unknown job id", extra=extras)
        raise
    try:
        if claimed.tenant_id is None:
            raise InvalidValue("worker jobs are tenant-owned; a tenantless row is an invariant violation")
        if claimed.job_type is not JobType.NLP_FEATURES:
            raise InvalidValue(f"a {claimed.job_type.value} job cannot be processed here")
        document_id, content_version = feature_target_of(claimed)
        record = _canonical().get_version(document_id, content_version)
        if record is None:
            raise InvalidValue(f"document {document_id} has no canonical version {content_version} to extract from")
        text, language = document_text_of(record)
        outcome = run(
            document_id=document_id,
            content_version=content_version,
            text=text,
            language=language,
            repository=artifact_repository(),
        )
        if outcome == "refused":
            raise InvalidValue(f"the pinned model version {NLP_MODEL_VERSION!r} has no extractor")
    except Exception as error:
        jobs.fail(job_id=job_id, error=str(error), request_id=correlation_id)
        logger.warning("feature job failed", extra={**extras, "error": str(error)})
        return f"feature job {claimed.id} failed: {error}"
    jobs.succeed(job_id=job_id, request_id=correlation_id)
    logger.info(
        "feature job succeeded",
        extra={**extras, "document_id": document_id, "version": content_version},
    )
    return f"features for document {document_id} at version {content_version} persisted"
