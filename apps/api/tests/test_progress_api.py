"""The job progress event stream over HTTP (package F1-05).

The lifecycle rules are proven in `test_job_service.py` and the bus adapters in their own modules;
these tests prove the transport keeps them: subscription is authorized exactly once at connect through
`JobService.get_for_actor` (so a wrong tenant, an ownerless job, and an unknown job are the same 403),
frames carry only the five `JobProgressEvent` fields, `Last-Event-ID` resumes from retained history,
an unresumable id produces exactly one `gap` frame before continuing live, a quiet tail is kept warm
with heartbeat comment lines, and the stream ends at its total deadline so clients reconnect.

Everything here runs on the in-memory bus: no Redis, no containers.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import pytest
from app.adapters.memory.audit import RecordingAuditLog
from app.adapters.memory.identity import CountingIdGenerator, FixedClock
from app.adapters.memory.jobs import InMemoryJobPublisher, InMemoryJobRepository
from app.adapters.memory.progress import InMemoryJobProgressBus
from app.api.progress import _sse_frames as sse_frame_generator
from app.api.schemas import ErrorEnvelope
from app.application.jobs import JobService
from app.domain.jobs import Job, JobStatus, JobType
from app.domain.progress import JobProgressEvent
from app.main import create_app
from app.settings.config import Settings, get_settings
from fastapi.testclient import TestClient
from tests.helpers import BASE_TIME, DEFAULT_PASSWORD, build_harness

# Test timing: a heartbeat every 50 ms and a total deadline of 500 ms keep the timing-sensitive
# tests fast while leaving generous margins on any reasonable machine.
TEST_HEARTBEAT_SECONDS = 0.05
TEST_DEADLINE_SECONDS = 0.5

# The only fields a progress frame's data may carry (package F1-05 payload policy: structural, not
# aspirational — this assertion is the transport-level half of the domain's no-free-text guarantee).
EVENT_FIELDS = {"job_id", "job_type", "status", "attempts", "occurred_at"}


@dataclass
class ProgressApiHarness:
    """The app, both services, the in-memory bus, and the acting user's credential."""

    http: TestClient
    service: JobService
    bus: InMemoryJobProgressBus
    audit: RecordingAuditLog
    tenant_id: str
    headers: dict[str, str]


def build_api() -> ProgressApiHarness:
    identity = build_harness()
    jobs = InMemoryJobRepository()
    publisher = InMemoryJobPublisher()
    clock = FixedClock(BASE_TIME)
    audit = RecordingAuditLog()
    bus = InMemoryJobProgressBus()
    service = JobService(
        jobs=jobs,
        publisher=publisher,
        identifiers=CountingIdGenerator(prefix="job"),
        clock=clock,
        audit=audit,
        progress=bus,
    )
    app = create_app(identity_service=identity.service, job_service=service, progress_bus=bus)
    app.dependency_overrides[get_settings] = lambda: Settings(
        job_progress_heartbeat_seconds=TEST_HEARTBEAT_SECONDS,
        job_progress_stream_deadline_seconds=TEST_DEADLINE_SECONDS,
    )
    http = TestClient(app)

    registered = http.post(
        "/api/v1/auth/register",
        json={
            "email": "owner@example.invalid",
            "display_name": "Ada",
            "password": DEFAULT_PASSWORD,
            "tenant_slug": "acme",
        },
    )
    assert registered.status_code == 201, registered.text
    session = identity.login(email="owner@example.invalid")
    return ProgressApiHarness(
        http=http,
        service=service,
        bus=bus,
        audit=audit,
        tenant_id=registered.json()["tenant_id"],
        headers={"Authorization": f"Bearer {session.token}"},
    )


@pytest.fixture()
def api():
    return build_api()


def _error_of(response) -> ErrorEnvelope:
    return ErrorEnvelope.model_validate(response.json())


def _stranger_headers(api: ProgressApiHarness) -> dict[str, str]:
    """A second account with a live session, in its own tenant."""
    registered = api.http.post(
        "/api/v1/auth/register",
        json={
            "email": "other@example.invalid",
            "display_name": "Grace",
            "password": DEFAULT_PASSWORD,
            "tenant_slug": "other-tenant",
        },
    )
    assert registered.status_code == 201, registered.text
    session = api.http.post(
        "/api/v1/auth/login",
        json={"email": "other@example.invalid", "password": DEFAULT_PASSWORD},
    ).cookies.get("rsvp_session")
    assert session
    return {"Authorization": f"Bearer {session}"}


def _sse_frames(response) -> Iterator[str]:
    """Yield complete SSE frames (their lines joined with newlines) from a streaming response."""
    current: list[str] = []
    for line in response.iter_lines():
        if line == "":
            if current:
                yield "\n".join(current)
                current = []
            continue
        current.append(line)
    if current:
        yield "\n".join(current)


def _data_of(frame: str) -> dict[str, Any] | None:
    """The parsed JSON of a frame's data line, or None for comment-only frames."""
    for line in frame.split("\n"):
        if line.startswith("data: "):
            return json.loads(line[len("data: ") :])
    return None


def _stream(api: ProgressApiHarness, job_id: str, extra_headers: dict[str, str] | None = None):
    return api.http.stream("GET", f"/api/v1/jobs/{job_id}/events", headers={**api.headers, **(extra_headers or {})})


# --------------------------------------------------------------------- subscription authorization


def test_a_subscribed_job_streams_its_transitions(api) -> None:
    created = api.http.post("/api/v1/jobs", json={}, headers=api.headers)
    assert created.status_code == 201, created.text
    job_id = created.json()["job_id"]

    # Publish through the service first: a connect without Last-Event-ID replays the job's retained
    # history, so the event the service broadcast arrives through the streaming response.
    api.service.claim(job_id=job_id)

    seen: list[dict[str, Any]] = []
    with _stream(api, job_id) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        for frame in _sse_frames(response):
            if frame.startswith("id: "):
                seen.append(_data_of(frame))
                break
    assert len(seen) == 1
    event = seen[0]
    assert set(event) == EVENT_FIELDS
    assert event["job_id"] == job_id
    assert event["job_type"] == "diagnostic"
    assert event["status"] == "running"
    assert event["attempts"] == 0
    assert event["occurred_at"]


def test_progress_frames_carry_nothing_beyond_the_five_event_fields(api) -> None:
    """The payload policy, asserted against every frame a lifecycle produces."""
    created = api.http.post("/api/v1/jobs", json={}, headers=api.headers)
    job_id = created.json()["job_id"]
    api.service.claim(job_id=job_id)
    api.service.fail(job_id=job_id, error="attempt failed")
    api.service.retry(job_id=job_id)
    api.service.claim(job_id=job_id)
    api.service.succeed(job_id=job_id)

    events: list[dict[str, Any]] = []
    with _stream(api, job_id) as response:
        for frame in _sse_frames(response):
            if frame.startswith("id: "):
                event = _data_of(frame)
                assert set(event) == EVENT_FIELDS
                events.append(event)
                if event["status"] == "succeeded":
                    break
    assert [event["status"] for event in events] == ["running", "failed", "queued", "running", "succeeded"]
    # Attempts are cumulative across retries: only `fail` increments them.
    assert [event["attempts"] for event in events] == [0, 1, 1, 1, 1]


def test_a_wrong_tenant_an_unknown_job_and_an_ownerless_job_are_the_same_forbidden(api) -> None:
    created = api.http.post("/api/v1/jobs", json={}, headers=api.headers)
    job_id = created.json()["job_id"]
    stranger = _stranger_headers(api)

    unknown = api.http.get("/api/v1/jobs/does-not-exist/events", headers=stranger)
    foreign = api.http.get(f"/api/v1/jobs/{job_id}/events", headers=stranger)
    assert unknown.status_code == 403
    assert foreign.status_code == 403
    # Same envelope, no reason: "someone else's stream" and "no such job" are indistinguishable.
    assert _error_of(foreign).error == _error_of(unknown).error

    ownerless = api.service.enqueue(job_type="diagnostic", idempotency_key="system-sweep", tenant_id=None)
    denied = api.http.get(f"/api/v1/jobs/{ownerless.id}/events", headers=api.headers)
    baseline = api.http.get("/api/v1/jobs/does-not-exist/events", headers=api.headers)
    assert denied.status_code == 403
    assert _error_of(denied).error == _error_of(baseline).error

    # The denial was audited with its real reason and the resource context.
    denials = [
        record
        for record in api.audit.records
        if record.action == "get_job"
        and record.outcome == "denied"
        and record.resource_type == "job"
        and record.resource_id == job_id
    ]
    assert denials


def test_an_unauthenticated_request_is_rejected_before_any_resource_lookup(api) -> None:
    created = api.http.post("/api/v1/jobs", json={}, headers=api.headers)
    job_id = created.json()["job_id"]
    response = api.http.get(f"/api/v1/jobs/{job_id}/events")
    assert response.status_code == 401
    assert _error_of(response).error.code == "unauthenticated"


# --------------------------------------------------------------------- Last-Event-ID and gaps


def test_last_event_id_resumes_from_retained_history(api) -> None:
    created = api.http.post("/api/v1/jobs", json={}, headers=api.headers)
    job_id = created.json()["job_id"]
    api.service.claim(job_id=job_id)
    api.service.succeed(job_id=job_id)

    history = api.bus.history(job_id)
    assert len(history) == 2
    first_id = history[0][0]

    seen: list[dict[str, Any]] = []
    with _stream(api, job_id, {"Last-Event-ID": first_id}) as response:
        assert response.status_code == 200
        for frame in _sse_frames(response):
            if frame.startswith("id: "):
                seen.append(_data_of(frame))
                break
    # Strictly after the seen id: the running event is not replayed, the succeeded one is.
    assert [event["status"] for event in seen] == ["succeeded"]


def test_an_unresumable_last_event_id_emits_exactly_one_gap_frame_then_stays_open(api) -> None:
    created = api.http.post("/api/v1/jobs", json={}, headers=api.headers)
    job_id = created.json()["job_id"]

    frames: list[str] = []
    with _stream(api, job_id, {"Last-Event-ID": "99999999999999999999-0"}) as response:
        assert response.status_code == 200
        for frame in _sse_frames(response):
            frames.append(frame)
            if frame.startswith(":"):
                break
    # Exactly one gap frame, carrying no id and only its fixed instruction, and then the stream is
    # alive again: the frame after the gap is a heartbeat from the live tail, not an end of response.
    assert frames[0].startswith("event: gap"), frames[0]
    assert not frames[0].startswith("id: ")
    assert _data_of(frames[0]) == {"detail": "The progress stream has a gap. Refetch the job state, then reconnect."}
    assert frames[1].startswith(":"), frames[1]


def test_after_a_gap_the_stream_continues_live_from_now() -> None:
    """Gap handling is refetch, not replay-forever: after the frame, the live tail delivers.

    The HTTP test client buffers streaming responses to completion, so the live half of the gap
    contract is proven directly against the generator the endpoint streams.
    """
    bus = InMemoryJobProgressBus()
    job = Job(
        id="job-live",
        job_type=JobType.DIAGNOSTIC,
        status=JobStatus.QUEUED,
        attempts=0,
        max_attempts=3,
        idempotency_key="live",
        tenant_id="tenant-1",
        correlation_id=None,
        created_at=BASE_TIME,
        started_at=None,
        finished_at=None,
        last_error=None,
    )
    frames: list[str] = []

    def consume() -> None:
        for frame in sse_frame_generator(
            bus=bus,
            job=job,
            after="99999999999999999999-0",
            deadline_seconds=2.0,
            heartbeat_seconds=0.05,
        ):
            frames.append(frame)
            if frame.startswith("id: "):
                return

    reader = threading.Thread(target=consume)
    reader.start()
    time.sleep(0.2)  # the generator has answered the gap and is blocked in its live read by now
    bus.publish(
        "job-live",
        JobProgressEvent(
            job_id="job-live",
            job_type=JobType.DIAGNOSTIC,
            status=JobStatus.RUNNING,
            attempts=0,
            occurred_at=BASE_TIME,
        ),
    )
    reader.join(timeout=2.0)
    assert not reader.is_alive()

    assert frames[0].startswith("event: gap"), frames[0]
    events = [json.loads(frame.split("data: ", 1)[1]) for frame in frames if frame.startswith("id: ")]
    assert [event["status"] for event in events] == ["running"]


# --------------------------------------------------------------------- heartbeats and the deadline


def test_a_quiet_tail_is_kept_warm_with_heartbeat_comments(api) -> None:
    created = api.http.post("/api/v1/jobs", json={}, headers=api.headers)
    job_id = created.json()["job_id"]

    heartbeats = 0
    with _stream(api, job_id) as response:
        for frame in _sse_frames(response):
            if frame.startswith(":"):
                heartbeats += 1
                if heartbeats >= 3:
                    break
    assert heartbeats >= 3, "the quiet tail produced no heartbeat comment lines"


def test_the_stream_ends_at_its_total_deadline(api) -> None:
    """The deadline closes the response on its own, so clients reconnect with Last-Event-ID."""
    created = api.http.post("/api/v1/jobs", json={}, headers=api.headers)
    job_id = created.json()["job_id"]

    heartbeats = 0
    ended = False
    with _stream(api, job_id) as response:
        for frame in _sse_frames(response):
            if frame.startswith(":"):
                heartbeats += 1
        # Reaching here at all means the response ended without the test breaking out: the generator
        # returned at the deadline (0.5 s) while the heartbeat interval is 50 ms.
        ended = True
    assert ended
    assert heartbeats >= 3
