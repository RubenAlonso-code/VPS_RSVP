"""The correction use case: versioned language correction as an idempotent job (ADR 0026 D4).

Transport-free, like every application service. The correction request is never executed inline:
it enqueues a `correct_document` job keyed by `(document, language)`, so requesting the same
correction again returns the existing job instead of queueing duplicate work. Execution runs
through the ingestion pipeline with a language override and appends the next immutable version —
a correction never mutates an existing version.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.application.jobs import JobService
from app.application.ports import AuditLog, DocumentRepository
from app.domain.authorization import Actor
from app.domain.errors import AuthorizationDenied, InvalidValue
from app.domain.jobs import JobType

# Light BCP-47 shape validation: a primary tag plus optional subtags. The pipeline does not need
# the registry — the tokenizer policy falls back to defaults for unknown tags.
_LANGUAGE_TAG = re.compile(r"^[A-Za-z]{2,8}(-[A-Za-z0-9]{1,8})*$")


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
        if not _LANGUAGE_TAG.fullmatch(language):
            raise InvalidValue(f"language {language!r} is not a BCP-47 language tag")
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
