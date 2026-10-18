"""The correction use case: versioned language correction as an idempotent job (ADR 0026 D4).

Transport-free, like every application service. The correction request is never executed inline:
it enqueues a `correct_document` job keyed by `(document, language)`, so requesting the same
correction again returns the existing job instead of queueing duplicate work. Execution runs
through the ingestion pipeline with a language override and appends the next immutable version —
a correction never mutates an existing version.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.application.jobs import JobService
from app.application.ports import AuditLog, DocumentRepository
from app.domain.authorization import Actor
from app.domain.canonical import check_language_shape
from app.domain.errors import AuthorizationDenied, InvalidValue
from app.domain.jobs import JobType

# Language shape is the canonical BCP-47 contract (cleanup P2 item 22): the correction gate uses
# the same check that guards persistence, so a shape-valid tag can never be rejected here.


@dataclass(frozen=True, slots=True)
class CorrectionRequested:
    """The accepted correction request: which document, which language, which job will run it."""

    document_id: str
    language: str
    job_id: str


class CorrectionService:
    """Request a language correction for an owned document (ADR 0026 D4)."""

    def __init__(self, *, jobs: JobService, documents: DocumentRepository, audit: AuditLog) -> None:
        self._jobs = jobs
        self._documents = documents
        self._audit = audit

    def request_language_correction(
        self, *, actor: Actor, document_id: str, language: str, request_id: str | None = None
    ) -> CorrectionRequested:
        """Enqueue (or collapse onto) the one `correct_document` job for `(document, language)`."""
        try:
            check_language_shape(language)
        except ValueError as exc:
            raise InvalidValue(str(exc)) from None
        document = self._documents.get(actor.tenant_id, document_id)
        if document is None or document.owner_user_id != actor.user_id:
            self._audit.record(
                action="request_language_correction",
                outcome="denied",
                reason="document is absent or not owned by the actor",
                actor_user_id=actor.user_id,
                tenant_id=actor.tenant_id,
                request_id=request_id,
                resource_type="document",
                resource_id=document_id,
            )
            raise AuthorizationDenied()
        job = self._jobs.enqueue(
            job_type=JobType.CORRECT_DOCUMENT,
            idempotency_key=f"correct_document:{document_id}:{language}",
            tenant_id=actor.tenant_id,
            request_id=request_id,
        )
        return CorrectionRequested(document_id=document_id, language=language, job_id=job.id)


__all__ = ["CorrectionRequested", "CorrectionService"]
