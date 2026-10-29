"""The content endpoints' HTTP contract over an injected content service (package F2-04).

Hermetic API tests. The service's semantics are pinned in `test_content.py`; these tests pin the
transport's own contract, which is the part a client actually sees:

- every content response carries `ETag: "<version_id>"` — the strong validator of an immutable
  version,
- `If-None-Match` hits are 304; `If-Match` misses are 412 — the plan's "a stale mutable request
  fails predictably",
- pagination follows the opaque cursor; a malformed or foreign cursor is a 422, never a restart,
- the export is `text/markdown` with a content-disposition-safe attachment filename,
- denials are the fixed 403 envelope; no internal object key appears anywhere.

Run with: `PYTHONPATH=apps/api .venv/bin/python -m pytest apps/api/tests/test_content_api.py -q`
"""

from __future__ import annotations

import hashlib
import urllib.parse
import uuid
from dataclasses import dataclass

import pytest
from app.adapters.memory.audit import RecordingAuditLog
from app.adapters.memory.storage import InMemoryObjectStorage
from app.adapters.memory.uploads import InMemoryDocumentRepository, InMemoryObjectReferenceRepository
from app.application.content import ContentService
from app.domain.canonical import (
    ParagraphNode,
    SourceSpan,
    build_canonical_document,
)
from app.domain.uploads import Document, ObjectReference
from app.main import create_app
from app.settings.config import get_settings
from fastapi.testclient import TestClient
from tests.helpers import BASE_TIME, DEFAULT_PASSWORD, build_harness
from tests.test_content import FakeCanonicalRepository

DOCUMENT = "44444444-4444-4444-4444-444444444444"
PAGE_SIZE = 3
NODE_COUNT = 8
BUCKET = "rsvp-private"
KEY = "previews/unit-original.txt"


@dataclass
class ContentApiHarness:
    """The app with an injected content service, plus the handles a test needs."""

    http: TestClient
    service: ContentService
    documents: InMemoryDocumentRepository
    canonical: FakeCanonicalRepository
    headers: dict[str, str]
    stranger_headers: dict[str, str]


def _preview_original(nodes: tuple[ParagraphNode, ...]) -> bytes:
    """An original whose bytes carry each node's text at the exact offset its span points at."""
    original = bytearray(b"\\x00" * 10_000)
    for node in nodes:
        start, end = node.span.start, node.span.end
        original[start:end] = node.original_text.encode("utf-8")
    return bytes(original)


def build_api() -> ContentApiHarness:
    identity = build_harness()
    documents = InMemoryDocumentRepository()
    canonical = FakeCanonicalRepository()
    # Source-preview ports (ADR 0026 D3): created empty here and seeded below, once the tenant id
    # exists — the in-memory repositories are live objects, so later seeds are visible to the app.
    references = InMemoryObjectReferenceRepository()
    storage = InMemoryObjectStorage()
    app = create_app(
        identity_service=identity.service,
        content_service=ContentService(
            documents=documents,
            canonical=canonical,
            audit=RecordingAuditLog(),
            object_references=references,
            storage=storage,
            bucket=BUCKET,
        ),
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

    document = Document(
        id=DOCUMENT,
        tenant_id=tenant_id,
        owner_user_id=user_id,
        title="Informe <Especial>",
        created_at=BASE_TIME,
    )
    nodes = tuple(
        ParagraphNode(
            type="paragraph",
            stable_id="",
            ordinal=ordinal,
            # The span wraps exactly the original bytes (F4-06 D3): preview slices by span, so the
            # fixture keeps the original_text == original[span] invariant the pipeline guarantees.
            span=SourceSpan(start=ordinal * 100, end=ordinal * 100 + len(f"párrafo {ordinal}".encode())),
            original_text=f"párrafo {ordinal}",
            normalized_text=f"párrafo {ordinal}",
        )
        for ordinal in range(NODE_COUNT)
    )
    documents.add(document)
    canonical.add(DOCUMENT, build_canonical_document(language="es", original_length=10_000, nodes=nodes))

    # Source-preview seeding: the stored original the node spans point into, plus the object
    # reference the preview streams from. The tenant id is known only after registration.
    original = _preview_original(nodes)
    storage.put_object(bucket=BUCKET, key=KEY, data=original, content_type="text/plain")
    references.add(
        ObjectReference(
            id=str(uuid.uuid4()),
            tenant_id=tenant_id,
            bucket=BUCKET,
            key=KEY,
            size_bytes=len(original),
            content_type="text/plain",
            sha256_hex=hashlib.sha256(original).hexdigest(),
            upload_id=str(uuid.uuid4()),
            document_id=DOCUMENT,
            created_at=BASE_TIME,
        )
    )

    session = identity.login(email="owner@example.invalid")
    # A second user in another tenant: the fixed-403 test uses their session.
    identity.register(email="other@example.invalid", display_name="Other", tenant_slug="other-co")
    stranger = identity.login(email="other@example.invalid")
    return ContentApiHarness(
        http=http,
        service=ContentService(
            documents=documents,
            canonical=canonical,
            audit=RecordingAuditLog(),
            object_references=references,
            storage=storage,
            bucket=BUCKET,
        ),
        documents=documents,
        canonical=canonical,
        headers={"Authorization": f"Bearer {session.token}"},
        stranger_headers={"Authorization": f"Bearer {stranger.token}"},
    )


@pytest.fixture()
def api():
    return build_api()


def test_preview_returns_the_original_slice_for_a_node(api: ContentApiHarness) -> None:
    """S3 (ADR 0026 D3): the preview endpoint streams the node's exact original bytes."""
    record = api.canonical.get_version(DOCUMENT, 1)
    assert record is not None
    node = record.document.nodes[0]
    response = api.http.get(
        f"/api/v1/documents/{DOCUMENT}/nodes/{node.stable_id}/preview",
        params={"version_id": record.id},
        headers=api.headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["text"] == node.original_text
    assert body["span"] == {"start": node.span.start, "end": node.span.end}


def test_preview_refuses_a_stranger_and_an_unknown_node(api: ContentApiHarness) -> None:
    """The preview denies strangers with the fixed 403 envelope; unknown nodes fail loudly."""
    record = api.canonical.get_version(DOCUMENT, 1)
    assert record is not None
    stranger = api.http.get(
        f"/api/v1/documents/{DOCUMENT}/nodes/whatever/preview",
        params={"version_id": record.id},
        headers=api.stranger_headers,
    )
    assert stranger.status_code == 403
    missing = api.http.get(
        f"/api/v1/documents/{DOCUMENT}/nodes/no-such-node/preview",
        params={"version_id": record.id},
        headers=api.headers,
    )
    assert missing.status_code == 422


def test_content_page_carries_etag_and_paginates_by_cursor(api: ContentApiHarness) -> None:
    response = api.http.get(f"/api/v1/documents/{DOCUMENT}/content?limit={PAGE_SIZE}", headers=api.headers)
    assert response.status_code == 200, response.text
    body = response.json()
    etag = response.headers["ETag"]
    assert etag.startswith('"') and etag.endswith('"')
    assert body["version"] == 1 and body["has_more"] is True
    assert [node["ordinal"] for node in body["nodes"]] == [0, 1, 2]

    follow = api.http.get(
        f"/api/v1/documents/{DOCUMENT}/content",
        params={"limit": PAGE_SIZE, "cursor": body["next_cursor"]},
        headers=api.headers,
    )
    assert follow.status_code == 200
    assert [node["ordinal"] for node in follow.json()["nodes"]] == [3, 4, 5]
    # The ETag is stable across the whole traversal: same version, same validator.
    assert follow.headers["ETag"] == etag


def test_if_none_match_hits_304_and_if_match_miss_is_412(api: ContentApiHarness) -> None:
    first = api.http.get(f"/api/v1/documents/{DOCUMENT}/content", headers=api.headers)
    etag = first.headers["ETag"]

    revalidated = api.http.get(f"/api/v1/documents/{DOCUMENT}/content", headers={**api.headers, "If-None-Match": etag})
    assert revalidated.status_code == 304
    assert revalidated.headers["ETag"] == etag

    stale = api.http.get(f"/api/v1/documents/{DOCUMENT}/content", headers={**api.headers, "If-Match": '"deadbeef"'})
    assert stale.status_code == 412

    fresh = api.http.get(f"/api/v1/documents/{DOCUMENT}/content", headers={**api.headers, "If-Match": etag})
    assert fresh.status_code == 200


def test_etag_reflects_the_pinned_version_not_the_latest_moment(api: ContentApiHarness) -> None:
    first = api.http.get(f"/api/v1/documents/{DOCUMENT}/content", headers=api.headers)
    etag = first.headers["ETag"]
    # A new version lands; the client's cursor traversal and its If-Match keep reading version 1.
    nodes = (
        ParagraphNode(
            type="paragraph",
            stable_id="",
            ordinal=0,
            span=SourceSpan(start=0, end=9),
            original_text="nueva",
            normalized_text="nueva",
        ),
    )
    api.canonical.add(DOCUMENT, build_canonical_document(language="es", original_length=100, nodes=nodes))
    later = api.http.get(f"/api/v1/documents/{DOCUMENT}/content", headers=api.headers)
    assert later.headers["ETag"] != etag
    # But the pinned request with If-Match on version 1 still serves version 1 content: immutable.
    pinned = api.http.get(f"/api/v1/documents/{DOCUMENT}/content?version=1", headers={**api.headers, "If-Match": etag})
    assert pinned.status_code == 200
    assert pinned.headers["ETag"] == etag
    assert pinned.json()["version"] == 1


def test_malformed_cursor_is_422_not_a_restart(api: ContentApiHarness) -> None:
    response = api.http.get(f"/api/v1/documents/{DOCUMENT}/content", params={"cursor": "garbage"}, headers=api.headers)
    assert response.status_code == 422
    assert "cursor" in response.json()["error"]["message"].lower()


def test_token_range_endpoint_serves_dense_ordinals_and_refuses_missing_nodes(api: ContentApiHarness) -> None:
    page = api.http.get(f"/api/v1/documents/{DOCUMENT}/content?limit=1", headers=api.headers).json()
    node_id = page["nodes"][0]["stable_id"]
    # These fixture paragraphs carry no tokens: an honest empty range for a real node.
    response = api.http.get(
        f"/api/v1/documents/{DOCUMENT}/content/tokens",
        params={"node_stable_id": node_id, "first_ordinal": 0, "last_ordinal": 9},
        headers=api.headers,
    )
    assert response.status_code == 200
    assert response.json()["tokens"] == []

    missing = api.http.get(
        f"/api/v1/documents/{DOCUMENT}/content/tokens",
        params={"node_stable_id": "f" * 64, "first_ordinal": 0, "last_ordinal": 9},
        headers=api.headers,
    )
    assert missing.status_code == 422


def test_playback_tokens_expose_the_active_model_policy(api: ContentApiHarness) -> None:
    # S6: the reader hides its support note when the pilot runs MODEL_MODE=disabled — the API,
    # not the web, is the single source of truth for the policy.
    response = api.http.get(f"/api/v1/documents/{DOCUMENT}/tokens", headers=api.headers)
    assert response.status_code == 200
    assert response.json()["model_mode"] == get_settings().model_mode


def test_export_is_markdown_attachment_with_safe_filename(api: ContentApiHarness) -> None:
    response = api.http.get(f"/api/v1/documents/{DOCUMENT}/export", headers=api.headers)
    assert response.status_code == 200
    assert response.headers["Content-Type"].startswith("text/markdown")
    disposition = response.headers["Content-Disposition"]
    assert disposition.startswith("attachment; filename=")
    assert "<" not in disposition.split(";")[0]
    # The sanitized filename (markup-significant characters removed) is quoted in both parameters.
    quoted = urllib.parse.quote("Informe Especial.md", safe=" .")
    assert f"filename*=UTF-8''{quoted}" in disposition
    assert response.text.startswith("# Informe &lt;Especial&gt;")

    etag = response.headers["ETag"]
    revalidated = api.http.get(f"/api/v1/documents/{DOCUMENT}/export", headers={**api.headers, "If-None-Match": etag})
    assert revalidated.status_code == 304


def test_denials_are_the_fixed_403_envelope(api: ContentApiHarness) -> None:
    # A second user's session (other tenant): the denial is non-enumerable and audited.
    response = api.http.get(f"/api/v1/documents/{DOCUMENT}/content", headers=api.stranger_headers)
    assert response.status_code == 403
    # The fixed envelope detail, not the ownership reason: existence is not enumerable.
    assert response.json()["error"]["code"] == "forbidden"
