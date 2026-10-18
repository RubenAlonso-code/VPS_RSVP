"""The insights application service (F5-04, ADR 0031): owner-scoped derivation.

The service owns authorization only — the numbers themselves come from the domain's pure
derivation over the append-only sources, so the service keeps no state of its own and can never
disagree with history. The language dimension is resolved from the document's first canonical
version; multi-version documents report version 1's language, and an unknown language stays
honestly `None`.
"""

from __future__ import annotations

from app.application.ports import (
    AssessmentRepository,
    AuditLog,
    CanonicalRepository,
    DocumentRepository,
    ReadingRepository,
)
from app.domain.authorization import Actor
from app.domain.errors import AuthorizationDenied
from app.domain.insights import (
    DocumentInsights,
    LanguageOverview,
    ModeBreakdown,
    ModeOverview,
    OverviewInsights,
    derive_document_insights,
    pool_metric,
)

_OVERVIEW_METRICS = ("tokens_per_minute", "comprehension_ratio", "active_minutes")


class InsightsService:
    """Reads the user's own history and derives versioned, raw-measure snapshots from it."""

    def __init__(
        self,
        *,
        documents: DocumentRepository,
        reading: ReadingRepository,
        assessments: AssessmentRepository,
        canonical: CanonicalRepository | None = None,
        audit: AuditLog,
    ) -> None:
        self._documents = documents
        self._reading = reading
        self._assessments = assessments
        # Optional: the language dimension resolves only when a canonical store is wired; without
        # one the dimension is honestly absent (None), never guessed.
        self._canonical = canonical
        self._audit = audit

    def _owned_document(self, actor: Actor, document_id: str, *, request_id: str | None, action: str) -> None:
        document = self._documents.get(actor.tenant_id, document_id)
        if document is None or document.owner_user_id != actor.user_id:
            self._audit.record(
                action=action,
                outcome="denied",
                reason="document is absent or not owned by the actor",
                actor_user_id=actor.user_id,
                tenant_id=actor.tenant_id,
                request_id=request_id,
                resource_type="document",
                resource_id=document_id,
            )
            raise AuthorizationDenied()

    def _language_of(self, document_id: str) -> str | None:
        # Version 1 by design (ADR 0031): the language dimension is pinned to the document's first
        # canonical version, so later corrections never rewrite reported insights history.
        if self._canonical is None:
            return None
        record = self._canonical.get_version(document_id, 1)
        if record is None:
            return None
        return record.document.language or None

    def _derive(self, *, actor: Actor, document_id: str) -> DocumentInsights:
        return derive_document_insights(
            document_id=document_id,
            sessions=self._reading.sessions_for_document(document_id),
            events=self._reading.events_for_document(document_id),
            attempts=self._assessments.attempts_for_document(document_id, actor.user_id),
            language=self._language_of(document_id),
            difficulty=None,
        )

    def document_insights(self, *, actor: Actor, document_id: str, request_id: str | None = None) -> DocumentInsights:
        """The versioned raw-measure snapshot of one owned document."""
        self._owned_document(actor, document_id, request_id=request_id, action="read_document_insights")
        return self._derive(actor=actor, document_id=document_id)

    def overview(self, *, actor: Actor, request_id: str | None = None) -> OverviewInsights:
        """The per-user roll-up across owned documents, by language and mode."""
        documents = self._documents.list_for_owner(actor.tenant_id, actor.user_id)
        per_document = [self._derive(actor=actor, document_id=document.id) for document in documents]

        by_language: dict[str | None, list[DocumentInsights]] = {}
        for insight in per_document:
            by_language.setdefault(insight.language, []).append(insight)
        languages = tuple(
            LanguageOverview(
                language=language,
                document_count=len(group),
                session_count=sum(insight.session_count for insight in group),
                tokens_per_minute=pool_metric(tuple(insight.metrics["tokens_per_minute"] for insight in group)),
                comprehension_ratio=pool_metric(tuple(insight.metrics["comprehension_ratio"] for insight in group)),
                active_minutes=pool_metric(tuple(insight.metrics["active_minutes"] for insight in group), total=True),
            )
            for language, group in sorted(by_language.items(), key=lambda item: (item[0] is None, item[0] or ""))
        )

        by_mode: dict[str, list[ModeBreakdown]] = {}
        for insight in per_document:
            for entry in insight.by_mode:
                by_mode.setdefault(entry.mode, []).append(entry)
        modes = tuple(
            ModeOverview(
                mode=mode,
                document_count=len(
                    {
                        insight.document_id
                        for insight in per_document
                        if any(entry.mode == mode for entry in insight.by_mode)
                    }
                ),
                session_count=sum(entry.session_count for entry in entries),
                tokens_per_minute=pool_metric(tuple(entry.tokens_per_minute for entry in entries)),
            )
            for mode, entries in sorted(by_mode.items())
        )

        pooled = {
            name: pool_metric(tuple(insight.metrics[name] for insight in per_document), total=name == "active_minutes")
            for name in _OVERVIEW_METRICS
        }
        return OverviewInsights(
            document_count=len(per_document),
            session_count=sum(insight.session_count for insight in per_document),
            metrics=pooled,
            by_language=languages,
            by_mode=modes,
            missing=tuple(name for name, metric_ in pooled.items() if metric_.sample_count == 0),
        )
