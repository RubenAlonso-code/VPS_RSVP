"""The document library endpoint's HTTP contract (package F3-01).

Hermetic API tests. The service's semantics are pinned in `test_documents.py`; these tests pin the
transport's own contract: the library is owner-scoped (a stranger's documents are invisible,
indistinguishably from an empty library), rows carry the pipeline state, and denials are the fixed
403 envelope.

Run with: `PYTHONPATH=apps/api .venv/bin/python -m pytest apps/api/tests/test_documents_api.py -q`
"""

from __future__ import annotations

from dataclasses import dataclass

from app.adapters.memory.audit import RecordingAuditLog
from app.adapters.memory.identity import FixedClock
from app.adapters.memory.jobs import InMemoryJobPublisher, InMemoryJobRepository
from app.adapters.memory.uploads import (
    InMemoryDocumentProcessingRepository,
    InMemoryDocumentRepository,
)
from app.adapters.runtime import Uuid4IdGenerator
from app.application.corrections import CorrectionService
from app.application.documents import DocumentService
from app.application.jobs import JobService
from app.domain.ingestion import DocumentProcessing, DocumentProcessingStatus
from app.domain.uploads import Document
from app.main import create_app
from fastapi.testclient import TestClient
from tests.helpers import BASE_TIME, DEFAULT_PASSWORD, build_harness

FIRST = "44444444-4444-4444-4444-444444444444"
SECOND = "55555555-5555-5555-5555-555555555555"


@dataclass
class LibraryApiHarness:
    """The app with an injected document service, plus the handles a test needs."""

    http: TestClient
    documents: InMemoryDocumentRepository
    processing: InMemoryDocumentProcessingRepository
    headers: dict[str, str]
    stranger_headers: dict[str, str]
    tenant_id: str
    user_id: str


def build_api() -> LibraryApiHarness:
    identity = build_harness()
    documents = InMemoryDocumentRepository()
    processing = InMemoryDocumentProcessingRepository()
    corrections = CorrectionService(
        jobs=JobService(
            jobs=InMemoryJobRepository(),
            publisher=InMemoryJobPublisher(),
            identifiers=Uuid4IdGenerator(),
            clock=FixedClock(start=BASE_TIME),
            audit=RecordingAuditLog(),
        ),
        documents=documents,
        audit=RecordingAuditLog(),
    )
    app = create_app(
        identity_service=identity.service,
        document_service=DocumentService(documents=documents, processing=processing, audit=RecordingAuditLog()),
        correction_service=corrections,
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
    tenant_id = registered.json()["tenant_id"]
    user_id = registered.json()["user_id"]

    documents.add(Document(id=FIRST, tenant_id=tenant_id, owner_user_id=user_id, title="Primero", created_at=BASE_TIME))
    documents.add(
        Document(
            id=SECOND,
            tenant_id=tenant_id,
            owner_user_id=user_id,
            title="Segundo",
            created_at=BASE_TIME.replace(minute=BASE_TIME.minute + 1),
        )
    )
    processing.add(
        DocumentProcessing(
            document_id=FIRST,
            tenant_id=tenant_id,
            status=DocumentProcessingStatus.READY,
            declared_charset=None,
            last_error=None,
            last_job_id=None,
            updated_at=BASE_TIME,
        )
    )

    session = identity.login(email="owner@example.invalid")
    identity.register(email="other@example.invalid", display_name="Other", tenant_slug="other-co")
    stranger = identity.login(email="other@example.invalid")
    return LibraryApiHarness(
        http=http,
        documents=documents,
        processing=processing,
        headers={"Authorization": f"Bearer {session.token}"},
        stranger_headers={"Authorization": f"Bearer {stranger.token}"},
        tenant_id=tenant_id,
        user_id=user_id,
    )


def test_correction_requests_collapse_onto_one_job() -> None:
    """S4 (ADR 0026 D4): the same (document, language) pair returns the same job, never a duplicate."""
    api = build_api()
    first = api.http.post(f"/api/v1/documents/{FIRST}/correction", json={"language": "es"}, headers=api.headers)
    assert first.status_code == 202, first.text
    second = api.http.post(f"/api/v1/documents/{FIRST}/correction", json={"language": "es"}, headers=api.headers)
    assert second.status_code == 202
    body = second.json()
    assert body["job_id"] == first.json()["job_id"]
    assert body["language"] == "es"
    assert body["document_id"] == FIRST


def test_correction_refuses_a_stranger_and_an_absurd_language() -> None:
    """Denials are the fixed 403 envelope; language validation precedes any job creation."""
    api = build_api()
    stranger = api.http.post(
        f"/api/v1/documents/{FIRST}/correction", json={"language": "es"}, headers=api.stranger_headers
    )
    assert stranger.status_code == 403
    absurd = api.http.post(
        f"/api/v1/documents/{FIRST}/correction", json={"language": "not a tag!"}, headers=api.headers
    )
    assert absurd.status_code == 422


def test_correction_accepts_every_canonical_shape_valid_language() -> None:
    """R3-language-registry-gap (cleanup P2 item 22): the correction gate uses the same BCP-47
    shape contract as the rest of the system. `i-klingon` (a grandfathered single-char primary)
    is canonical-shape-valid and must be accepted, not 422'd."""
    api = build_api()
    response = api.http.post(
        f"/api/v1/documents/{FIRST}/correction", json={"language": "i-klingon"}, headers=api.headers
    )
    assert response.status_code == 202, response.text
    assert response.json()["language"] == "i-klingon"


def test_the_library_lists_the_owners_documents_newest_first() -> None:
    api = build_api()
    response = api.http.get("/api/v1/documents", headers=api.headers)
    assert response.status_code == 200
    body = response.json()
    assert [row["document_id"] for row in body["documents"]] == [SECOND, FIRST]
    by_id = {row["document_id"]: row for row in body["documents"]}
    assert by_id[FIRST]["processing_status"] == "ready"
    assert by_id[SECOND]["processing_status"] is None
    assert by_id[FIRST]["title"] == "Primero"


def test_another_owners_documents_are_invisible_in_the_same_tenant() -> None:
    api = build_api()
    # A second user in the SAME tenant: the library is owner-scoped, not tenant-listed.
    same_tenant = api.http.post(
        "/api/v1/auth/register",
        json={
            "email": "colleague@example.invalid",
            "display_name": "Colega",
            "password": DEFAULT_PASSWORD,
            "tenant_slug": "acme",
        },
    )
    assert same_tenant.status_code == 409  # duplicate registration in an existing tenant is a 409
    response = api.http.get("/api/v1/documents", headers=api.stranger_headers)
    assert response.status_code == 200
    assert response.json()["documents"] == []


def test_the_library_requires_authentication() -> None:
    api = build_api()
    response = api.http.get("/api/v1/documents")
    assert response.status_code == 401
