"""The grounded-enrichment task: claim, resolve the canonical text, run, persist (F7-03).

The lifecycle reference implementation lives in `app.workers.nlp_features`; this task follows it
unchanged: the delivery is a pointer (the job's opaque id), the first act is a claim through the
`JobService` whose guards refuse duplicate work, and the row — not the broker — is the authority.
What is new is the grounding contract (ADR 0040): the task resolves the document version's nodes
and text, builds the run through `EnrichmentService` — whose gateway policy short-circuit decides
before any generation — and persists the artifact or records the typed refusal. Enrichment is
additive by design: this module imports no document-state service and never touches a document's
processing state, so a failed run can never alter what a reader may open (S7).

The per-user consent flag is a product surface that arrives with the HTTP/UI scope; the worker
runs with consent granted and the configured mode's policy decides (the product default is
`disabled`, so the honest refusal is the normal outcome until an operator enables a mode).

No Celery retry is configured; on failure the task records the attempt through `fail`, and the
service's explicit `retry` operation re-arms it while attempts remain, as everywhere else.
"""

from __future__ import annotations

import logging
from typing import Any

from celery import Task

from app.adapters.canonical_repos import SqlAlchemyCanonicalRepository
from app.adapters.memory.enrichment import InMemoryEnrichmentArtifactRepository
from app.adapters.model_gateway import ModelGatewayService
from app.adapters.runtime import build_model_gateway
from app.application.enrichment import EnrichmentService
from app.application.jobs import JobService
from app.domain.ai import DocumentAiPolicy
from app.domain.canonical import CanonicalVersionRecord, iter_nodes
from app.domain.errors import InvalidJobState, InvalidValue
from app.domain.jobs import Job, JobType
from app.settings.config import get_settings
from app.worker import celery_app

__all__ = [
    "TASK_NAME",
    "TASK_QUEUE",
    "artifact_repository",
    "document_nodes_and_chunks",
    "enrich_target_of",
    "enrichment_service",
    "job_service",
    "process",
    "run",
    "use_artifact_repository",
    "use_job_service",
]

logger = logging.getLogger(__name__)

# One queue per job type (ADR 0013): enrichment cannot starve ingestion or vice versa.
TASK_NAME = "app.workers.enrich.process"
TASK_QUEUE = "jobs.enrich"

_job_service: JobService | None = None
_artifact_repository: InMemoryEnrichmentArtifactRepository | None = None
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


def artifact_repository() -> InMemoryEnrichmentArtifactRepository:
    """Return the worker's enrichment-artifact store, composing it on first use (D4)."""
    global _artifact_repository
    if _artifact_repository is None:
        _artifact_repository = InMemoryEnrichmentArtifactRepository()
    return _artifact_repository


def use_artifact_repository(repository: InMemoryEnrichmentArtifactRepository | None) -> None:
    """Install (or clear, passing None) the process-wide artifact store: a composition seam for tests."""
    global _artifact_repository
    _artifact_repository = repository


def enrichment_service() -> EnrichmentService:
    """Return the worker's enrichment service over the configured gateway posture (D6)."""
    settings = get_settings()
    return EnrichmentService(
        gateway=build_model_gateway(model_mode=settings.model_mode, daily_budget_usd=settings.model_daily_budget_usd),
        artifacts=artifact_repository(),
    )


def configured_gateway() -> ModelGatewayService:
    """Return the gateway the settings configure — the posture decides, the worker never guesses."""
    settings = get_settings()
    return build_model_gateway(model_mode=settings.model_mode, daily_budget_usd=settings.model_daily_budget_usd)


def _canonical() -> SqlAlchemyCanonicalRepository:
    """Return the canonical-text source, composing it from the settings on first use."""
    global _canonical_repository
    if _canonical_repository is None:
        from sqlalchemy import create_engine

        engine = create_engine(get_settings().database_url)
        _canonical_repository = SqlAlchemyCanonicalRepository(engine)
    return _canonical_repository


def document_nodes_and_chunks(record: CanonicalVersionRecord) -> tuple[dict[str, str], list[str]]:
    """Resolve one canonical version into grounding nodes and prompt chunks (D1/D5).

    `nodes` maps every node's stable id to its normalized text (the citation-verification
    universe); `chunks` is the leaf text in order — the prompt's data block.
    """
    nodes: dict[str, str] = {}
    chunks: list[str] = []
    for node in iter_nodes(record.document.nodes):
        nodes[node.stable_id] = node.normalized_text
        if not getattr(node, "children", ()):
            chunks.append(node.normalized_text)
    return nodes, chunks


def enrich_target_of(job: Job) -> tuple[str, int]:
    """Resolve the (document, content version) an enrichment job points at (D4).

    The idempotency key (`enrich_document:{document_id}:{content_version}`) is the only place the
    linkage exists; parsing it is deliberate and bounded. BCP-47 tags never contain a colon, so
    the split is unambiguous — an unparseable key is an invariant violation, refused loudly.
    """
    prefix = f"{JobType.ENRICH_DOCUMENT.value}:"
    remainder = job.idempotency_key.removeprefix(prefix)
    if remainder == job.idempotency_key:
        raise InvalidValue("an enrichment job's idempotency key must name its document")
    document_id, separator, version = remainder.rpartition(":")
    if not document_id or not separator or not version.isdigit():
        raise InvalidValue("an enrichment job's idempotency key is malformed")
    return document_id, int(version)


def run(
    *,
    document_id: str,
    content_version: int,
    nodes: dict[str, str],
    chunks: list[str],
    language: str | None,
    consent: bool,
    repository: InMemoryEnrichmentArtifactRepository,
    gateway: ModelGatewayService,
) -> str:
    """Run one grounded enrichment; returns `"saved"` or `"refused"` — never silently empty (D6)."""
    service = EnrichmentService(gateway=gateway, artifacts=repository)
    result = service.run_enrichment(
        document_id=document_id,
        content_version=content_version,
        nodes=nodes,
        chunks=chunks,
        language=language,
        consent=consent,
        document_policy=DocumentAiPolicy.ALLOWED,
    )
    return "saved" if result.status == "completed" else "refused"


def _correlation_id_of(request: Any) -> str | None:
    headers = getattr(request, "headers", None) or {}
    value = headers.get("correlation_id") or headers.get("correlation-id")
    return value if isinstance(value, str) and value.strip() else None


@celery_app.task(name=TASK_NAME, bind=True)
def process(self: Task, job_id: str) -> str:
    """One delivery of an enrichment job: claim, resolve, run, persist or refuse.

    Returns a description of the outcome as a log convenience only: no application decision ever
    reads Celery's result backend (package scope decision 1).
    """
    jobs = job_service()
    correlation_id = _correlation_id_of(self.request)
    extras = {"job_id": job_id, "correlation_id": correlation_id, "task": TASK_NAME, "queue": TASK_QUEUE}
    try:
        claimed = jobs.claim(job_id=job_id, request_id=correlation_id)
    except InvalidJobState:
        logger.info("enrichment job not claimable; delivery is a no-op", extra=extras)
        return job_id
    except InvalidValue:
        logger.error("enrichment delivery for an unknown job id", extra=extras)
        raise
    try:
        if claimed.tenant_id is None:
            raise InvalidValue("worker jobs are tenant-owned; a tenantless row is an invariant violation")
        if claimed.job_type is not JobType.ENRICH_DOCUMENT:
            raise InvalidValue(f"a {claimed.job_type.value} job cannot be processed here")
        document_id, content_version = enrich_target_of(claimed)
        record = _canonical().get_version(document_id, content_version)
        if record is None:
            raise InvalidValue(f"document {document_id} has no canonical version {content_version} to enrich")
        nodes, chunks = document_nodes_and_chunks(record)
        outcome = run(
            document_id=document_id,
            content_version=content_version,
            nodes=nodes,
            chunks=chunks,
            language=record.document.language,
            consent=True,
            repository=artifact_repository(),
            gateway=configured_gateway(),
        )
    except Exception as error:
        jobs.fail(job_id=job_id, error=str(error), request_id=correlation_id)
        logger.warning("enrichment job failed", extra={**extras, "error": str(error)})
        return f"enrichment job {claimed.id} failed: {error}"
    jobs.succeed(job_id=job_id, request_id=correlation_id)
    logger.info(
        "enrichment job succeeded",
        extra={**extras, "document_id": document_id, "version": content_version, "outcome": outcome},
    )
    return f"enrichment for document {document_id} at version {content_version}: {outcome}"
