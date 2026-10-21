"""Observability observer for the job progress bus (F9-02, ADR 0048 D3/D4).

A decorator over any `JobProgressBus`: every transition a job service broadcasts is also emitted
as a structured `job_progress` event, and the inner bus still receives the event unchanged. The
event is emitted *before* forwarding, so a bus failure cannot cost the observability record —
progress broadcasts are best-effort for correctness (the row is the source of truth), but they
are exactly what the trace continuity and the stuck-job alert read. Reads delegate untouched:
observability observes broadcasts; it never sits between a subscriber and its stream.
"""

from __future__ import annotations

from collections.abc import Iterator

from app.adapters.observability.structured import StructuredLogger
from app.application.ports import JobProgressBus
from app.domain.progress import JobProgressEvent


class ObservabilityProgressBus:
    """Forwards progress events to the real bus and mirrors each as a structured event."""

    def __init__(self, inner: JobProgressBus, events: StructuredLogger | None = None) -> None:
        self._inner = inner
        self._events = events if events is not None else StructuredLogger()

    def publish(self, job_id: str, event: JobProgressEvent) -> str:
        """Mirror the transition, then forward to the real bus and return its stream id."""
        self._events.event(
            "job_progress",
            job_id=job_id,
            job_type=event.job_type.value,
            attempt=event.attempts,
            status=event.status.value,
        )
        return self._inner.publish(job_id, event)

    def read(
        self,
        job_id: str,
        *,
        after: str | None = None,
        block_seconds: float | None = None,
        max_events: int = 100,
    ) -> Iterator[tuple[str, JobProgressEvent]]:
        """Delegate the subscription side untouched."""
        return self._inner.read(job_id, after=after, block_seconds=block_seconds, max_events=max_events)
