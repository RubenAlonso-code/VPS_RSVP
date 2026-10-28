"""The reading API's HTTP contract (package F3-04).

Service semantics are pinned in `test_reading.py`; these tests pin the transport: the idempotent
batch route (202-free — the batch always answers with per-event outcomes), the honest 404 for a
missing position, the fixed 403 envelope for strangers, and the 422 edge rejections.

Run with: `PYTHONPATH=apps/api .venv/bin/python -m pytest apps/api/tests/test_reading_api.py -q`
"""

from __future__ import annotations

from dataclasses import dataclass

from app.adapters.memory.audit import RecordingAuditLog
from app.adapters.memory.reading import InMemoryReadingRepository
from app.adapters.memory.uploads import InMemoryDocumentRepository
from app.application.reading import ReadingService
from app.domain.uploads import Document
from app.main import create_app
from fastapi.testclient import TestClient
from tests.helpers import BASE_TIME, DEFAULT_PASSWORD, build_harness

DOCUMENT = "55555555-5555-5555-5555-555555555555"
SESSION = "66666666-6666-6666-6666-666666666666"


@dataclass
class ReadingApiHarness:
    http: TestClient
    reading: InMemoryReadingRepository
    headers: dict[str, str]
    stranger_headers: dict[str, str]


def build_api() -> ReadingApiHarness:
    identity = build_harness()
    documents = InMemoryDocumentRepository()
    reading = InMemoryReadingRepository()
    app = create_app(
        identity_service=identity.service,
        reading_service=ReadingService(documents=documents, audit=RecordingAuditLog(), reading=reading),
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
    documents.add(
        Document(
            id=DOCUMENT,
            tenant_id=registered.json()["tenant_id"],
            owner_user_id=registered.json()["user_id"],
            title="Libro",
            created_at=BASE_TIME,
        )
    )
    owner_session = identity.login(email="owner@example.invalid")
    owner_headers = {"Authorization": f"Bearer {owner_session.token}"}
    http.post(
        "/api/v1/auth/register",
        json={
            "email": "other@example.invalid",
            "display_name": "Other",
            "password": DEFAULT_PASSWORD,
            "tenant_slug": "other-co",
        },
    )
    stranger_session = identity.login(email="other@example.invalid")
    return ReadingApiHarness(
        http=http,
        reading=reading,
        headers=owner_headers,
        stranger_headers={"Authorization": f"Bearer {stranger_session.token}"},
    )


def test_register_session_then_batch_events_is_idempotent_over_http() -> None:
    api = build_api()
    created = api.http.post(
        f"/api/v1/documents/{DOCUMENT}/reading/sessions",
        headers=api.headers,
        json={"session_id": SESSION, "device_id": "device-1", "mode": "rsvp", "version": 1},
    )
    assert created.status_code == 201
    # Re-post: same 201 contract (idempotent), not a 409.
    again = api.http.post(
        f"/api/v1/documents/{DOCUMENT}/reading/sessions",
        headers=api.headers,
        json={"session_id": SESSION, "device_id": "device-1", "mode": "rsvp", "version": 1},
    )
    assert again.status_code == 201

    batch = {
        "session_id": SESSION,
        "device_id": "device-1",
        "events": [
            {
                "id": "77777777-7777-7777-7777-777777770001",
                "seq": 1,
                "type": "playback_started",
                "occurred_at": "2026-10-12T10:00:00Z",
                "payload": {"wpm": 300},
            },
            {
                "id": "77777777-7777-7777-7777-777777770002",
                "seq": 2,
                "type": "position_report",
                "occurred_at": "2026-10-12T10:00:05Z",
            },
        ],
    }
    first = api.http.post(f"/api/v1/documents/{DOCUMENT}/reading/events", headers=api.headers, json=batch)
    assert first.status_code == 200
    assert first.json()["accepted"] and not first.json()["duplicates"]
    retry = api.http.post(f"/api/v1/documents/{DOCUMENT}/reading/events", headers=api.headers, json=batch)
    assert retry.status_code == 200
    assert retry.json()["accepted"] == []
    assert len(retry.json()["duplicates"]) == 2


def test_position_round_trip_and_the_honest_404() -> None:
    api = build_api()
    missing = api.http.get(f"/api/v1/documents/{DOCUMENT}/reading/position?device_id=device-1", headers=api.headers)
    assert missing.status_code == 404
    put = api.http.put(
        f"/api/v1/documents/{DOCUMENT}/reading/position",
        headers=api.headers,
        json={
            "device_id": "device-1",
            "version": 1,
            "node_stable_id": "node-9",
            "token_ordinal": 42,
            "mode": "rsvp",
        },
    )
    assert put.status_code == 200
    got = api.http.get(f"/api/v1/documents/{DOCUMENT}/reading/position?device_id=device-1", headers=api.headers)
    assert got.status_code == 200
    body = got.json()
    assert body["node_stable_id"] == "node-9"
    assert body["token_ordinal"] == 42
    summary = api.http.get(f"/api/v1/documents/{DOCUMENT}/reading/summary", headers=api.headers)
    assert summary.status_code == 200
    assert summary.json()["computation_version"] == "reading-summary-v1"
    assert summary.json()["latest_position"]["token_ordinal"] == 42


def test_a_stranger_gets_the_fixed_403_and_bad_events_a_422() -> None:
    api = build_api()
    stranger = api.http.post(
        f"/api/v1/documents/{DOCUMENT}/reading/events",
        headers=api.stranger_headers,
        json={
            "session_id": SESSION,
            "device_id": "device-1",
            "events": [
                {
                    "id": "77777777-7777-7777-7777-777777770001",
                    "seq": 1,
                    "type": "seek",
                    "occurred_at": "2026-10-12T10:00:00Z",
                }
            ],
        },
    )
    assert stranger.status_code == 403
    bad_type = api.http.post(
        f"/api/v1/documents/{DOCUMENT}/reading/events",
        headers=api.headers,
        json={
            "session_id": SESSION,
            "device_id": "device-1",
            "events": [
                {
                    "id": "77777777-7777-7777-7777-777777770001",
                    "seq": 1,
                    "type": "shrug",
                    "occurred_at": "2026-10-12T10:00:00Z",
                }
            ],
        },
    )
    assert bad_type.status_code == 422
    bad_position = api.http.put(
        f"/api/v1/documents/{DOCUMENT}/reading/position",
        headers=api.headers,
        json={"device_id": "device-1", "version": 1, "node_stable_id": "", "token_ordinal": 0, "mode": "rsvp"},
    )
    assert bad_position.status_code == 422
