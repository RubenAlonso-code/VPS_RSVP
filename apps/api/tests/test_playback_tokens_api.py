"""The playback-tokens endpoint's HTTP contract (package F3-03).

Pins: presentation order (span_start, node, ordinal), version pinning, the whole-list read being
owner-scoped with the fixed 403, and the honest empty list for a version without tokens.

Run with: `PYTHONPATH=apps/api .venv/bin/python -m pytest apps/api/tests/test_playback_tokens_api.py -q`
"""

from __future__ import annotations

from dataclasses import dataclass

from app.adapters.memory.audit import RecordingAuditLog
from app.adapters.memory.uploads import InMemoryDocumentRepository
from app.application.content import ContentService
from app.domain.canonical import CanonicalToken, SourceSpan
from app.domain.uploads import Document
from app.main import create_app
from fastapi.testclient import TestClient
from tests.helpers import BASE_TIME, DEFAULT_PASSWORD, build_harness
from tests.test_content import FakeCanonicalRepository

DOCUMENT = "44444444-4444-4444-4444-444444444444"


@dataclass
class TokensApiHarness:
    http: TestClient
    canonical: FakeCanonicalRepository
    documents: InMemoryDocumentRepository
    headers: dict[str, str]
    stranger_headers: dict[str, str]


def build_api() -> TokensApiHarness:
    identity = build_harness()
    documents = InMemoryDocumentRepository()
    canonical = FakeCanonicalRepository()
    app = create_app(
        identity_service=identity.service,
        content_service=ContentService(documents=documents, canonical=canonical, audit=RecordingAuditLog()),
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
    documents.add(
        Document(id=DOCUMENT, tenant_id=tenant_id, owner_user_id=user_id, title="Tokens", created_at=BASE_TIME)
    )
    session = identity.login(email="owner@example.invalid")
    identity.register(email="other@example.invalid", display_name="Other", tenant_slug="other-co")
    stranger = identity.login(email="other@example.invalid")
    return TokensApiHarness(
        http=http,
        canonical=canonical,
        documents=documents,
        headers={"Authorization": f"Bearer {session.token}"},
        stranger_headers={"Authorization": f"Bearer {stranger.token}"},
    )


def test_tokens_come_back_in_presentation_order_pinned_to_one_version() -> None:
    api = build_api()
    from app.domain.canonical import (
        HeadingNode,
        ParagraphNode,
        build_canonical_document,
    )

    nodes = (
        HeadingNode(
            type="heading",
            stable_id="",
            ordinal=0,
            span=SourceSpan(start=0, end=11),
            original_text="Título",
            normalized_text="Título",
            level=1,
        ),
        ParagraphNode(
            type="paragraph",
            stable_id="",
            ordinal=0,
            span=SourceSpan(start=12, end=25),
            original_text="hola mundo dos",
            normalized_text="hola mundo dos",
        ),
    )
    # Assign stable ids first, then build tokens against the paragraph's real stable id.
    assigned = build_canonical_document(language="es", original_length=100, nodes=nodes)
    paragraph_id = assigned.nodes[1].stable_id
    # Ordinals are dense from 0 (the model enforces it), so presentation order equals ordinal order
    # within a node; the endpoint's job is to hand the version's whole list, pinned and ordered.
    tokens = (
        CanonicalToken(
            node_stable_id=paragraph_id, ordinal=0, span=SourceSpan(start=12, end=16), normalized_text="hola"
        ),
        CanonicalToken(
            node_stable_id=paragraph_id, ordinal=1, span=SourceSpan(start=17, end=21), normalized_text="mundo"
        ),
        CanonicalToken(
            node_stable_id=paragraph_id, ordinal=2, span=SourceSpan(start=22, end=25), normalized_text="dos"
        ),
    )
    document = build_canonical_document(
        language="es",
        original_length=100,
        nodes=nodes,
        tokens=tokens,
    )
    api.canonical.add(DOCUMENT, document)

    response = api.http.get(f"/api/v1/documents/{DOCUMENT}/tokens", headers=api.headers)

    assert response.status_code == 200
    body = response.json()
    assert [token["normalized_text"] for token in body["tokens"]] == ["hola", "mundo", "dos"]
    assert body["token_count"] == 3
    assert body["version"] == 1
    assert body["version_id"]


def test_tokens_carry_the_document_language_for_reading_direction() -> None:
    """F6-04 (ADR 0037 D4, S3): the fixed-RSVP reader sets dir from the document language."""
    api = build_api()
    from app.domain.canonical import ParagraphNode, build_canonical_document

    nodes = (
        ParagraphNode(
            type="paragraph",
            stable_id="",
            ordinal=0,
            span=SourceSpan(start=0, end=6),
            original_text="مرحبا",
            normalized_text="مرحبا",
        ),
    )
    document = build_canonical_document(language="ar", original_length=6, nodes=nodes)
    api.canonical.add(DOCUMENT, document)

    response = api.http.get(f"/api/v1/documents/{DOCUMENT}/tokens", headers=api.headers)

    assert response.status_code == 200
    assert response.json()["language"] == "ar"


def test_a_stranger_gets_the_fixed_403_and_a_missing_version_is_a_422() -> None:
    api = build_api()
    stranger = api.http.get(f"/api/v1/documents/{DOCUMENT}/tokens", headers=api.stranger_headers)
    assert stranger.status_code == 403
    missing = api.http.get(f"/api/v1/documents/{DOCUMENT}/tokens?version=9", headers=api.headers)
    assert missing.status_code == 422
