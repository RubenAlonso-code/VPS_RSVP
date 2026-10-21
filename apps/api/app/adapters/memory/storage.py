"""In-memory object storage adapter.

Not a production store: the bytes live in process dictionaries and vanish with the process. It exists
so the upload use cases and the local development stack (where no Garage endpoint is configured) run
against a real implementation of the `ObjectStorage` port with no infrastructure, keeping the unit
suite hermetic.

Behaviour mirrors S3 semantics where it matters: presigned URLs are opaque strings that authorize a
single part PUT, a completed multipart upload becomes one object, head returns None for absent keys,
and deletes are idempotent. Where it deliberately does not mirror S3: nothing here expires or enforces
the URL's content — the use case tests expiry through the `Clock`, not through URL mechanics.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from uuid import uuid4

from app.domain.uploads import CommittedPart, StoredObjectInfo


class InMemoryObjectStorage:
    """Objects and multipart uploads in process dictionaries."""

    def __init__(self) -> None:
        self._objects: dict[tuple[str, str], bytes] = {}
        self._content_types: dict[tuple[str, str], str | None] = {}
        self._etags: dict[tuple[str, str], str] = {}
        # (bucket, key, storage_upload_id) -> {part_number: bytes}
        self._multiparts: dict[tuple[str, str, str], dict[int, bytes]] = {}
        # Record of presigned URLs issued, so a test can assert lifetimes and part numbers without
        # parsing the URL string.
        self.presigned: list[tuple[str, str, int, int]] = []

    # ------------------------------------------------------------------ multipart

    def create_multipart_upload(self, *, bucket: str, key: str, content_type: str) -> str:
        storage_upload_id = str(uuid4())
        self._multiparts[(bucket, key, storage_upload_id)] = {}
        return storage_upload_id

    def presign_part_put(
        self, *, bucket: str, key: str, part_number: int, storage_upload_id: str, ttl_seconds: int
    ) -> str:
        if (bucket, key, storage_upload_id) not in self._multiparts:
            raise ValueError("no such multipart upload")
        self.presigned.append((bucket, key, part_number, ttl_seconds))
        return (
            f"inmemory://{bucket}/{key}?uploadId={storage_upload_id}&partNumber={part_number}&expiresIn={ttl_seconds}"
        )

    def upload_part(self, *, bucket: str, key: str, part_number: int, storage_upload_id: str, data: bytes) -> str:
        multipart = self._multiparts.get((bucket, key, storage_upload_id))
        if multipart is None:
            raise ValueError("no such multipart upload")
        multipart[part_number] = data
        return f"etag-{part_number}-{len(data)}"

    def complete_multipart_upload(
        self, *, bucket: str, key: str, storage_upload_id: str, parts: Sequence[CommittedPart]
    ) -> None:
        multipart_key = (bucket, key, storage_upload_id)
        multipart = self._multiparts.get(multipart_key)
        if multipart is None:
            raise ValueError(f"no such multipart upload {storage_upload_id}")
        missing = [part.part_number for part in parts if part.part_number not in multipart]
        if missing:
            raise ValueError(f"part(s) {missing} were never uploaded")
        assembled = b"".join(multipart[part.part_number] for part in parts)
        self._objects[(bucket, key)] = assembled
        self._content_types[(bucket, key)] = None
        self._etags[(bucket, key)] = f"mem-{len(assembled):x}"
        del self._multiparts[multipart_key]

    def abort_multipart_upload(self, *, bucket: str, key: str, storage_upload_id: str) -> None:
        # Idempotent, like S3's NoSuchUpload tolerance: cleanup calls this without pre-checking.
        self._multiparts.pop((bucket, key, storage_upload_id), None)

    # ------------------------------------------------------------------ objects

    def head_object(self, *, bucket: str, key: str) -> StoredObjectInfo | None:
        data = self._objects.get((bucket, key))
        if data is None:
            return None
        return StoredObjectInfo(
            size_bytes=len(data),
            content_type=self._content_types.get((bucket, key)),
            etag=self._etags.get((bucket, key)),
        )

    def stream_object(self, *, bucket: str, key: str, chunk_size: int) -> Iterator[bytes]:
        data = self._objects.get((bucket, key))
        if data is None:
            raise ValueError(f"no such object {bucket}/{key}")
        if chunk_size <= 0:
            raise ValueError("chunk_size must be positive")
        for start in range(0, len(data), chunk_size):
            yield data[start : start + chunk_size]

    def delete_object(self, *, bucket: str, key: str) -> None:
        self._objects.pop((bucket, key), None)
        self._content_types.pop((bucket, key), None)
        self._etags.pop((bucket, key), None)

    def list_keys(self, *, bucket: str, prefix: str) -> Iterator[str]:
        """Every key under `prefix`, ascending — the backup/consistency enumeration verb."""
        for b, key in sorted(self._objects):
            if b == bucket and key.startswith(prefix):
                yield key

    def delete_prefix(self, *, bucket: str, prefix: str) -> int:
        victims = [key for (b, key) in self._objects if b == bucket and key.startswith(prefix)]
        for key in victims:
            self.delete_object(bucket=bucket, key=key)
        return len(victims)

    # ------------------------------------------------------------------ test surface

    def put_object(self, *, bucket: str, key: str, data: bytes, content_type: str | None = None) -> None:
        """Store an object directly. Test and fixture convenience, not part of the port."""
        self._objects[(bucket, key)] = data
        self._content_types[(bucket, key)] = content_type
        self._etags[(bucket, key)] = f"mem-{len(data):x}"

    def simulate_uploaded_part(
        self, *, bucket: str, key: str, storage_upload_id: str, part_number: int, data: bytes
    ) -> str:
        """Deposit one part as a client's PUT would, returning a fake ETag for completion."""
        multipart = self._multiparts.get((bucket, key, storage_upload_id))
        if multipart is None:
            raise ValueError(f"no such multipart upload {storage_upload_id}")
        multipart[part_number] = data
        return f"etag-{storage_upload_id[:8]}-{part_number}"
