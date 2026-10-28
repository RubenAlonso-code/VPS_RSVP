"""The upload endpoints over HTTP: ownership over the wire, expiry, quota, and abort.

The use-case rules are proven in `test_upload_service.py`; these tests prove the transport keeps
them once HTTP, the error envelope, and the actor dependency are involved: a wrong tenant and a
wrong user are the same 403, an expired upload is a 410, an over-quota upload is a 413, and no
failure ever carries a presigned URL or a reason the audit log should have kept.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest
from app.adapters.memory.audit import RecordingAuditLog
from app.adapters.memory.identity import CountingIdGenerator, FixedClock
from app.adapters.memory.storage import InMemoryObjectStorage
from app.adapters.memory.uploads import (
    InMemoryDocumentRepository,
    InMemoryObjectReferenceRepository,
    InMemoryUploadRepository,
)
from app.api.schemas import ErrorEnvelope
from app.application.uploads import UploadService
from app.domain.identity import CONSENT_VERSION, Role, Session, User, UserStatus, session_token_hash
from app.domain.uploads import upload_object_key
from app.main import create_app
from fastapi.testclient import TestClient
from tests.helpers import BASE_TIME, DEFAULT_PASSWORD, build_harness

BUCKET = "test-bucket"
TTL = timedelta(hours=1)
TTL_PLUS_ONE = TTL + timedelta(seconds=1)
PART_SIZE = 256
MAX_BYTES = 1024


@dataclass
class UploadApiHarness:
    """Everything a test needs: the app, both services, the repositories, and the clock."""

    http: TestClient
    uploads: InMemoryUploadRepository
    documents: InMemoryDocumentRepository
    storage: InMemoryObjectStorage
    clock: FixedClock
    tenant_id: str
    user_id: str
    headers: dict[str, str]


def build_api() -> UploadApiHarness:
    identity = build_harness()
    documents = InMemoryDocumentRepository()
    uploads = InMemoryUploadRepository()
    object_references = InMemoryObjectReferenceRepository()
    storage = InMemoryObjectStorage()
    clock = FixedClock(BASE_TIME)
    upload_service = UploadService(
        documents=documents,
        uploads=uploads,
        object_references=object_references,
        storage=storage,
        identifiers=CountingIdGenerator(),
        clock=clock,
        audit=RecordingAuditLog(),
        bucket=BUCKET,
        max_upload_bytes=MAX_BYTES,
        upload_ttl=TTL,
        part_size=PART_SIZE,
    )
    app = create_app(identity_service=identity.service, upload_service=upload_service)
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
    return UploadApiHarness(
        http=http,
        uploads=uploads,
        documents=documents,
        storage=storage,
        clock=clock,
        tenant_id=registered.json()["tenant_id"],
        user_id=registered.json()["user_id"],
        headers={"Authorization": f"Bearer {session.token}"},
    )


@pytest.fixture()
def api():
    return build_api()


def _create_document(http: TestClient, headers: dict[str, str], title: str = "Chapter 1") -> str:
    response = http.post("/api/v1/documents", json={"title": title}, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()["document_id"]


def _start_upload(http: TestClient, headers: dict[str, str], document_id: str, *, expected: int = 512) -> dict:
    response = http.post(
        f"/api/v1/documents/{document_id}/uploads",
        json={"content_type": "application/pdf", "expected_size_bytes": expected},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _error_of(response) -> ErrorEnvelope:
    return ErrorEnvelope.model_validate(response.json())


def _stranger_session_headers(api: UploadApiHarness, *, same_tenant: bool) -> dict[str, str]:
    """A second user with a live session: another tenant's owner, or a colleague in the same one.

    The identity service has no invite use case yet, so the same-tenant colleague is written through
    the harness repositories directly — the same rows a real invite would create.
    """
    if same_tenant:
        user = User(
            id="colleague-id",
            tenant_id=api.tenant_id,
            email="colleague@example.invalid",
            display_name="Colleague",
            role=Role.MEMBER,
            status=UserStatus.ACTIVE,
            created_at=api.clock.now(),
        )
        identity_users = api.http.app.state.identity_service._users
        identity_users.add(user)
        now = datetime.now(UTC)
        token = "colleague-session-token"
        session = Session(
            id="colleague-session",
            user_id=user.id,
            tenant_id=user.tenant_id,
            created_at=now,
            expires_at=now + timedelta(hours=1),
            revoked_at=None,
            consent_version=CONSENT_VERSION,
            token_hash=session_token_hash(token),
            token=token,
        )
        api.http.app.state.identity_service._sessions.add(session)
        return {"Authorization": f"Bearer {session.token}"}

    http = api.http
    registered = http.post(
        "/api/v1/auth/register",
        json={
            "email": "other@example.invalid",
            "display_name": "Grace",
            "password": DEFAULT_PASSWORD,
            "tenant_slug": "other-tenant",
        },
    )
    assert registered.status_code == 201, registered.text
    session = http.post(
        "/api/v1/auth/login",
        json={"email": "other@example.invalid", "password": DEFAULT_PASSWORD},
    ).cookies.get("rsvp_session")
    assert session
    return {"Authorization": f"Bearer {session}"}


# --------------------------------------------------------------------- happy path


def test_the_full_upload_lifecycle_over_http(api) -> None:
    http, headers = api.http, api.headers
    document_id = _create_document(http, headers)
    started = _start_upload(http, headers, document_id)

    assert started["document_id"] == document_id
    assert started["status"] == "awaiting_parts"
    # Part URLs are pre-issued against the declared size: 512 bytes at 256 per part.
    assert [part["part_number"] for part in started["parts"]] == [1, 2]
    assert all(part["url"] for part in started["parts"])

    upload_id = started["upload_id"]
    key = upload_object_key(api.tenant_id, upload_id)
    storage_upload_id = api.uploads.get(api.tenant_id, upload_id).storage_upload_id
    first = bytes([1]) * PART_SIZE
    second = bytes([2]) * 200
    etags = [
        api.storage.simulate_uploaded_part(
            bucket=BUCKET, key=key, storage_upload_id=storage_upload_id, part_number=number, data=data
        )
        for number, data in ((1, first), (2, second))
    ]

    completed = http.post(
        f"/api/v1/uploads/{upload_id}/complete",
        json={"parts": [{"part_number": 1, "etag": etags[0]}, {"part_number": 2, "etag": etags[1]}]},
        headers=headers,
    )
    assert completed.status_code == 200, completed.text
    payload = first + second
    assert completed.json()["sha256_hex"] == hashlib.sha256(payload).hexdigest()
    assert completed.json()["size_bytes"] == len(payload)

    status = http.get(f"/api/v1/uploads/{upload_id}", headers=headers)
    assert status.status_code == 200
    body = status.json()
    assert body["status"] == "completed"
    assert body["bytes_received"] == len(payload)
    assert body["part_numbers"] == [1, 2]
    # A status response describes state, never capabilities: no presigned URL belongs in it.
    assert "url" not in body and "parts" not in body


def test_part_urls_can_be_reissued_over_http(api) -> None:
    http, headers = api.http, api.headers
    document_id = _create_document(http, headers)
    started = _start_upload(http, headers, document_id)
    reissued = http.post(
        f"/api/v1/uploads/{started['upload_id']}/part-urls",
        json={"part_numbers": [2]},
        headers=headers,
    )
    assert reissued.status_code == 200, reissued.text
    assert [part["part_number"] for part in reissued.json()["parts"]] == [2]
    assert reissued.json()["parts"][0]["url"]


def test_document_creation_rejects_an_unusable_title_as_validation(api) -> None:
    response = api.http.post("/api/v1/documents", json={"title": "   "}, headers=api.headers)
    assert response.status_code == 422
    assert _error_of(response).error.code == "validation_error"


# --------------------------------------------------------------------- abort


def test_abort_removes_the_upload_from_resumption_and_is_repeatable(api) -> None:
    http, headers = api.http, api.headers
    document_id = _create_document(http, headers)
    started = _start_upload(http, headers, document_id)
    upload_id = started["upload_id"]

    assert http.post(f"/api/v1/uploads/{upload_id}/abort", headers=headers).status_code == 204
    assert http.get(f"/api/v1/uploads/{upload_id}", headers=headers).json()["status"] == "aborted"
    # Aborting an already aborted upload is the desired end state, not an error.
    assert http.post(f"/api/v1/uploads/{upload_id}/abort", headers=headers).status_code == 204

    resumed = http.post(f"/api/v1/uploads/{upload_id}/part-urls", json={"part_numbers": [1]}, headers=headers)
    assert resumed.status_code == 409
    assert _error_of(resumed).error.code == "conflict"


def test_aborting_a_completed_upload_is_refused_as_a_conflict(api) -> None:
    http, headers = api.http, api.headers
    document_id = _create_document(http, headers)
    started = _start_upload(http, headers, document_id)
    upload_id = started["upload_id"]
    key = upload_object_key(api.tenant_id, upload_id)
    storage_upload_id = api.uploads.get(api.tenant_id, upload_id).storage_upload_id
    etag = api.storage.simulate_uploaded_part(
        bucket=BUCKET, key=key, storage_upload_id=storage_upload_id, part_number=1, data=b"a" * 512
    )
    assert (
        http.post(
            f"/api/v1/uploads/{upload_id}/complete",
            json={"parts": [{"part_number": 1, "etag": etag}]},
            headers=headers,
        ).status_code
        == 200
    )

    refused = http.post(f"/api/v1/uploads/{upload_id}/abort", headers=headers)
    assert refused.status_code == 409
    assert _error_of(refused).error.code == "conflict"
    # "Abort" must never become a delete of the document's original.
    assert api.storage.head_object(bucket=BUCKET, key=key) is not None


# --------------------------------------------------------------------- authorization denials


def test_a_wrong_tenant_is_the_same_forbidden_as_an_unknown_upload(api) -> None:
    http, headers = api.http, api.headers
    document_id = _create_document(http, headers)
    started = _start_upload(http, headers, document_id)
    stranger = _stranger_session_headers(api, same_tenant=False)

    baseline = http.get("/api/v1/uploads/does-not-exist", headers=stranger)
    assert baseline.status_code == 403
    probes = [
        http.get(f"/api/v1/uploads/{started['upload_id']}", headers=stranger),
        http.post(f"/api/v1/uploads/{started['upload_id']}/abort", headers=stranger),
        http.post(
            f"/api/v1/uploads/{started['upload_id']}/part-urls",
            json={"part_numbers": [1]},
            headers=stranger,
        ),
        http.post(
            f"/api/v1/uploads/{started['upload_id']}/complete",
            json={"parts": [{"part_number": 1, "etag": "etag"}]},
            headers=stranger,
        ),
        http.post(
            f"/api/v1/documents/{document_id}/uploads",
            json={"content_type": "text/plain", "expected_size_bytes": 10},
            headers=stranger,
        ),
    ]
    for probe in probes:
        assert probe.status_code == 403, probe.text
        # A stranger's denial is indistinguishable from a missing resource: same envelope, no reason.
        assert _error_of(probe).error == _error_of(baseline).error


def test_a_wrong_user_in_the_same_tenant_is_the_same_forbidden(api) -> None:
    http = api.http
    document_id = _create_document(http, api.headers)
    started = _start_upload(http, api.headers, document_id)
    colleague = _stranger_session_headers(api, same_tenant=True)

    denied = http.get(f"/api/v1/uploads/{started['upload_id']}", headers=colleague)
    assert denied.status_code == 403
    assert _error_of(denied).error.code == "forbidden"
    # Tenant isolation is not the whole boundary: ownership is per user, not per tenant.
    assert http.post(f"/api/v1/uploads/{started['upload_id']}/abort", headers=colleague).status_code == 403


def test_an_unauthenticated_request_is_rejected_before_any_resource_lookup(api) -> None:
    response = api.http.post("/api/v1/documents", json={"title": "Chapter 1"})
    assert response.status_code == 401
    assert _error_of(response).error.code == "unauthenticated"


# --------------------------------------------------------------------- expiry and quota


def test_an_expired_upload_is_a_gone_response_and_is_marked_expired(api) -> None:
    http, headers = api.http, api.headers
    document_id = _create_document(http, headers)
    started = _start_upload(http, headers, document_id)
    api.clock.advance(TTL_PLUS_ONE)

    # The first use after the deadline reports the expiry itself, as 410 Gone...
    reissued = http.post(
        f"/api/v1/uploads/{started['upload_id']}/part-urls", json={"part_numbers": [1]}, headers=headers
    )
    assert reissued.status_code == 410
    assert _error_of(reissued).error.code == "gone"
    assert http.get(f"/api/v1/uploads/{started['upload_id']}", headers=headers).json()["status"] == "expired"

    # ...and every use after that sees the expired state, as a conflict.
    completed = http.post(
        f"/api/v1/uploads/{started['upload_id']}/complete",
        json={"parts": [{"part_number": 1, "etag": "etag"}]},
        headers=headers,
    )
    assert completed.status_code == 409
    assert _error_of(completed).error.code == "conflict"


def test_a_declared_size_over_quota_is_payload_too_large(api) -> None:
    http, headers = api.http, api.headers
    document_id = _create_document(http, headers)
    response = http.post(
        f"/api/v1/documents/{document_id}/uploads",
        json={"content_type": "application/pdf", "expected_size_bytes": MAX_BYTES + 1},
        headers=headers,
    )
    assert response.status_code == 413
    assert _error_of(response).error.code == "payload_too_large"


def test_an_over_quota_content_type_or_size_is_validation_or_quota(api) -> None:
    http, headers = api.http, api.headers
    document_id = _create_document(http, headers)
    not_a_media_type = http.post(
        f"/api/v1/documents/{document_id}/uploads",
        json={"content_type": "not a media type", "expected_size_bytes": 10},
        headers=headers,
    )
    assert not_a_media_type.status_code == 422
    assert _error_of(not_a_media_type).error.code == "validation_error"


# --------------------------------------------------------------------- CSRF


def test_a_cookie_authenticated_write_without_the_csrf_token_is_rejected(api) -> None:
    http = api.http
    http.post("/api/v1/auth/login", json={"email": "owner@example.invalid", "password": DEFAULT_PASSWORD})
    response = http.post("/api/v1/documents", json={"title": "Chapter 1"})
    assert response.status_code == 403
    assert _error_of(response).error.code == "forbidden"
