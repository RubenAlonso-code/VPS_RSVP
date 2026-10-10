"""Documents, uploads, and object references.

Package F1-03. A document is tenant- and user-owned metadata; an upload is the resumable act of getting
the document's original bytes into private storage; an object reference is the durable record of where
those bytes ended up and what they hash to. Immutable dataclasses with no behaviour that needs I/O, in
the same style as `app.domain.identity`: everything a caller must know is a field or a total function of
the fields.

Key convention (package F1-03 scope decision 4): every object an upload touches lives under
`tenants/{tenant_id}/uploads/{upload_id}/`, so storage-level layout mirrors the authorization boundary.
The helpers below are the single definition of that layout — API endpoints, the cleanup job, and the
storage adapters all derive keys from them, so no caller hardcodes a path and the convention cannot
drift between them.

Time is passed in, never read here. Every `datetime` the domain receives must be timezone-aware UTC.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from app.domain.errors import InvalidValue

# The last part number an S3-compatible multipart upload accepts. Enforced here so a caller cannot
# probe the adapter with arbitrary integers.
MAX_PART_NUMBER = 10000

# Storage bound for a `title`, mirroring MAX_DISPLAY_NAME_LENGTH in `app.domain.identity`: long enough
# for any real document name, short enough that a megabyte of "title" is refused before storage.
MAX_TITLE_LENGTH = 200

MAX_CONTENT_TYPE_LENGTH = 255


class UploadStatus(StrEnum):
    """The life of an upload.

    `pending` exists for the moment a row exists but storage has not confirmed the multipart upload;
    the current create path confirms storage first and inserts directly as `awaiting_parts`, so
    `pending` is vocabulary with no producer yet, kept because the CHECK constraint mirrors the domain
    vocabulary and not merely the states today's code visits.
    """

    PENDING = "pending"
    AWAITING_PARTS = "awaiting_parts"
    COMPLETED = "completed"
    ABORTED = "aborted"
    EXPIRED = "expired"


def normalize_title(value: str) -> str:
    """Return a document title with surrounding whitespace removed, or raise."""
    candidate = value.strip()
    if not candidate or len(candidate) > MAX_TITLE_LENGTH:
        raise InvalidValue("title length is out of range")
    if any(character in candidate for character in ("\n", "\r", "\t")):
        raise InvalidValue("title must not contain control whitespace")
    return candidate


def normalize_content_type(value: str) -> str:
    """Return a lower-cased trimmed media type, or raise."""
    candidate = value.strip().lower()
    if not candidate or len(candidate) > MAX_CONTENT_TYPE_LENGTH:
        raise InvalidValue("content type length is out of range")
    if "/" not in candidate or any(character.isspace() for character in candidate):
        raise InvalidValue("content type must be a media type")
    return candidate


def assert_valid_part_number(value: int) -> int:
    """Return the part number, or raise when it is outside what multipart storage accepts."""
    if not 1 <= value <= MAX_PART_NUMBER:
        raise InvalidValue(f"part number must be between 1 and {MAX_PART_NUMBER}")
    return value


def upload_prefix(tenant_id: str, upload_id: str) -> str:
    """The key prefix every object of one upload lives under.

    This is the layout authorization mirrors: everything a given upload can create or destroy is inside
    its tenant's prefix and its own upload prefix, and nothing else is. Cleanup deletes by prefix for
    exactly this reason — the prefix is the blast radius.
    """
    return f"tenants/{tenant_id}/uploads/{upload_id}"


def upload_object_key(tenant_id: str, upload_id: str) -> str:
    """The key of the assembled original for one upload."""
    return f"{upload_prefix(tenant_id, upload_id)}/original"


def format_part_numbers(part_numbers: tuple[int, ...]) -> str:
    """Serialize part numbers for storage as an ordered comma-separated list."""
    return ",".join(str(number) for number in part_numbers)


def parse_part_numbers(stored: str | None) -> tuple[int, ...]:
    """Parse a stored part-number list back into ordered integers.

    An empty or absent value means "no parts recorded", which is the state of every upload that has not
    completed. A malformed stored value is a storage-layer corruption and raises rather than being
    silently truncated.
    """
    if not stored:
        return ()
    try:
        return tuple(int(piece) for piece in stored.split(","))
    except ValueError as error:
        raise ValueError(f"stored part numbers {stored!r} are not a comma-separated integer list") from error


@dataclass(frozen=True, slots=True)
class Document:
    """A tenant- and user-owned document: metadata only, until canonical versions arrive (F2).

    The `id` is the opaque external identifier, minted by the `IdGenerator` port exactly as in the
    identity domain; nothing about it reveals creation order or neighbours.
    """

    id: str
    tenant_id: str
    owner_user_id: str
    title: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class Upload:
    """A resumable multipart upload of one document's original bytes.

    `storage_upload_id` is the identifier the storage adapter assigned to the server-side multipart
    upload; it is storage's vocabulary, not the API's, and is needed to resume, complete, or abort.
    `expires_at` is decided by the use case from the `Clock` port — never from the wall clock — so a
    test can move time deterministically.
    """

    id: str
    tenant_id: str
    document_id: str
    owner_user_id: str
    status: UploadStatus
    content_type: str
    expected_size_bytes: int
    bytes_received: int
    part_numbers: tuple[int, ...]
    storage_upload_id: str | None
    created_at: datetime
    expires_at: datetime
    completed_at: datetime | None

    def is_expired_at(self, moment: datetime) -> bool:
        """Whether this upload has passed its expiry at `moment`."""
        return moment >= self.expires_at

    def is_active(self) -> bool:
        """Whether this upload can still receive parts or be completed."""
        return self.status in (UploadStatus.PENDING, UploadStatus.AWAITING_PARTS)


@dataclass(frozen=True, slots=True)
class ObjectReference:
    """Where an original lives in private storage and what it hashes to.

    One row per stored object. `sha256_hex` is computed by streaming the assembled object in fixed-size
    chunks — the API never holds a whole file in memory (package F1-03 scope decision 6). `upload_id`
    and `document_id` are nullable because an object reference may outlive its upload row's usefulness
    while remaining reachable through its document; both links are recorded when they exist.
    """

    id: str
    tenant_id: str
    bucket: str
    key: str
    size_bytes: int
    content_type: str
    sha256_hex: str
    upload_id: str | None
    document_id: str | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class CommittedPart:
    """One part the client reports as uploaded, with the ETag storage returned for it."""

    part_number: int
    etag: str


@dataclass(frozen=True, slots=True)
class StoredObjectInfo:
    """What a head/existence check knows about a stored object."""

    size_bytes: int
    content_type: str | None
    etag: str | None
