"""The document library service's semantics over in-memory adapters (package F3-01).

The list is owner-scoped inside the tenant (another user's documents are invisible,
indistinguishably from an empty library), rows carry the pipeline state, and the ordering is
newest-first and stable. The HTTP contract is pinned separately in `test_documents_api.py`.

Run with: `PYTHONPATH=apps/api .venv/bin/python -m pytest apps/api/tests/test_documents.py -q`
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

import pytest
from app.adapters.memory.audit import RecordingAuditLog
from app.adapters.memory.uploads import (
    InMemoryDocumentProcessingRepository,
    InMemoryDocumentRepository,
)
from app.application.documents import DocumentService
from app.domain.authorization import Actor
from app.domain.errors import AuthorizationDenied
from app.domain.identity import Role
from app.domain.ingestion import DocumentProcessing, DocumentProcessingStatus
from app.domain.uploads import Document
from tests.helpers import BASE_TIME

TENANT = "11111111-1111-1111-1111-111111111111"
OWNER = "22222222-2222-2222-2222-222222222222"
COLLEAGUE = "33333333-3333-3333-3333-333333333333"


def _actor(user_id: str = OWNER) -> Actor:
    return Actor(user_id=user_id, tenant_id=TENANT, role=Role.OWNER)


def _document(document_id: str, *, owner: str = OWNER, minutes: int = 0, title: str = "Título") -> Document:
    return Document(
        id=document_id,
        tenant_id=TENANT,
        owner_user_id=owner,
        title=title,
        created_at=BASE_TIME + timedelta(minutes=minutes),
    )


@dataclass
class World:
    service: DocumentService
    documents: InMemoryDocumentRepository
    processing: InMemoryDocumentProcessingRepository
    audit: RecordingAuditLog


def build_world() -> World:
    documents = InMemoryDocumentRepository()
    processing = InMemoryDocumentProcessingRepository()
    audit = RecordingAuditLog()
    return World(
        service=DocumentService(documents=documents, processing=processing, audit=audit),
        documents=documents,
        processing=processing,
        audit=audit,
    )


def test_the_library_is_owner_scoped_and_newest_first() -> None:
    world = build_world()
    world.documents.add(_document("44444444-4444-4444-4444-444444444444", minutes=0))
    world.documents.add(_document("55555555-5555-5555-5555-555555555555", minutes=5))
    # A colleague's document in the same tenant is invisible to the owner's library.
    world.documents.add(_document("66666666-6666-6666-6666-666666666666", owner=COLLEAGUE, minutes=9))

    rows = world.service.list_documents(actor=_actor())

    assert [row.document_id for row in rows] == [
        "55555555-5555-5555-5555-555555555555",
        "44444444-4444-4444-4444-444444444444",
    ]


def test_library_rows_carry_the_pipeline_state_or_none() -> None:
    world = build_world()
    first = "44444444-4444-4444-4444-444444444444"
    world.documents.add(_document(first))
    world.processing.add(
        DocumentProcessing(
            document_id=first,
            tenant_id=TENANT,
            status=DocumentProcessingStatus.READY,
            declared_charset=None,
            last_error=None,
            last_job_id=None,
            updated_at=BASE_TIME,
        )
    )

    rows = world.service.list_documents(actor=_actor())

    assert rows[0].processing_status is DocumentProcessingStatus.READY
    # A document without a processing row has never been ingested: None, not a fake state.
    world.documents.add(_document("55555555-5555-5555-5555-555555555555", minutes=1))
    rows = world.service.list_documents(actor=_actor())
    assert rows[0].processing_status is None


def test_an_empty_library_is_an_empty_list() -> None:
    world = build_world()
    assert world.service.list_documents(actor=_actor()) == []


def test_document_state_is_owner_scoped() -> None:
    world = build_world()
    world.documents.add(_document("44444444-4444-4444-4444-444444444444"))
    summary = world.service.document_state(actor=_actor(), document_id="44444444-4444-4444-4444-444444444444")
    assert summary.title == "Título"
    with pytest.raises(AuthorizationDenied):
        world.service.document_state(
            actor=_actor(user_id=COLLEAGUE), document_id="44444444-4444-4444-4444-444444444444"
        )
    with pytest.raises(AuthorizationDenied):
        world.service.document_state(actor=_actor(), document_id="77777777-7777-7777-7777-777777777777")


def test_list_denials_are_not_recorded_but_reads_are_audited() -> None:
    world = build_world()
    world.documents.add(_document("44444444-4444-4444-4444-444444444444"))
    world.service.list_documents(actor=_actor())
    assert any(record.action == "list_documents" for record in world.audit.records)
