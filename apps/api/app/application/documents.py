"""Document library use cases: the list a user reads from (package F3-01).

The library is a read-only view over documents the actor owns, with the ingestion state embedded so
the UI can show one row per document without N follow-up calls. It adds no policy of its own: the
tenant-and-owner scope is the same `_owned_document` boundary every other use case enforces, applied
to the list instead of one row.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from app.adapters.observability.audit import LoggingAuditLog
from app.application.ports import AuditLog, DocumentProcessingRepository, DocumentRepository
from app.domain.authorization import Actor
from app.domain.errors import AuthorizationDenied
from app.domain.ingestion import DocumentProcessingStatus


@dataclass(frozen=True, slots=True)
class DocumentSummary:
    """One library row: identity, title, and the document's current pipeline state."""

    document_id: str
    title: str
    created_at: datetime
    # None means ingestion has never been requested; the vocabulary is the pipeline's own.
    processing_status: DocumentProcessingStatus | None


class DocumentService:
    """List and describe a user's documents for the library UI."""

    def __init__(
        self,
        *,
        documents: DocumentRepository,
        processing: DocumentProcessingRepository,
        audit: AuditLog | None = None,
    ) -> None:
        self._documents = documents
        self._processing = processing
        self._audit = audit if audit is not None else LoggingAuditLog()

    def list_documents(self, *, actor: Actor, request_id: str | None = None) -> list[DocumentSummary]:
        """Every document the actor owns in the tenant, newest first.

        The list is owner-scoped exactly like single-document reads: another user's documents in the
        same tenant are invisible, indistinguishably from an empty library.
        """
        documents = self._documents.list_for_owner(actor.tenant_id, actor.user_id)
        summaries: list[DocumentSummary] = []
        for document in documents:
            processing = self._processing.get(actor.tenant_id, document.id)
            summaries.append(
                DocumentSummary(
                    document_id=document.id,
                    title=document.title,
                    created_at=document.created_at,
                    processing_status=processing.status if processing is not None else None,
                )
            )
        self._audit.record(
            action="list_documents",
            outcome="allowed",
            reason="library listed",
            actor_user_id=actor.user_id,
            tenant_id=actor.tenant_id,
            request_id=request_id,
            resource_type="document",
            resource_id=None,
        )
        return summaries

    def document_state(self, *, actor: Actor, document_id: str, request_id: str | None = None) -> DocumentSummary:
        """One document's library row: identity and pipeline state, owner-scoped."""
        document = self._documents.get(actor.tenant_id, document_id)
        if document is None or document.owner_user_id != actor.user_id:
            # The same fixed denial single-document reads give: absence and foreign ownership are
            # indistinguishable, so a stranger's enumeration attempt learns nothing.
            self._audit.record(
                action="read_document_state",
                outcome="denied",
                reason="document is absent or not owned by the actor",
                actor_user_id=actor.user_id,
                tenant_id=actor.tenant_id,
                request_id=request_id,
                resource_type="document",
                resource_id=document_id,
            )
            raise AuthorizationDenied()
        processing = self._processing.get(actor.tenant_id, document_id)
        return DocumentSummary(
            document_id=document.id,
            title=document.title,
            created_at=document.created_at,
            processing_status=processing.status if processing is not None else None,
        )
