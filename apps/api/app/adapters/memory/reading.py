"""The in-memory `ReadingRepository` (F3-04): hermetic tests mirror the SQL semantics exactly.

Same dedup keys (event id PK, `(device_id, seq)` unique), same late-event classification, same
last-write-wins positions, same summary derivation — so a hermetic failure is a real contract
failure, not a fake-vs-real drift.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from app.domain.reading import (
    SUMMARY_COMPUTATION_VERSION,
    ReadingEvent,
    ReadingPosition,
    ReadingSession,
    ReadingSummary,
)


class InMemoryReadingRepository:
    """The whole reading store in dictionaries, ordered like the SQL implementation."""

    def __init__(self) -> None:
        self._sessions: dict[str, ReadingSession] = {}
        self._events: dict[str, ReadingEvent] = {}
        self._device_seqs: dict[tuple[str, int], str] = {}
        self._watermarks: dict[str, int] = {}
        self._positions: dict[tuple[str, str], ReadingPosition] = {}

    def register_session(self, session: ReadingSession) -> None:
        self._sessions.setdefault(session.session_id, session)

    def ingest_events(
        self,
        events: Sequence[ReadingEvent],
        *,
        recorded_at: datetime,
    ) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
        accepted: list[str] = []
        duplicates: list[str] = []
        late: list[str] = []
        for event in events:
            seq_key = (event.device_id, event.seq)
            if event.event_id in self._events or seq_key in self._device_seqs:
                duplicates.append(event.event_id)
                continue
            watermark = self._watermarks.get(event.device_id, 0)
            is_late = event.seq <= watermark
            stored = event.model_copy(update={"is_late": is_late})
            self._events[event.event_id] = stored
            self._device_seqs[seq_key] = event.event_id
            if not is_late:
                self._watermarks[event.device_id] = event.seq
            accepted.append(event.event_id)
            if is_late:
                late.append(event.event_id)
        return tuple(accepted), tuple(duplicates), tuple(late)

    def upsert_position(self, position: ReadingPosition) -> None:
        existing = self._positions.get((position.document_id, position.device_id))
        if existing is not None and existing.updated_at > position.updated_at:
            # A stale PUT that commits after a newer one must not win (position-race, F3-04).
            return
        self._positions[(position.document_id, position.device_id)] = position

    def get_position(self, document_id: str, device_id: str) -> ReadingPosition | None:
        return self._positions.get((document_id, device_id))

    def sessions_for_document(self, document_id: str) -> list[ReadingSession]:
        """All sessions registered for one document (the insights source, F5-04)."""
        return [s for s in self._sessions.values() if s.document_id == document_id]

    def events_for_document(self, document_id: str) -> list[ReadingEvent]:
        """All append-only events of one document (the insights source, F5-04)."""
        return [e for e in self._events.values() if e.document_id == document_id]

    def positions_for_document(self, document_id: str) -> list[ReadingPosition]:
        """All stored positions of one document, across devices (the export source, F5-06)."""
        return [p for p in self._positions.values() if p.document_id == document_id]

    def delete_for_document(self, tenant_id: str, document_id: str) -> int:
        removed = 0
        for event_id in [e.event_id for e in self._events.values() if e.document_id == document_id]:
            event = self._events.pop(event_id)
            self._device_seqs.pop((event.device_id, event.seq), None)
            removed += 1
        for session_id in [s.session_id for s in self._sessions.values() if s.document_id == document_id]:
            self._sessions.pop(session_id, None)
            removed += 1
        for key in [k for k, p in self._positions.items() if p.document_id == document_id]:
            self._positions.pop(key, None)
            removed += 1
        return removed

    def document_summary(self, document_id: str) -> ReadingSummary:
        events = [e for e in self._events.values() if e.document_id == document_id]
        sessions = [s for s in self._sessions.values() if s.document_id == document_id]
        positions = [p for p in self._positions.values() if p.document_id == document_id]
        latest = max(positions, key=lambda p: p.updated_at) if positions else None
        last_event_at = max((e.occurred_at for e in events), default=None)
        return ReadingSummary(
            document_id=document_id,
            computation_version=SUMMARY_COMPUTATION_VERSION,
            session_count=len(sessions),
            event_count=len(events),
            devices=tuple(sorted({e.device_id for e in events})),
            latest_position=latest,
            last_event_at=last_event_at,
        )

    def event(self, event_id: str) -> ReadingEvent | None:
        """Test helper: read one stored event back."""
        return self._events.get(event_id)
