"""Upload use cases: documents, resumable multipart uploads, cleanup.

The security-relevant rule of this module: **only the document's owner touches its upload**. Every
method resolves the resource through the actor's tenant first and then compares owner identifiers; a
wrong tenant, a wrong user, and a nonexistent resource are the same `AuthorizationDenied`, for the same
reason as everywhere else in this codebase (see `app.domain.errors`).

The API process never holds file bytes. Parts travel browser -> storage over presigned PUT URLs,
completion assembles server-side, and the sha256 is computed by streaming the assembled object in
fixed-size chunks (package F1-03 scope decision 6). The storage adapter could buffer; this module never
asks it to.

Time comes from the `Clock` port and nothing else: expiry is a decision against `clock.now()`, so a test
moves the clock rather than sleeping.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, replace
from datetime import timedelta
from itertools import pairwise

from app.application.ports import (
    AuditLog,
    Clock,
    DocumentRepository,
    IdGenerator,
    ObjectReferenceRepository,
    ObjectStorage,
    UploadRepository,
)
from app.domain.authorization import Actor
from app.domain.errors import (
    AuthorizationDenied,
    InvalidUploadState,
    InvalidValue,
    SizeQuotaExceeded,
    UploadExpired,
)
from app.domain.uploads import (
    CommittedPart,
    Document,
    ObjectReference,
    Upload,
    UploadStatus,
    assert_valid_part_number,
    normalize_content_type,
    normalize_title,
    upload_object_key,
    upload_prefix,
)

DEFAULT_UPLOAD_TTL = timedelta(hours=24)
DEFAULT_PRESIGN_TTL = timedelta(minutes=15)

# The streaming chunk for hashing. Fixed rather than configured: a caller with a larger file does not
# need a larger chunk, and one number keeps memory bounded predictably.
DEFAULT_STREAM_CHUNK_SIZE = 1024 * 1024

# Upper bound on what one cleanup pass will touch. The job is resumable: the next pass finds the rest.
DEFAULT_CLEANUP_LIMIT = 100


@dataclass(frozen=True, slots=True)
class StartedUpload:
    """A freshly created upload, with the presigned PUT URL for every expected part.

    Part URLs are pre-issued against the declared size: `part_count` derives from the expected size and
    the configured part size. A client that needs to re-issue a single URL (a retry, an expired link)
    calls `part_upload_urls` again with just the part numbers it still needs.
    """

    upload: Upload
    part_urls: dict[int, str]


@dataclass(frozen=True, slots=True)
class CompletedUpload:
    """The result of completing an upload: the terminal upload state and the object record."""

    upload: Upload
    object_reference: ObjectReference


class UploadService:
    """Document creation and the upload lifecycle: start, resume, complete, abort, clean up."""

    def __init__(
        self,
        *,
        documents: DocumentRepository,
        uploads: UploadRepository,
        object_references: ObjectReferenceRepository,
        storage: ObjectStorage,
        identifiers: IdGenerator,
        clock: Clock,
        audit: AuditLog,
        bucket: str,
        max_upload_bytes: int,
        upload_ttl: timedelta = DEFAULT_UPLOAD_TTL,
        presign_ttl: timedelta = DEFAULT_PRESIGN_TTL,
        part_size: int = 8 * 1024 * 1024,
        stream_chunk_size: int = DEFAULT_STREAM_CHUNK_SIZE,
        dedup_enabled: bool = False,
    ) -> None:
        if max_upload_bytes <= 0:
            raise InvalidValue("max_upload_bytes must be positive")
        if part_size <= 0:
            raise InvalidValue("part_size must be positive")
        self._documents = documents
        self._uploads = uploads
        self._object_references = object_references
        self._storage = storage
        self._identifiers = identifiers
        self._clock = clock
        self._audit = audit
        self._bucket = bucket
        self._max_upload_bytes = max_upload_bytes
        self._upload_ttl = upload_ttl
        self._presign_ttl = presign_ttl
        self._part_size = part_size
        self._stream_chunk_size = stream_chunk_size
        # Exact-byte dedup (package F2-05): when enabled, a completed upload whose digest matches an
        # existing reference in the same tenant reuses the stored object instead of keeping its own
        # assembled bytes. Tenant-scoped by construction: permissions never merge, only bytes.
        self._dedup_enabled = dedup_enabled

    # ------------------------------------------------------------------ documents

    def create_document(self, *, actor: Actor, title: str, request_id: str | None = None) -> Document:
        """Create a document owned by the actor, in the actor's tenant."""
        normalized_title = normalize_title(title)
        now = self._clock.now()
        document = Document(
            id=self._identifiers.new_id(),
            tenant_id=actor.tenant_id,
            owner_user_id=actor.user_id,
            title=normalized_title,
            created_at=now,
        )
        self._documents.add(document)
        self._audit.record(
            action="create_document",
            outcome="allowed",
            reason="document created",
            actor_user_id=actor.user_id,
            tenant_id=actor.tenant_id,
            request_id=request_id,
            resource_type="document",
            resource_id=document.id,
        )
        return document

    # ------------------------------------------------------------------ starting

    def create_upload(
        self,
        *,
        actor: Actor,
        document_id: str,
        content_type: str,
        expected_size_bytes: int,
        request_id: str | None = None,
    ) -> StartedUpload:
        """Start a resumable multipart upload for a document the actor owns.

        The size quota is enforced on the declared size before any storage call: refusing an over-quota
        upload before it starts is cheaper than discovering the violation after the bytes arrived. The
        actual size is checked again at completion, because the declaration is a claim, not a control.
        """
        document = self._owned_document(actor, document_id, action="create_upload", request_id=request_id)

        normalized_content_type = normalize_content_type(content_type)
        self._assert_size_within_quota(expected_size_bytes, action="create_upload", tenant_id=actor.tenant_id)

        now = self._clock.now()
        upload_id = self._identifiers.new_id()
        key = upload_object_key(actor.tenant_id, upload_id)
        storage_upload_id = self._storage.create_multipart_upload(
            bucket=self._bucket, key=key, content_type=normalized_content_type
        )

        upload = Upload(
            id=upload_id,
            tenant_id=actor.tenant_id,
            document_id=document.id,
            owner_user_id=actor.user_id,
            status=UploadStatus.AWAITING_PARTS,
            content_type=normalized_content_type,
            expected_size_bytes=expected_size_bytes,
            bytes_received=0,
            part_numbers=(),
            storage_upload_id=storage_upload_id,
            created_at=now,
            expires_at=now + self._upload_ttl,
            completed_at=None,
        )
        self._uploads.add(upload)
        self._audit.record(
            action="create_upload",
            outcome="allowed",
            reason="multipart upload started",
            actor_user_id=actor.user_id,
            tenant_id=actor.tenant_id,
            request_id=request_id,
            resource_type="upload",
            resource_id=upload.id,
        )
        return StartedUpload(upload=upload, part_urls=self._presign_parts(upload, self._expected_part_count(upload)))

    @property
    def part_size(self) -> int:
        """The configured maximum size of one part; the response and the cap both speak it."""
        return self._part_size

    def part_upload_urls(
        self, *, actor: Actor, upload_id: str, part_numbers: list[int], request_id: str | None = None
    ) -> dict[int, str]:
        """Issue presigned PUT URLs for the requested parts of an active, owned upload.

        Re-issuing a URL for a part the client already uploaded is expected usage — a resume after an
        expired link — so this checks state and ownership, not which parts exist. Every requested part
        number is validated against the multipart vocabulary first: a presigned URL is a bearer
        capability, and issuing one for a number completion would refuse is a storage-level hole.
        """
        upload = self._owned_upload(actor, upload_id, action="part_upload_urls", request_id=request_id)
        self._assert_active_and_unexpired(upload, action="part_upload_urls", request_id=request_id)
        if not part_numbers:
            raise InvalidValue("at least one part number is required")
        for part_number in part_numbers:
            assert_valid_part_number(part_number)
        return self._presign_parts(upload, part_numbers)

    def put_part(
        self,
        *,
        actor: Actor,
        upload_id: str,
        part_number: int,
        data: bytes,
        request_id: str | None = None,
    ) -> str:
        """Relay one part's bytes into storage server-side and return its ETag (F3-06).

        The browser path behind the single-entrypoint proxy: the storage network is private, so the
        API is the relay. Semantics match the presigned path — active, owned, unexpired, part number
        in vocabulary — and the ETag is whatever storage assigned, never invented.
        """
        upload = self._owned_upload(actor, upload_id, action="put_part", request_id=request_id)
        self._assert_active_and_unexpired(upload, action="put_part", request_id=request_id)
        assert_valid_part_number(part_number)
        # The relayed body is unbounded on the wire (the API reads the raw request); the configured
        # part size is the ceiling, and an empty part has nothing to store (review advisory
        # R3-003, package F3-06).
        if len(data) == 0:
            raise InvalidValue("part must not be empty")
        if len(data) > self._part_size:
            raise InvalidValue(f"part exceeds the configured part size of {self._part_size} bytes")
        key = upload_object_key(upload.tenant_id, upload.id)
        assert upload.storage_upload_id is not None
        return self._storage.upload_part(
            bucket=self._bucket,
            key=key,
            part_number=part_number,
            storage_upload_id=upload.storage_upload_id,
            data=data,
        )

    # ------------------------------------------------------------------ completing

    def complete_upload(
        self,
        *,
        actor: Actor,
        upload_id: str,
        parts: list[CommittedPart],
        request_id: str | None = None,
    ) -> CompletedUpload:
        """Assemble the reported parts, hash the result by streaming, and record the object.

        Part numbers must be distinct, ordered, and within the multipart vocabulary. The actual size is
        checked against the quota after assembly — an over-quota upload is deleted, not kept — and the
        hash is computed in fixed-size chunks so memory never scales with file size.
        """
        upload = self._owned_upload(actor, upload_id, action="complete_upload", request_id=request_id)

        if upload.status is not UploadStatus.AWAITING_PARTS:
            self._audit.record(
                action="complete_upload",
                outcome="denied",
                reason=f"upload status is {upload.status}",
                actor_user_id=actor.user_id,
                tenant_id=actor.tenant_id,
                request_id=request_id,
                resource_type="upload",
                resource_id=upload.id,
            )
            raise InvalidUploadState("upload is not accepting part completions")

        if upload.is_expired_at(self._clock.now()):
            self._expire(upload, request_id=request_id)
            raise UploadExpired("upload has expired")

        committed = self._validated_parts(parts)
        key = upload_object_key(upload.tenant_id, upload.id)
        assert upload.storage_upload_id is not None  # set at creation; a row without one is a storage bug
        self._storage.complete_multipart_upload(
            bucket=self._bucket,
            key=key,
            storage_upload_id=upload.storage_upload_id,
            parts=committed,
        )

        stored = self._storage.head_object(bucket=self._bucket, key=key)
        if stored is None:
            # The adapter confirmed completion but reports no object: an adapter contract violation that
            # must fail loudly rather than be recorded as a successful upload of unknown bytes.
            raise RuntimeError(f"object {key!r} missing after multipart completion")

        if stored.size_bytes > self._max_upload_bytes:
            self._discard_object(upload, key, reason="assembled size over quota", request_id=request_id)
            raise SizeQuotaExceeded("assembled upload is over the size quota")

        sha256_hex = self._streamed_sha256(key)

        # Exact-byte dedup (package F2-05, scope decision 1): a tenant-scoped hash lookup finds an
        # earlier upload of the same bytes. The new reference points at the existing stored object
        # and the just-assembled bytes are discarded — storage is shared, ownership is not: the
        # reference keeps its own content type, upload id, and document id.
        shared = self._object_references.find_by_hash(upload.tenant_id, sha256_hex) if self._dedup_enabled else None
        if shared is not None and shared.key != key:
            self._storage.delete_object(bucket=self._bucket, key=key)
            key = shared.key

        now = self._clock.now()
        reference = ObjectReference(
            id=self._identifiers.new_id(),
            tenant_id=upload.tenant_id,
            bucket=self._bucket,
            key=key,
            size_bytes=stored.size_bytes,
            content_type=upload.content_type,
            sha256_hex=sha256_hex,
            upload_id=upload.id,
            document_id=upload.document_id,
            created_at=now,
        )
        self._object_references.add(reference)

        completed = replace(
            upload,
            status=UploadStatus.COMPLETED,
            bytes_received=stored.size_bytes,
            part_numbers=tuple(part.part_number for part in committed),
            completed_at=now,
        )
        self._uploads.save(completed)
        self._audit.record(
            action="complete_upload",
            outcome="allowed",
            reason="multipart upload assembled and hashed",
            actor_user_id=actor.user_id,
            tenant_id=upload.tenant_id,
            request_id=request_id,
            resource_type="upload",
            resource_id=upload.id,
        )
        return CompletedUpload(upload=completed, object_reference=reference)

    # ------------------------------------------------------------------ aborting

    def abort_upload(self, *, actor: Actor, upload_id: str, request_id: str | None = None) -> None:
        """Abort an owned upload and remove everything it put into storage.

        Aborting an already aborted or expired upload is a noop: the caller's desired end state already
        holds. Aborting a completed upload is refused, because its bytes are the document's original and
        "abort" must never become a delete.
        """
        upload = self._owned_upload(actor, upload_id, action="abort_upload", request_id=request_id)

        if upload.status in (UploadStatus.ABORTED, UploadStatus.EXPIRED):
            self._audit.record(
                action="abort_upload",
                outcome="noop",
                reason=f"upload already {upload.status}",
                actor_user_id=actor.user_id,
                tenant_id=upload.tenant_id,
                request_id=request_id,
                resource_type="upload",
                resource_id=upload.id,
            )
            return
        if upload.status is UploadStatus.COMPLETED:
            self._audit.record(
                action="abort_upload",
                outcome="denied",
                reason="upload is completed",
                actor_user_id=actor.user_id,
                tenant_id=upload.tenant_id,
                request_id=request_id,
                resource_type="upload",
                resource_id=upload.id,
            )
            raise InvalidUploadState("a completed upload cannot be aborted")

        self._teardown_storage(upload, abort_multipart=True)
        self._uploads.save(replace(upload, status=UploadStatus.ABORTED))
        self._audit.record(
            action="abort_upload",
            outcome="allowed",
            reason="upload aborted and storage cleaned",
            actor_user_id=actor.user_id,
            tenant_id=upload.tenant_id,
            request_id=request_id,
            resource_type="upload",
            resource_id=upload.id,
        )

    # ------------------------------------------------------------------ cleanup

    def cleanup_expired(self, *, limit: int = DEFAULT_CLEANUP_LIMIT, request_id: str | None = None) -> int:
        """Expire every active upload past its deadline and clean its storage. Returns the count.

        This is the callable lifecycle cleanup entrypoint (package F1-03 scope decision 5): F1-04 will
        schedule it, and until then any operator or test can invoke it directly. It never looks at the
        wall clock — "expired" is defined against this service's own `Clock`.
        """
        now = self._clock.now()
        expired = self._uploads.list_expired(before=now, limit=limit)
        for upload in expired:
            self._teardown_storage(upload, abort_multipart=True)
            self._uploads.save(replace(upload, status=UploadStatus.EXPIRED))
            self._audit.record(
                action="cleanup_expired",
                outcome="allowed",
                reason="expired upload cleaned",
                actor_user_id=upload.owner_user_id,
                tenant_id=upload.tenant_id,
                request_id=request_id,
                resource_type="upload",
                resource_id=upload.id,
            )
        return len(expired)

    # ------------------------------------------------------------------ reading

    def describe_upload(self, *, actor: Actor, upload_id: str, request_id: str | None = None) -> Upload:
        """Return an owned upload's current state, or raise `AuthorizationDenied`.

        The read use case behind the upload status endpoint (package F1-04 scope decision 6, closing
        the F1-03 review finding): the transport asks the service, not a repository, so a status read
        can never bypass the ownership rule or observe a different store than the use cases wrote to.
        A wrong tenant, a wrong user, and an unknown identifier are the same information-free denial.
        """
        upload = self._uploads.get(actor.tenant_id, upload_id)
        if upload is None or upload.owner_user_id != actor.user_id:
            self._audit.record(
                action="describe_upload",
                outcome="denied",
                reason="upload is absent or not owned by the actor",
                actor_user_id=actor.user_id,
                tenant_id=actor.tenant_id,
                request_id=request_id,
                resource_type="upload",
                resource_id=upload_id,
            )
            raise AuthorizationDenied()
        return upload

    # ------------------------------------------------------------------ helpers

    def _owned_document(self, actor: Actor, document_id: str, *, action: str, request_id: str | None) -> Document:
        document = self._documents.get(actor.tenant_id, document_id)
        if document is None or document.owner_user_id != actor.user_id:
            self._audit.record(
                action=action,
                outcome="denied",
                reason="document is absent or not owned by the actor",
                actor_user_id=actor.user_id,
                tenant_id=actor.tenant_id,
                request_id=request_id,
                resource_type="document",
                resource_id=document_id,
            )
            raise AuthorizationDenied()
        return document

    def _owned_upload(self, actor: Actor, upload_id: str, *, action: str, request_id: str | None) -> Upload:
        upload = self._uploads.get(actor.tenant_id, upload_id)
        if upload is None or upload.owner_user_id != actor.user_id:
            self._audit.record(
                action=action,
                outcome="denied",
                reason="upload is absent or not owned by the actor",
                actor_user_id=actor.user_id,
                tenant_id=actor.tenant_id,
                request_id=request_id,
                resource_type="upload",
                resource_id=upload_id,
            )
            raise AuthorizationDenied()
        return upload

    def _assert_active_and_unexpired(self, upload: Upload, *, action: str, request_id: str | None) -> None:
        if not upload.is_active():
            self._audit.record(
                action=action,
                outcome="denied",
                reason=f"upload status is {upload.status}",
                actor_user_id=upload.owner_user_id,
                tenant_id=upload.tenant_id,
                request_id=request_id,
                resource_type="upload",
                resource_id=upload.id,
            )
            raise InvalidUploadState("upload is no longer active")
        if upload.is_expired_at(self._clock.now()):
            self._expire(upload, request_id=request_id)
            raise UploadExpired("upload has expired")

    def _assert_size_within_quota(self, size_bytes: int, *, action: str, tenant_id: str) -> None:
        if size_bytes <= 0 or size_bytes > self._max_upload_bytes:
            self._audit.record(
                action=action,
                outcome="denied",
                reason="declared size is over quota or not positive",
                tenant_id=tenant_id,
            )
            raise SizeQuotaExceeded("declared upload size is over the size quota")

    def _expected_part_count(self, upload: Upload) -> list[int]:
        """Part numbers 1..n implied by the declared size and the configured part size."""
        part_count = max(1, -(-upload.expected_size_bytes // self._part_size))
        return list(range(1, part_count + 1))

    def _presign_parts(self, upload: Upload, part_numbers: list[int]) -> dict[int, str]:
        key = upload_object_key(upload.tenant_id, upload.id)
        assert upload.storage_upload_id is not None
        return {
            part_number: self._storage.presign_part_put(
                bucket=self._bucket,
                key=key,
                part_number=part_number,
                storage_upload_id=upload.storage_upload_id,
                ttl_seconds=int(self._presign_ttl.total_seconds()),
            )
            for part_number in part_numbers
        }

    @staticmethod
    def _validated_parts(parts: list[CommittedPart]) -> list[CommittedPart]:
        """Reject an empty, unordered, duplicated, or out-of-vocabulary part list before storage sees it."""
        if not parts:
            raise InvalidValue("at least one committed part is required")
        numbers = [assert_valid_part_number(part.part_number) for part in parts]
        if any(later <= earlier for earlier, later in pairwise(numbers)):
            raise InvalidValue("part numbers must be strictly increasing and distinct")
        if any(not part.etag for part in parts):
            raise InvalidValue("every committed part requires the ETag storage returned for it")
        return parts

    def _streamed_sha256(self, key: str) -> str:
        digest = hashlib.sha256()
        for chunk in self._storage.stream_object(bucket=self._bucket, key=key, chunk_size=self._stream_chunk_size):
            digest.update(chunk)
        return digest.hexdigest()

    def _expire(self, upload: Upload, *, request_id: str | None) -> None:
        """Move an upload to `expired` lazily, when someone tries to use it after its deadline."""
        self._teardown_storage(upload, abort_multipart=True)
        self._uploads.save(replace(upload, status=UploadStatus.EXPIRED))
        self._audit.record(
            action="expire_upload",
            outcome="allowed",
            reason="upload used after expiry",
            actor_user_id=upload.owner_user_id,
            tenant_id=upload.tenant_id,
            request_id=request_id,
            resource_type="upload",
            resource_id=upload.id,
        )

    def _discard_object(self, upload: Upload, key: str, *, reason: str, request_id: str | None) -> None:
        """Remove a completed but rejected object and mark the upload aborted."""
        self._teardown_storage(upload, abort_multipart=True, delete_prefix=True)
        self._uploads.save(replace(upload, status=UploadStatus.ABORTED))
        self._audit.record(
            action="discard_upload",
            outcome="allowed",
            reason=reason,
            actor_user_id=upload.owner_user_id,
            tenant_id=upload.tenant_id,
            request_id=request_id,
            resource_type="upload",
            resource_id=upload.id,
        )

    def _teardown_storage(self, upload: Upload, *, abort_multipart: bool, delete_prefix: bool = True) -> None:
        """Remove everything an upload put into storage: its prefix is its blast radius."""
        if abort_multipart and upload.storage_upload_id is not None:
            self._storage.abort_multipart_upload(
                bucket=self._bucket,
                key=upload_object_key(upload.tenant_id, upload.id),
                storage_upload_id=upload.storage_upload_id,
            )
        if delete_prefix:
            self._storage.delete_prefix(bucket=self._bucket, prefix=upload_prefix(upload.tenant_id, upload.id))
