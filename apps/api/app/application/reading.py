"""The reading service (F3-04): registration, idempotent batch ingest, positions, summaries.

Ownership follows the same rule as every other service: only the document's owner reads or writes
reading data. The service validates input shapes (event vocabulary, payload size, batch size) and
lets the repository own dedup, so retried batches are always safe.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

from app.application.ports import AuditLog, DocumentRepository, ReadingRepository
from app.domain.authorization import Actor
from app.domain.errors import AuthorizationDenied
from app.domain.reading import (
    MAX_BATCH_EVENTS,
    MAX_EVENT_PAYLOAD_BYTES,
    EventIngestResult,
    InvalidReading,
    ReadingEvent,
    ReadingEventType,
    ReadingMode,
    ReadingPosition,
    ReadingSession,
    ReadingSummary,
    TokenPosition,
)


def _require_uuid(value: str, what: str) -> str:
    try:
        uuid.UUID(value)
    except ValueError as exc:
        raise InvalidReading(f"{what} must be a UUID") from exc
    return value


class ReadingService:
    """Application boundary for reading sessions, events, positions, and summaries."""

    def __init__(
        self,
        *,
        documents: DocumentRepository,
        audit: AuditLog,
        reading: ReadingRepository,
    ) -> None:
        self._documents = documents
        self._audit = audit
        self._reading = reading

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

    # --- sessions ---------------------------------------------------------------------------------

    def register_session(
        self,
        *,
        actor: Actor,
        document_id: str,
        session_id: str,
        device_id: str,
        mode: str,
        version: int | None,
        request_id: str | None = None,
    ) -> ReadingSession:
        """Register a client-generated session; re-registration is a no-op (idempotent)."""
        self._owned_document(actor, document_id, request_id=request_id, action="read_content")
        _require_uuid(session_id, "session_id")
        if not device_id or len(device_id) > 128:
            raise InvalidReading("device_id must be 1..128 characters")
        session = ReadingSession(
            document_id=document_id,
            tenant_id=actor.tenant_id,
            session_id=session_id,
            device_id=device_id,
            mode=ReadingMode(mode),
            version=version,
            created_at=datetime.now(UTC),
        )
        self._reading.register_session(session)
        return session

    # --- events -----------------------------------------------------------------------------------

    def ingest_events(
        self,
        *,
        actor: Actor,
        document_id: str,
        session_id: str,
        device_id: str,
        events: list[dict],
        request_id: str | None = None,
    ) -> EventIngestResult:
        """Ingest one batch of client events; duplicates and late events never fail the batch."""
        self._owned_document(actor, document_id, request_id=request_id, action="read_content")
        _require_uuid(session_id, "session_id")
        if not events:
            raise InvalidReading("event batch must not be empty")
        if len(events) > MAX_BATCH_EVENTS:
            raise InvalidReading(f"event batch must not exceed {MAX_BATCH_EVENTS} events")
        parsed: list[ReadingEvent] = []
        for raw in events:
            event = self._parse_event(
                document_id=document_id,
                tenant_id=actor.tenant_id,
                session_id=session_id,
                device_id=device_id,
                raw=raw,
            )
            parsed.append(event)
        accepted, duplicates, late = self._reading.ingest_events(parsed, recorded_at=datetime.now(UTC))
        return EventIngestResult(accepted=accepted, duplicates=duplicates, late=late)

    def _parse_event(
        self,
        *,
        document_id: str,
        tenant_id: str,
        session_id: str,
        device_id: str,
        raw: dict,
    ) -> ReadingEvent:
        try:
            event_id = raw["id"]
            seq = raw["seq"]
            event_type = raw["type"]
            occurred_at = raw["occurred_at"]
        except KeyError as exc:
            raise InvalidReading(f"event is missing required field {exc.args[0]}") from exc
        _require_uuid(event_id, "event id")
        if not isinstance(seq, int) or seq < 1:
            raise InvalidReading("event seq must be an integer >= 1")
        if len(device_id) > 128:
            raise InvalidReading("device_id must be at most 128 characters")
        payload = raw.get("payload") or {}
        if not isinstance(payload, dict):
            raise InvalidReading("event payload must be an object")
        if len(json.dumps(payload).encode()) > MAX_EVENT_PAYLOAD_BYTES:
            raise InvalidReading("event payload exceeds the size cap")
        version = raw.get("version")
        if version is not None and (not isinstance(version, int) or version < 1):
            raise InvalidReading("event version must be a positive integer")
        try:
            occurred = datetime.fromisoformat(str(occurred_at).replace("Z", "+00:00"))
        except ValueError as exc:
            raise InvalidReading("event occurred_at must be an ISO-8601 timestamp") from exc
        if occurred.tzinfo is None:
            raise InvalidReading("event occurred_at must carry a timezone")
        try:
            type_value = ReadingEventType(event_type)
        except ValueError as exc:
            raise InvalidReading(f"unknown event type {event_type!r}") from exc
        return ReadingEvent(
            document_id=document_id,
            tenant_id=tenant_id,
            session_id=session_id,
            device_id=device_id,
            event_id=event_id,
            seq=seq,
            type=type_value,
            occurred_at=occurred,
            payload=payload,
            version=version,
        )

    # --- positions --------------------------------------------------------------------------------

    def upsert_position(
        self,
        *,
        actor: Actor,
        document_id: str,
        device_id: str,
        version: int,
        node_stable_id: str,
        token_ordinal: int,
        mode: str,
        detail: dict | None,
        request_id: str | None = None,
    ) -> ReadingPosition:
        """Set one device's resumable position; last write wins, token identity is the anchor."""
        self._owned_document(actor, document_id, request_id=request_id, action="read_content")
        if not node_stable_id or len(node_stable_id) > 64:
            raise InvalidReading("node_stable_id must be 1..64 characters")
        if not device_id or len(device_id) > 128:
            raise InvalidReading("device_id must be 1..128 characters")
        position = ReadingPosition(
            document_id=document_id,
            tenant_id=actor.tenant_id,
            device_id=device_id,
            position=TokenPosition(
                version=version,
                node_stable_id=node_stable_id,
                token_ordinal=token_ordinal,
                mode=ReadingMode(mode),
                detail=detail,
            ),
            updated_at=datetime.now(UTC),
        )
        self._reading.upsert_position(position)
        return position

    def get_position(
        self,
        *,
        actor: Actor,
        document_id: str,
        device_id: str,
        request_id: str | None = None,
    ) -> ReadingPosition | None:
        """Return the device's resumable position, or None when it has none (honest empty)."""
        self._owned_document(actor, document_id, request_id=request_id, action="read_content")
        return self._reading.get_position(document_id, device_id)

    # --- summaries --------------------------------------------------------------------------------

    def document_summary(
        self,
        *,
        actor: Actor,
        document_id: str,
        request_id: str | None = None,
    ) -> ReadingSummary:
        """Recompute the derived summary; versioned so formula changes are visible."""
        self._owned_document(actor, document_id, request_id=request_id, action="read_content")
        return self._reading.document_summary(document_id)
