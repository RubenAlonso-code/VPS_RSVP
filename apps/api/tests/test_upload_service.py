"""The upload use cases over the in-memory adapters: ownership, expiry, quota, abort, cleanup.

The storage contract against real object storage is a separate, container-run suite (package F1-03
task F1-03-e); these tests prove the use-case rules that hold over any adapter: only the owner
touches an upload, time is the service's `Clock`, the quota applies to the declared size before any
bytes move and to the assembled size after, and aborting never deletes a completed original.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import timedelta

import pytest
from app.adapters.memory.audit import RecordingAuditLog
from app.adapters.memory.identity import CountingIdGenerator, FixedClock
from app.adapters.memory.storage import InMemoryObjectStorage
from app.adapters.memory.uploads import (
    InMemoryDocumentRepository,
    InMemoryObjectReferenceRepository,
    InMemoryUploadRepository,
)
from app.application.uploads import UploadService
from app.domain.authorization import Actor
from app.domain.errors import (
    AuthorizationDenied,
    InvalidUploadState,
    InvalidValue,
    SizeQuotaExceeded,
    UploadExpired,
)
from app.domain.identity import Role
from app.domain.uploads import CommittedPart, UploadStatus, upload_object_key, upload_prefix
from tests.helpers import BASE_TIME, build_two_tenants

BUCKET = "test-bucket"
TTL = timedelta(hours=1)
PRESIGN_TTL = timedelta(minutes=15)
PART_SIZE = 256
MAX_BYTES = 1024
TTL_PLUS_ONE = TTL + timedelta(seconds=1)


@dataclass
class UploadHarness:
    """An upload service wired to in-memory adapters and a movable clock."""

    service: UploadService
    documents: InMemoryDocumentRepository
    uploads: InMemoryUploadRepository
    object_references: InMemoryObjectReferenceRepository
    storage: InMemoryObjectStorage
    clock: FixedClock
    audit: RecordingAuditLog


def build_upload_harness() -> UploadHarness:
    documents = InMemoryDocumentRepository()
    uploads = InMemoryUploadRepository()
    object_references = InMemoryObjectReferenceRepository()
    storage = InMemoryObjectStorage()
    clock = FixedClock(BASE_TIME)
    audit = RecordingAuditLog()
    service = UploadService(
        documents=documents,
        uploads=uploads,
        object_references=object_references,
        storage=storage,
        identifiers=CountingIdGenerator(),
        clock=clock,
        audit=audit,
        bucket=BUCKET,
        max_upload_bytes=MAX_BYTES,
        upload_ttl=TTL,
        presign_ttl=PRESIGN_TTL,
        part_size=PART_SIZE,
    )
    return UploadHarness(
        service=service,
        documents=documents,
        uploads=uploads,
        object_references=object_references,
        storage=storage,
        clock=clock,
        audit=audit,
    )


@pytest.fixture()
def tenants():
    return build_two_tenants()


@pytest.fixture()
def harness(tenants):
    return build_upload_harness()


def make_document(harness: UploadHarness, actor: Actor, title: str = "Chapter 1"):
    return harness.service.create_document(actor=actor, title=title)


def start_upload(harness: UploadHarness, actor: Actor, document_id: str, *, expected: int = 512):
    return harness.service.create_upload(
        actor=actor,
        document_id=document_id,
        content_type="application/pdf",
        expected_size_bytes=expected,
    )


def fill_parts(harness: UploadHarness, upload, sizes: list[int]) -> list:
    """Deposit every part as a client's PUT would and return the committed-part list."""
    key = upload_object_key(upload.tenant_id, upload.id)
    assert upload.storage_upload_id is not None
    committed = []
    for index, size in enumerate(sizes, start=1):
        etag = harness.storage.simulate_uploaded_part(
            bucket=BUCKET,
            key=key,
            storage_upload_id=upload.storage_upload_id,
            part_number=index,
            data=bytes([index]) * size,
        )
        committed.append(CommittedPart(part_number=index, etag=etag))
    return committed


# --------------------------------------------------------------------- documents


def test_a_document_is_owned_by_its_creator_in_their_tenant(harness, tenants) -> None:
    document = make_document(harness, tenants.first_actor)
    assert document.tenant_id == tenants.first_actor.tenant_id
    assert document.owner_user_id == tenants.first_actor.user_id
    assert harness.documents.get(tenants.first_actor.tenant_id, document.id) is document


def test_a_document_title_is_normalised_or_refused(harness, tenants) -> None:
    document = make_document(harness, tenants.first_actor, title="  Chapter 1 ")
    assert document.title == "Chapter 1"
    with pytest.raises(InvalidValue):
        make_document(harness, tenants.first_actor, title="   ")
    with pytest.raises(InvalidValue):
        make_document(harness, tenants.first_actor, title="two\nlines")


# --------------------------------------------------------------------- ownership and tenant isolation


def test_starting_an_upload_requires_the_document_owner(harness, tenants) -> None:
    document = make_document(harness, tenants.first_actor)
    for stranger in (
        tenants.second_actor,
        Actor(user_id="someone-else", tenant_id=tenants.first_actor.tenant_id, role=Role.MEMBER),
    ):
        with pytest.raises(AuthorizationDenied):
            start_upload(harness, stranger, document.id)


def test_a_document_from_another_tenant_is_indistinguishable_from_a_missing_one(harness, tenants) -> None:
    document = make_document(harness, tenants.first_actor)
    assert harness.documents.get(tenants.second_actor.tenant_id, document.id) is None
    with pytest.raises(AuthorizationDenied):
        start_upload(harness, tenants.second_actor, document.id)


def test_upload_operations_require_the_owner(harness, tenants) -> None:
    started = start_upload(harness, tenants.first_actor, make_document(harness, tenants.first_actor).id)
    stranger = tenants.second_actor
    with pytest.raises(AuthorizationDenied):
        harness.service.part_upload_urls(actor=stranger, upload_id=started.upload.id, part_numbers=[1])
    with pytest.raises(AuthorizationDenied):
        harness.service.complete_upload(actor=stranger, upload_id=started.upload.id, parts=[])
    with pytest.raises(AuthorizationDenied):
        harness.service.abort_upload(actor=stranger, upload_id=started.upload.id)


# --------------------------------------------------------------------- starting and part URLs


def test_starting_an_upload_presigns_one_url_per_expected_part(harness, tenants) -> None:
    document = make_document(harness, tenants.first_actor)
    started = start_upload(harness, tenants.first_actor, document.id, expected=600)

    assert started.upload.status is UploadStatus.AWAITING_PARTS
    # 600 bytes at 256 bytes per part: three parts, presigned for the configured lifetime.
    assert sorted(started.part_urls) == [1, 2, 3]
    assert all(record[3] == int(PRESIGN_TTL.total_seconds()) for record in harness.storage.presigned)
    assert started.upload.expires_at == BASE_TIME + TTL


def test_starting_an_upload_rejects_an_over_quota_or_non_positive_declared_size(harness, tenants) -> None:
    document = make_document(harness, tenants.first_actor)
    for bad_size in (0, -5, MAX_BYTES + 1):
        with pytest.raises(SizeQuotaExceeded):
            start_upload(harness, tenants.first_actor, document.id, expected=bad_size)


# The parent-owned fix closed the reported presign gap: `part_upload_urls` now validates every
# requested part number against the same vocabulary completion applies, so an out-of-range number
# never reaches the storage adapter as a bearer URL.


def test_part_urls_can_be_reissued_for_a_subset(harness, tenants) -> None:
    started = start_upload(harness, tenants.first_actor, make_document(harness, tenants.first_actor).id)
    reissued = harness.service.part_upload_urls(
        actor=tenants.first_actor, upload_id=started.upload.id, part_numbers=[2, 3]
    )
    assert sorted(reissued) == [2, 3]


def test_part_urls_reject_out_of_vocabulary_part_numbers(harness, tenants) -> None:
    started = start_upload(harness, tenants.first_actor, make_document(harness, tenants.first_actor).id)
    for bad_numbers in ([0], [10001], [1, 0], []):
        with pytest.raises(InvalidValue):
            harness.service.part_upload_urls(
                actor=tenants.first_actor, upload_id=started.upload.id, part_numbers=bad_numbers
            )


# --------------------------------------------------------------------- expiry


def test_an_expired_upload_refuses_part_urls_and_is_marked_expired(harness, tenants) -> None:
    started = start_upload(harness, tenants.first_actor, make_document(harness, tenants.first_actor).id)
    harness.clock.advance(TTL_PLUS_ONE)
    with pytest.raises(UploadExpired):
        harness.service.part_upload_urls(actor=tenants.first_actor, upload_id=started.upload.id, part_numbers=[1])
    stored = harness.uploads.get(tenants.first_actor.tenant_id, started.upload.id)
    assert stored is not None and stored.status is UploadStatus.EXPIRED


def test_an_expired_upload_refuses_completion(harness, tenants) -> None:
    started = start_upload(harness, tenants.first_actor, make_document(harness, tenants.first_actor).id)
    harness.clock.advance(TTL_PLUS_ONE)
    committed = fill_parts(harness, started.upload, [256, 256])
    with pytest.raises(UploadExpired):
        harness.service.complete_upload(actor=tenants.first_actor, upload_id=started.upload.id, parts=committed)


# --------------------------------------------------------------------- completing


def test_completion_assembles_hashes_and_records_the_object(harness, tenants) -> None:
    document = make_document(harness, tenants.first_actor)
    started = start_upload(harness, tenants.first_actor, document.id)
    committed = fill_parts(harness, started.upload, [256, 200])

    completed = harness.service.complete_upload(actor=tenants.first_actor, upload_id=started.upload.id, parts=committed)

    payload = bytes([1]) * 256 + bytes([2]) * 200
    assert completed.upload.status is UploadStatus.COMPLETED
    assert completed.upload.bytes_received == len(payload)
    assert completed.upload.part_numbers == (1, 2)
    assert completed.object_reference.sha256_hex == hashlib.sha256(payload).hexdigest()
    assert completed.object_reference.size_bytes == len(payload)
    assert completed.object_reference.bucket == BUCKET
    assert completed.object_reference.tenant_id == tenants.first_actor.tenant_id
    assert completed.object_reference.document_id == document.id
    assert harness.object_references.get(tenants.first_actor.tenant_id, completed.object_reference.id) is not None


def test_completion_rejects_malformed_part_lists_before_storage_sees_them(harness, tenants) -> None:
    started = start_upload(harness, tenants.first_actor, make_document(harness, tenants.first_actor).id)
    key = upload_object_key(started.upload.tenant_id, started.upload.id)
    etag_one = harness.storage.simulate_uploaded_part(
        bucket=BUCKET, key=key, storage_upload_id=started.upload.storage_upload_id, part_number=1, data=b"a" * 256
    )
    etag_two = harness.storage.simulate_uploaded_part(
        bucket=BUCKET, key=key, storage_upload_id=started.upload.storage_upload_id, part_number=2, data=b"b" * 256
    )

    bad_lists = [
        [],  # empty
        [(1, etag_one), (1, etag_one)],  # duplicate
        [(2, etag_two), (1, etag_one)],  # out of order
        [(1, ""), (2, etag_two)],  # missing etag
        [(0, etag_one)],  # below the part-number vocabulary
        [(10001, etag_one)],  # above the part-number vocabulary
    ]
    for parts in bad_lists:
        committed = [CommittedPart(part_number=number, etag=etag) for number, etag in parts]
        with pytest.raises(InvalidValue):
            harness.service.complete_upload(actor=tenants.first_actor, upload_id=started.upload.id, parts=committed)


def test_completion_refuses_an_upload_that_is_not_awaiting_parts(harness, tenants) -> None:
    started = start_upload(harness, tenants.first_actor, make_document(harness, tenants.first_actor).id)
    harness.service.abort_upload(actor=tenants.first_actor, upload_id=started.upload.id)
    with pytest.raises(InvalidUploadState):
        harness.service.complete_upload(
            actor=tenants.first_actor,
            upload_id=started.upload.id,
            parts=[CommittedPart(part_number=1, etag="etag")],
        )


def test_an_assembled_upload_over_quota_is_rejected_and_removed(harness, tenants) -> None:
    started = start_upload(harness, tenants.first_actor, make_document(harness, tenants.first_actor).id, expected=512)
    key = upload_object_key(started.upload.tenant_id, started.upload.id)
    # Declare 512 bytes, deliver more than the quota allows: the declaration is a claim, not a control.
    etag = harness.storage.simulate_uploaded_part(
        bucket=BUCKET,
        key=key,
        storage_upload_id=started.upload.storage_upload_id,
        part_number=1,
        data=b"x" * (MAX_BYTES + 1),
    )
    with pytest.raises(SizeQuotaExceeded):
        harness.service.complete_upload(
            actor=tenants.first_actor,
            upload_id=started.upload.id,
            parts=[CommittedPart(part_number=1, etag=etag)],
        )
    # The rejected bytes are gone and the upload did not stay resumable.
    assert harness.storage.head_object(bucket=BUCKET, key=key) is None
    stored = harness.uploads.get(tenants.first_actor.tenant_id, started.upload.id)
    assert stored is not None and stored.status is UploadStatus.ABORTED


# --------------------------------------------------------------------- aborting


def test_aborting_removes_everything_the_upload_put_into_storage(harness, tenants) -> None:
    started = start_upload(harness, tenants.first_actor, make_document(harness, tenants.first_actor).id)
    key = upload_object_key(started.upload.tenant_id, started.upload.id)
    harness.storage.simulate_uploaded_part(
        bucket=BUCKET, key=key, storage_upload_id=started.upload.storage_upload_id, part_number=1, data=b"a" * 256
    )

    harness.service.abort_upload(actor=tenants.first_actor, upload_id=started.upload.id)

    stored = harness.uploads.get(tenants.first_actor.tenant_id, started.upload.id)
    assert stored is not None and stored.status is UploadStatus.ABORTED
    assert harness.storage.head_object(bucket=BUCKET, key=key) is None


def test_aborting_an_already_aborted_or_expired_upload_is_a_noop(harness, tenants) -> None:
    started = start_upload(harness, tenants.first_actor, make_document(harness, tenants.first_actor).id)
    harness.service.abort_upload(actor=tenants.first_actor, upload_id=started.upload.id)
    # No raise, and the state does not change.
    harness.service.abort_upload(actor=tenants.first_actor, upload_id=started.upload.id)

    # An upload the cleanup job already expired is in the desired end state: aborting is a noop.
    expired = start_upload(harness, tenants.first_actor, make_document(harness, tenants.first_actor).id)
    harness.clock.advance(TTL_PLUS_ONE)
    harness.service.cleanup_expired()
    harness.service.abort_upload(actor=tenants.first_actor, upload_id=expired.upload.id)
    stored = harness.uploads.get(tenants.first_actor.tenant_id, expired.upload.id)
    assert stored is not None and stored.status is UploadStatus.EXPIRED


def test_aborting_past_the_deadline_still_cleans_storage(harness, tenants) -> None:
    """Aborting before lazy expiry runs reaches a terminal state either way, storage cleaned."""
    started = start_upload(harness, tenants.first_actor, make_document(harness, tenants.first_actor).id)
    key = upload_object_key(started.upload.tenant_id, started.upload.id)
    harness.storage.simulate_uploaded_part(
        bucket=BUCKET, key=key, storage_upload_id=started.upload.storage_upload_id, part_number=1, data=b"a" * 256
    )
    harness.clock.advance(TTL_PLUS_ONE)

    harness.service.abort_upload(actor=tenants.first_actor, upload_id=started.upload.id)

    stored = harness.uploads.get(tenants.first_actor.tenant_id, started.upload.id)
    assert stored is not None and stored.status in (UploadStatus.ABORTED, UploadStatus.EXPIRED)
    assert harness.storage.head_object(bucket=BUCKET, key=key) is None


def test_aborting_a_completed_upload_is_refused_and_deletes_nothing(harness, tenants) -> None:
    started = start_upload(harness, tenants.first_actor, make_document(harness, tenants.first_actor).id)
    committed = fill_parts(harness, started.upload, [256, 200])
    completed = harness.service.complete_upload(actor=tenants.first_actor, upload_id=started.upload.id, parts=committed)
    key = completed.object_reference.key

    with pytest.raises(InvalidUploadState):
        harness.service.abort_upload(actor=tenants.first_actor, upload_id=started.upload.id)
    # "Abort" must never become a delete of the document's original.
    assert harness.storage.head_object(bucket=BUCKET, key=key) is not None


# --------------------------------------------------------------------- cleanup


def test_cleanup_expires_only_overdue_uploads(harness, tenants) -> None:
    stale = start_upload(harness, tenants.first_actor, make_document(harness, tenants.first_actor).id)
    fresh = start_upload(harness, tenants.first_actor, make_document(harness, tenants.first_actor).id)
    harness.clock.advance(TTL_PLUS_ONE)
    later = start_upload(harness, tenants.first_actor, make_document(harness, tenants.first_actor).id)

    cleaned = harness.service.cleanup_expired()

    assert cleaned == 2
    statuses = {
        upload_id: harness.uploads.get(tenants.first_actor.tenant_id, upload_id).status
        for upload_id in (stale.upload.id, fresh.upload.id, later.upload.id)
    }
    assert statuses[stale.upload.id] is UploadStatus.EXPIRED
    assert statuses[fresh.upload.id] is UploadStatus.EXPIRED
    assert statuses[later.upload.id] is UploadStatus.AWAITING_PARTS


def test_cleanup_respects_its_limit_and_is_resumable(harness, tenants) -> None:
    first = start_upload(harness, tenants.first_actor, make_document(harness, tenants.first_actor).id)
    second = start_upload(harness, tenants.first_actor, make_document(harness, tenants.first_actor).id)
    harness.clock.advance(TTL_PLUS_ONE)

    assert harness.service.cleanup_expired(limit=1) == 1
    remaining = [
        upload_id
        for upload_id in (first.upload.id, second.upload.id)
        if harness.uploads.get(tenants.first_actor.tenant_id, upload_id).status is UploadStatus.EXPIRED
    ]
    assert len(remaining) == 1
    assert harness.service.cleanup_expired(limit=1) == 1
    assert harness.service.cleanup_expired() == 0


def test_cleanup_ignores_terminal_uploads(harness, tenants) -> None:
    started = start_upload(harness, tenants.first_actor, make_document(harness, tenants.first_actor).id)
    committed = fill_parts(harness, started.upload, [256, 200])
    harness.service.complete_upload(actor=tenants.first_actor, upload_id=started.upload.id, parts=committed)
    harness.clock.advance(TTL_PLUS_ONE)

    assert harness.service.cleanup_expired() == 0


def test_upload_keys_stay_inside_the_tenant_prefix(harness, tenants) -> None:
    started = start_upload(harness, tenants.first_actor, make_document(harness, tenants.first_actor).id)
    key = upload_object_key(started.upload.tenant_id, started.upload.id)
    assert key.startswith(f"tenants/{tenants.first_actor.tenant_id}/uploads/{started.upload.id}/")
    assert upload_prefix(tenants.second_actor.tenant_id, started.upload.id) != upload_prefix(
        tenants.first_actor.tenant_id, started.upload.id
    )


# --------------------------------------------------------------------- server-proxied parts (F3-06)


def test_put_part_stores_the_bytes_and_returns_a_usable_etag(harness, tenants) -> None:
    document = make_document(harness, tenants.first_actor)
    started = start_upload(harness, tenants.first_actor, document.id)

    etag = harness.service.put_part(
        actor=tenants.first_actor, upload_id=started.upload.id, part_number=1, data=bytes([9]) * PART_SIZE
    )

    assert etag
    committed = [CommittedPart(part_number=1, etag=etag)]
    completed = harness.service.complete_upload(actor=tenants.first_actor, upload_id=started.upload.id, parts=committed)
    assert completed.upload.bytes_received == PART_SIZE
    import hashlib

    assert completed.object_reference.sha256_hex == hashlib.sha256(bytes([9]) * PART_SIZE).hexdigest()


def test_put_part_caps_the_relayed_body_at_the_configured_part_size(harness, tenants) -> None:
    # The API relays the raw browser body; without a cap it is an unbounded read into storage
    # (review advisory R3-003, package F3-06). The configured part size is the ceiling.
    document = make_document(harness, tenants.first_actor)
    started = start_upload(harness, tenants.first_actor, document.id)
    with pytest.raises(InvalidValue):
        harness.service.put_part(
            actor=tenants.first_actor, upload_id=started.upload.id, part_number=1, data=bytes([7]) * (PART_SIZE + 1)
        )
    with pytest.raises(InvalidValue):
        harness.service.put_part(actor=tenants.first_actor, upload_id=started.upload.id, part_number=1, data=b"")


def test_put_part_refuses_strangers_expired_uploads_and_bad_part_numbers(harness, tenants) -> None:
    document = make_document(harness, tenants.first_actor)
    started = start_upload(harness, tenants.first_actor, document.id)
    with pytest.raises(AuthorizationDenied):
        harness.service.put_part(actor=tenants.second_actor, upload_id=started.upload.id, part_number=1, data=b"x")
    harness.clock.advance(TTL_PLUS_ONE)
    with pytest.raises(UploadExpired):
        harness.service.put_part(actor=tenants.first_actor, upload_id=started.upload.id, part_number=1, data=b"x")
    fresh = start_upload(harness, tenants.first_actor, make_document(harness, tenants.first_actor).id)
    with pytest.raises(InvalidValue):
        harness.service.put_part(actor=tenants.first_actor, upload_id=fresh.upload.id, part_number=0, data=b"x")
