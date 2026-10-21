"""Trace continuity by shared identifiers (F9-02, ADR 0048 D3).

Pinned here: every completed request emits a `request_completed` event carrying the same
correlation id the response header, the error envelopes, and the audit events use, and job
transitions observed through the progress bus emit `job_progress` events with the job's
identity — together, a request/job trace is a matter of filtering by id, not of vendor spans.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from app.adapters.memory.audit import RecordingAuditLog
from app.adapters.memory.identity import CountingIdGenerator, FixedClock
from app.adapters.memory.jobs import InMemoryJobPublisher, InMemoryJobRepository
from app.adapters.memory.progress import InMemoryJobProgressBus
from app.adapters.observability.progress import ObservabilityProgressBus
from app.adapters.observability.structured import StructuredLogger
from app.application.jobs import JobService
from app.main import create_app
from fastapi.testclient import TestClient
from tests.helpers import build_harness

BASE_TIME = datetime(2026, 1, 1, tzinfo=UTC)


class TestRequestTrace:
    def test_every_completed_request_emits_request_completed(self, caplog) -> None:
        harness = build_harness()
        client = TestClient(create_app(identity_service=harness.service))
        with caplog.at_level(logging.INFO, logger="rsvp.events"):
            response = client.get("/api/healthz")
        completed = [record for record in caplog.records if getattr(record, "event", None) == "request_completed"]
        assert completed, "every completed request must emit a request_completed event"
        event = completed[-1]
        assert event.request_id == response.headers["X-Request-ID"]
        assert event.status == 200
        assert event.duration_ms >= 0

    def test_error_responses_carry_the_same_correlation_id(self, caplog) -> None:
        harness = build_harness()
        client = TestClient(create_app(identity_service=harness.service))
        with caplog.at_level(logging.INFO, logger="rsvp.events"):
            response = client.get("/api/v1/documents")
        completed = [record for record in caplog.records if getattr(record, "event", None) == "request_completed"]
        assert completed
        assert completed[-1].request_id == response.headers["X-Request-ID"]
        assert completed[-1].status == 401


class TestJobTrace:
    def test_job_transitions_emit_identity_events(self, caplog) -> None:
        service = JobService(
            jobs=InMemoryJobRepository(),
            publisher=InMemoryJobPublisher(),
            identifiers=CountingIdGenerator(prefix="job"),
            clock=FixedClock(BASE_TIME),
            audit=RecordingAuditLog(),
            progress=ObservabilityProgressBus(InMemoryJobProgressBus(), StructuredLogger()),
        )
        job = service.enqueue(job_type="diagnostic", idempotency_key="trace-1")
        with caplog.at_level(logging.INFO, logger="rsvp.events"):
            service.claim(job_id=job.id)
            service.succeed(job_id=job.id)
        events = [record for record in caplog.records if getattr(record, "event", None) == "job_progress"]
        # The domain's own vocabulary: a claim broadcasts `running` with the attempt counter at 0
        # (it counts *completed* attempts, incrementing on failures/retries, not on claims).
        assert [(record.status, record.attempt) for record in events] == [("running", 0), ("succeeded", 0)]
        assert all(record.job_id == job.id for record in events)
        assert all(record.job_type == "diagnostic" for record in events)

    def test_the_observability_bus_still_forwards_to_the_real_bus(self) -> None:
        inner = InMemoryJobProgressBus()
        service = JobService(
            jobs=InMemoryJobRepository(),
            publisher=InMemoryJobPublisher(),
            identifiers=CountingIdGenerator(prefix="job"),
            clock=FixedClock(BASE_TIME),
            audit=RecordingAuditLog(),
            progress=ObservabilityProgressBus(inner, StructuredLogger()),
        )
        job = service.enqueue(job_type="diagnostic", idempotency_key="trace-2")
        service.claim(job_id=job.id)
        assert inner.history(job.id) != ()
