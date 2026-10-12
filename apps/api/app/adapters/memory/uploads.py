"""In-memory repositories for documents, uploads, and object references.

Same contract as the identity in-memory adapters: not a production store, duplicate identifiers raise
`ValueError` rather than being silently overwritten, and lookups are tenant-scoped so a test cannot
accidentally pass through the isolation boundary.
"""

from __future__ import annotations

from datetime import datetime

from app.domain.deletion import DocumentDeletion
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

    def delete(self, tenant_id: str, document_id: str) -> None:
        """Remove the document row; already-gone documents are a no-op (the sweep's idempotence)."""
        self._by_id.pop((tenant_id, document_id), None)

    def list_for_owner(self, tenant_id: str, owner_user_id: str) -> list[Document]:
        """Every document the owner has in the tenant, newest first (F3-01 library)."""
        mine = [d for (tid, _), d in self._by_id.items() if tid == tenant_id and d.owner_user_id == owner_user_id]
        return sorted(mine, key=lambda d: (d.created_at, d.id), reverse=True)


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

    def delete_for_document(self, tenant_id: str, document_id: str) -> int:
        """Delete every upload row of a document in the tenant; return how many were removed."""
        ids = [
            upload_id
            for (tenant, upload_id), upload in self._by_id.items()
            if tenant == tenant_id and upload.document_id == document_id
        ]
        for upload_id in ids:
            del self._by_id[(tenant_id, upload_id)]
        return len(ids)


class InMemoryObjectReferenceRepository:
    """Object references by tenant-scoped identifier and by (bucket, key).

    Since package F2-05 one stored object may back several references (dedup reference counting),
    so `(bucket, key)` is a lookup index, not a uniqueness constraint: `add` refuses only repeated
    ids.
    """

    def __init__(self) -> None:
        self._by_id: dict[tuple[str, str], ObjectReference] = {}
        self._by_key: dict[tuple[str, str, str], set[str]] = {}

    def add(self, reference: ObjectReference) -> None:
        key = (reference.tenant_id, reference.id)
        if key in self._by_id:
            raise ValueError(f"object reference {reference.id} already exists")
        self._by_id[key] = reference
        self._by_key.setdefault((reference.tenant_id, reference.bucket, reference.key), set()).add(reference.id)

    def get(self, tenant_id: str, reference_id: str) -> ObjectReference | None:
        return self._by_id.get((tenant_id, reference_id))

    def find_by_key(self, tenant_id: str, bucket: str, key: str) -> ObjectReference | None:
        ids = self._by_key.get((tenant_id, bucket, key), set())
        if not ids:
            return None
        candidates = [self._by_id[(tenant_id, reference_id)] for reference_id in ids]
        return min(candidates, key=lambda reference: (reference.created_at, reference.id))

    def find_latest_for_document(self, tenant_id: str, document_id: str) -> ObjectReference | None:
        candidates = [
            reference
            for reference in self._by_id.values()
            if reference.tenant_id == tenant_id and reference.document_id == document_id
        ]
        if not candidates:
            return None
        return max(candidates, key=lambda reference: (reference.created_at, reference.id))

    def find_by_hash(self, tenant_id: str, sha256_hex: str) -> ObjectReference | None:
        """The dedup lookup (F2-05): the oldest reference with this exact digest in the tenant."""
        candidates = [
            reference
            for reference in self._by_id.values()
            if reference.tenant_id == tenant_id and reference.sha256_hex == sha256_hex
        ]
        if not candidates:
            return None
        return min(candidates, key=lambda reference: (reference.created_at, reference.id))

    def delete_for_document(self, tenant_id: str, document_id: str) -> list[ObjectReference]:
        """Delete every reference of the document in the tenant and return what was removed."""
        removed = [
            reference
            for reference in list(self._by_id.values())
            if reference.tenant_id == tenant_id and reference.document_id == document_id
        ]
        for reference in removed:
            self._by_id.pop((reference.tenant_id, reference.id), None)
            bucket_key = (reference.tenant_id, reference.bucket, reference.key)
            ids = self._by_key.get(bucket_key)
            if ids is not None:
                ids.discard(reference.id)
                if not ids:
                    del self._by_key[bucket_key]
        return removed

    def exists_for_key(self, tenant_id: str, bucket: str, key: str) -> bool:
        """Return whether any reference in the tenant still points at this stored object."""
        return bool(self._by_key.get((tenant_id, bucket, key)))


class InMemoryDocumentDeletionRepository:
    """The document deletion tombstone in memory, one row per document."""

    def __init__(self) -> None:
        self._by_document: dict[tuple[str, str], DocumentDeletion] = {}

    def add(self, deletion: DocumentDeletion) -> None:
        key = (deletion.tenant_id, deletion.document_id)
        if key in self._by_document:
            raise ValueError(f"document deletion row for {deletion.document_id} already exists")
        self._by_document[key] = deletion

    def get(self, tenant_id: str, document_id: str) -> DocumentDeletion | None:
        return self._by_document.get((tenant_id, document_id))

    def save(self, deletion: DocumentDeletion) -> None:
        key = (deletion.tenant_id, deletion.document_id)
        if key not in self._by_document:
            raise ValueError(f"document deletion row for {deletion.document_id} does not exist")
        self._by_document[key] = deletion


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

    def delete(self, tenant_id: str, document_id: str) -> None:
        self._by_document.pop((tenant_id, document_id), None)
