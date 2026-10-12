"""In-memory repositories for documents, uploads, and object references.

Same contract as the identity in-memory adapters: not a production store, duplicate identifiers raise
`ValueError` rather than being silently overwritten, and lookups are tenant-scoped so a test cannot
accidentally pass through the isolation boundary.
"""

from __future__ import annotations

from datetime import datetime

from app.domain.ingestion import DocumentProcessing
from app.domain.uploads import Document, ObjectReference, Upload, UploadStatus

# The only statuses `list_expired` may return: a completed, aborted, or expired upload needs no cleanup.
_EXPIRABLE_STATUSES = (UploadStatus.PENDING, UploadStatus.AWAITING_PARTS)


class InMemoryDocumentRepository:
    """Documents by tenant-scoped identifier."""

    def __init__(self) -> None:
        self._by_id: dict[tuple[str, str], Document] = {}

    def add(self, document: Document) -> None:
        key = (document.tenant_id, document.id)
        if key in self._by_id:
            raise ValueError(f"document {document.id} already exists")
        self._by_id[key] = document

    def get(self, tenant_id: str, document_id: str) -> Document | None:
        return self._by_id.get((tenant_id, document_id))


class InMemoryUploadRepository:
    """Uploads by tenant-scoped identifier, plus the expiry scan the cleanup job uses."""

    def __init__(self) -> None:
        self._by_id: dict[tuple[str, str], Upload] = {}

    def add(self, upload: Upload) -> None:
        key = (upload.tenant_id, upload.id)
        if key in self._by_id:
            raise ValueError(f"upload {upload.id} already exists")
        self._by_id[key] = upload

    def get(self, tenant_id: str, upload_id: str) -> Upload | None:
        return self._by_id.get((tenant_id, upload_id))

    def save(self, upload: Upload) -> None:
        key = (upload.tenant_id, upload.id)
        if key not in self._by_id:
            raise ValueError(f"upload {upload.id} does not exist")
        self._by_id[key] = upload

    def list_expired(self, *, before: datetime, limit: int) -> list[Upload]:
        expired = [
            upload
            for upload in self._by_id.values()
            if upload.status in _EXPIRABLE_STATUSES and upload.is_expired_at(before)
        ]
        expired.sort(key=lambda upload: (upload.expires_at, upload.id))
        return expired[:limit]


class InMemoryObjectReferenceRepository:
    """Object references by tenant-scoped identifier and by (bucket, key)."""

    def __init__(self) -> None:
        self._by_id: dict[tuple[str, str], ObjectReference] = {}
        self._by_key: dict[tuple[str, str, str], str] = {}

    def add(self, reference: ObjectReference) -> None:
        key = (reference.tenant_id, reference.id)
        bucket_key = (reference.tenant_id, reference.bucket, reference.key)
        if key in self._by_id:
            raise ValueError(f"object reference {reference.id} already exists")
        if bucket_key in self._by_key:
            raise ValueError(f"object reference for {reference.bucket}/{reference.key} already exists")
        self._by_id[key] = reference
        self._by_key[bucket_key] = reference.id

    def get(self, tenant_id: str, reference_id: str) -> ObjectReference | None:
        return self._by_id.get((tenant_id, reference_id))

    def find_by_key(self, tenant_id: str, bucket: str, key: str) -> ObjectReference | None:
        reference_id = self._by_key.get((tenant_id, bucket, key))
        return self._by_id.get((tenant_id, reference_id)) if reference_id is not None else None

    def find_latest_for_document(self, tenant_id: str, document_id: str) -> ObjectReference | None:
        candidates = [
            reference
            for reference in self._by_id.values()
            if reference.tenant_id == tenant_id and reference.document_id == document_id
        ]
        if not candidates:
            return None
        return max(candidates, key=lambda reference: (reference.created_at, reference.id))


class InMemoryDocumentProcessingRepository:
    """The document processing state machine in memory, one row per document."""

    def __init__(self) -> None:
        self._by_document: dict[tuple[str, str], DocumentProcessing] = {}

    def add(self, processing: DocumentProcessing) -> None:
        key = (processing.tenant_id, processing.document_id)
        if key in self._by_document:
            raise ValueError(f"document processing row for {processing.document_id} already exists")
        self._by_document[key] = processing

    def get(self, tenant_id: str, document_id: str) -> DocumentProcessing | None:
        return self._by_document.get((tenant_id, document_id))

    def save(self, processing: DocumentProcessing) -> None:
        key = (processing.tenant_id, processing.document_id)
        if key not in self._by_document:
            raise ValueError(f"document processing row for {processing.document_id} does not exist")
        self._by_document[key] = processing
