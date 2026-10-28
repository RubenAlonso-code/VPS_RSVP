"""The job endpoints over HTTP: enqueue idempotency and the owner-scoped read.

The lifecycle rules are proven in `test_job_service.py` and the worker behavior in
`test_diagnostic_task.py`; these tests prove the transport keeps them: a duplicate enqueue returns the
same job, a stranger's probe is the same forbidden as an unknown job, and no failure shape distinguishes
"not yours" from "does not exist".
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

import pytest
from app.adapters.memory.audit import RecordingAuditLog
from app.adapters.memory.identity import CountingIdGenerator, FixedClock
from app.adapters.memory.jobs import InMemoryJobPublisher, InMemoryJobRepository
from app.api.schemas import ErrorEnvelope
from app.application.jobs import JobService
from app.main import create_app
from fastapi.testclient import TestClient
from tests.helpers import BASE_TIME, DEFAULT_PASSWORD, build_harness

TENANT = "tenant-1"


@dataclass
class JobApiHarness:
    """The app, both services, the in-memory job stack, and the acting user's credential."""

    http: TestClient
    service: JobService
    jobs: InMemoryJobRepository
    publisher: InMemoryJobPublisher
    clock: FixedClock
    tenant_id: str
    user_id: str
    headers: dict[str, str]


def build_api() -> JobApiHarness:
    identity = build_harness()
    jobs = InMemoryJobRepository()
    publisher = InMemoryJobPublisher()
    clock = FixedClock(BASE_TIME)
    service = JobService(
        jobs=jobs,
        publisher=publisher,
        identifiers=CountingIdGenerator(prefix="job"),
        clock=clock,
        audit=RecordingAuditLog(),
    )
    app = create_app(identity_service=identity.service, job_service=service)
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
    return JobApiHarness(
        http=http,
        service=service,
        jobs=jobs,
        publisher=publisher,
        clock=clock,
        tenant_id=registered.json()["tenant_id"],
        user_id=registered.json()["user_id"],
        headers={"Authorization": f"Bearer {session.token}"},
    )


@pytest.fixture()
def api():
    return build_api()


def _error_of(response) -> ErrorEnvelope:
    return ErrorEnvelope.model_validate(response.json())


def _stranger_headers(api: JobApiHarness) -> dict[str, str]:
    """A second account with a live session, in its own tenant (a wrong tenant and a wrong user)."""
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


# --------------------------------------------------------------------- enqueue


def test_enqueue_returns_the_job_and_its_status_is_readable_back(api) -> None:
    created = api.http.post("/api/v1/jobs", json={}, headers=api.headers)
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["job_type"] == "diagnostic"
    assert body["status"] == "queued"

    # Row before publish: the broker has one delivery for exactly the job the response named.
    assert [job.id for job in api.publisher.pending] == [body["job_id"]]

    status = api.http.get(f"/api/v1/jobs/{body['job_id']}", headers=api.headers)
    assert status.status_code == 200
    payload = status.json()
    assert payload["job_id"] == body["job_id"]
    assert payload["status"] == "queued"
    assert payload["attempts"] == 0
    assert payload["created_at"]


def test_a_duplicate_enqueue_with_the_same_key_returns_the_same_job(api) -> None:
    first = api.http.post("/api/v1/jobs", json={"idempotency_key": "client-key"}, headers=api.headers)
    assert first.status_code == 201
    second = api.http.post("/api/v1/jobs", json={"idempotency_key": "client-key"}, headers=api.headers)
    assert second.status_code == 200
    assert second.json()["job_id"] == first.json()["job_id"]
    # Two enqueues, one row.
    assert [job.id for job in api.publisher.pending].count(first.json()["job_id"]) == 2
    different = api.http.post("/api/v1/jobs", json={"idempotency_key": "other-key"}, headers=api.headers)
    assert different.json()["job_id"] != first.json()["job_id"]


def test_an_absent_client_key_derives_a_stable_server_side_key(api) -> None:
    """The derived key deduplicates a retried request that keeps its X-Request-ID."""
    headers = {**api.headers, "X-Request-ID": "same-request-id-1"}
    first = api.http.post("/api/v1/jobs", json={}, headers=headers)
    second = api.http.post("/api/v1/jobs", json={}, headers=headers)
    assert first.json()["job_id"] == second.json()["job_id"]
    fresh = api.http.post("/api/v1/jobs", json={}, headers=api.headers)
    assert fresh.json()["job_id"] != first.json()["job_id"]


def test_an_unusable_idempotency_key_is_a_validation_error(api) -> None:
    too_long = api.http.post("/api/v1/jobs", json={"idempotency_key": "k" * 201}, headers=api.headers)
    assert too_long.status_code == 422
    assert _error_of(too_long).error.code == "validation_error"

    blank = api.http.post("/api/v1/jobs", json={"idempotency_key": "   "}, headers=api.headers)
    assert blank.status_code == 422
    assert _error_of(blank).error.code == "validation_error"


# --------------------------------------------------------------------- the owner-scoped read


def test_a_wrong_tenant_and_an_unknown_job_are_the_same_forbidden(api) -> None:
    created = api.http.post("/api/v1/jobs", json={}, headers=api.headers)
    job_id = created.json()["job_id"]
    stranger = _stranger_headers(api)

    baseline = api.http.get("/api/v1/jobs/does-not-exist", headers=stranger)
    assert baseline.status_code == 403
    probe = api.http.get(f"/api/v1/jobs/{job_id}", headers=stranger)
    assert probe.status_code == 403
    # Same envelope, no reason: "someone else's job" and "no such job" are indistinguishable.
    assert _error_of(probe).error == _error_of(baseline).error


def test_an_ownerless_system_job_is_403_shaped_like_unknown(api) -> None:
    """A system job has no tenant; no actor may read it through the user-facing endpoint."""
    job = api.service.enqueue(job_type="diagnostic", idempotency_key="system-sweep", tenant_id=None)
    api.publisher.drain()
    denied = api.http.get(f"/api/v1/jobs/{job.id}", headers=api.headers)
    unknown = api.http.get("/api/v1/jobs/does-not-exist", headers=api.headers)
    assert denied.status_code == 403
    assert _error_of(denied).error == _error_of(unknown).error


def test_an_unauthenticated_request_is_rejected_before_any_resource_lookup(api) -> None:
    created = api.http.post("/api/v1/jobs", json={}, headers=api.headers)
    assert api.http.get(f"/api/v1/jobs/{created.json()['job_id']}").status_code == 401
    assert api.http.post("/api/v1/jobs", json={}).status_code == 401
    get_error = api.http.get("/api/v1/jobs/some-id")
    post_error = api.http.post("/api/v1/jobs", json={})
    assert _error_of(get_error).error.code == "unauthenticated"
    assert _error_of(post_error).error.code == "unauthenticated"


# --------------------------------------------------------------------- state the read exposes


def test_the_read_reflects_lifecycle_changes_the_service_recorded(api) -> None:
    created = api.http.post("/api/v1/jobs", json={}, headers=api.headers)
    job_id = created.json()["job_id"]
    api.service.claim(job_id=job_id)
    api.clock.advance(timedelta(minutes=1))
    api.service.succeed(job_id=job_id)

    payload = api.http.get(f"/api/v1/jobs/{job_id}", headers=api.headers).json()
    assert payload["status"] == "succeeded"
    assert payload["started_at"] == BASE_TIME.isoformat()
    assert payload["finished_at"] == (BASE_TIME + timedelta(minutes=1)).isoformat()
    assert payload["last_error"] is None
