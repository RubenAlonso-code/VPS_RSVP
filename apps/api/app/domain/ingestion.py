"""The TXT ingestion domain: processing states, the decode ladder, and input validation (F2-03).

Pure domain: no I/O, no adapters. The ingestion *service* (application layer) owns orchestration;
this module owns the vocabulary and the pure decisions everything else must agree on.

Three decisions with force here (odd/tasks/f2-03-safe-txt-ingestion.md, ADR 0017):

- **Processing state is explicit and additive.** `documents` stays metadata-only (the F1-03
  decision); one `document_processing` row per document carries the pipeline's state machine.
  Transitions are closed: `pending -> processing -> ready | failed`, `failed -> processing` when a
  corrected re-request claims the job again, and `ready -> pending` when *different* bytes are
  submitted for ingestion (the next canonical version). Anything else is a bug, refused loudly.
- **The decode ladder is strict and total, never silently corrupting.** BOM sniffing first (a BOM is
  a declaration, not a guess), then the user-declared charset — an explicit instruction that fails
  loudly when it cannot decode, because silently substituting another codec is exactly the
  corruption the plan forbids — then strict UTF-8, then Latin-1, which is byte-transparent (total
  and reversible) but flagged as a fallback. Probabilistic detection is deliberately absent.
- **Validation happens before any decode.** Declared content type, object size, and streamed-bytes
  integrity (SHA-256 against the object reference) are checked first, so malformed or oversized
  input reaches a stable `failed` state without spending decode or pipeline work.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from app.domain.errors import InvalidValue

# Bounded operator-facing error text: the details belong in logs, the row carries the summary.
MAX_PROCESSING_ERROR_LENGTH = 500

MAX_DECLARED_CHARSET_LENGTH = 32

# The declared-content-type policy: the TXT path ingests only what was declared as plain text.
# Parameters ("text/plain; charset=...") are stripped before this check — the charset parameter is
# advisory only, the decode ladder is authoritative.
TXT_CONTENT_TYPE = "text/plain"
MARKDOWN_CONTENT_TYPE = "text/markdown"
HTML_CONTENT_TYPE = "text/html"
DOCX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
EPUB_CONTENT_TYPE = "application/epub+zip"
PDF_CONTENT_TYPE = "application/pdf"

# The VS2 ingestion set (ADR 0021 + 0022 + 0023 + 0024): closed by decision. A new format is a
# domain change here plus a routed adapter — never an arbitrary accepted string.
INGESTIBLE_CONTENT_TYPES = (
    TXT_CONTENT_TYPE,
    MARKDOWN_CONTENT_TYPE,
    HTML_CONTENT_TYPE,
    DOCX_CONTENT_TYPE,
    EPUB_CONTENT_TYPE,
    PDF_CONTENT_TYPE,
)

# Binary formats bypass the decode ladder entirely: their bytes are the format, not a text encoding
# (ADR 0022 D2). The declared charset is accepted but unused for these types.
BINARY_INGESTIBLE_CONTENT_TYPES = (DOCX_CONTENT_TYPE, EPUB_CONTENT_TYPE, PDF_CONTENT_TYPE)

# Charsets the user may declare for the decode ladder. Deliberately tiny: each entry must be a
# stdlib codec that decodes *strictly* (raises on invalid bytes), so the ladder's failure modes are
# exact. Declared-but-unknown is a validation error, not a fallback.
ALLOWED_DECLARED_CHARSETS = frozenset({"utf-8", "utf-16", "latin-1", "cp1252"})

_BOM_UTF8 = b"\xef\xbb\xbf"
_BOM_UTF16_LE = b"\xff\xfe"
_BOM_UTF16_BE = b"\xfe\xff"


class DocumentProcessingStatus(StrEnum):
    """The life of one document's ingestion pipeline.

    `pending`: requested, the job exists, nothing has run. `processing`: a worker claimed the job.
    `ready`: a canonical version is persisted and validated. `failed`: the last attempt recorded a
    bounded, actionable error; the state is stable and safe — no partial canonical rows exist.
    """

    PENDING = "pending"
    PROCESSING = "processing"
    READY = "ready"
    FAILED = "failed"


_ALLOWED_TRANSITIONS: dict[DocumentProcessingStatus, frozenset[DocumentProcessingStatus]] = {
    DocumentProcessingStatus.PENDING: frozenset(
        {DocumentProcessingStatus.PROCESSING, DocumentProcessingStatus.PENDING}
    ),
    # PROCESSING -> PROCESSING is the resume/crash-replay path. Mutual exclusion does not live in this
    # row: the job's claim guard (one claim per job, ever) is the single-writer lock, so a re-delivered
    # job re-entering `processing` is an honest resume, not a race.
    DocumentProcessingStatus.PROCESSING: frozenset(
        {DocumentProcessingStatus.READY, DocumentProcessingStatus.FAILED, DocumentProcessingStatus.PROCESSING}
    ),
    DocumentProcessingStatus.FAILED: frozenset({DocumentProcessingStatus.PROCESSING, DocumentProcessingStatus.PENDING}),
    # A new ingestion request with different bytes starts the machine over; and a re-delivered job may
    # run against a ready state — the content-addressed dedup decides whether it does anything.
    DocumentProcessingStatus.READY: frozenset({DocumentProcessingStatus.PENDING, DocumentProcessingStatus.PROCESSING}),
}


@dataclass(frozen=True, slots=True)
class DocumentProcessing:
    """One document's ingestion state, the row the state machine moves.

    `declared_charset` is the user's correction path: a failed Latin-1 fallback can be re-requested
    with an explicit charset, which the decode ladder honors before its own rungs. `last_error` is
    bounded operator-facing text. `last_job_id` links the state to the job that produced it; it is a
    plain column, not a foreign key, so job rows can be pruned without touching document state.
    """

    document_id: str
    tenant_id: str
    status: DocumentProcessingStatus
    declared_charset: str | None = None
    last_error: str | None = None
    last_job_id: str | None = None
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.last_error is not None and len(self.last_error) > MAX_PROCESSING_ERROR_LENGTH:
            raise ValueError(f"last_error exceeds {MAX_PROCESSING_ERROR_LENGTH} characters")
        if self.declared_charset is not None and self.declared_charset.lower() not in ALLOWED_DECLARED_CHARSETS:
            raise ValueError(
                f"declared charset {self.declared_charset!r} is not one of {sorted(ALLOWED_DECLARED_CHARSETS)}"
            )


def assert_transition(current: DocumentProcessingStatus, new: DocumentProcessingStatus) -> None:
    """Refuse any transition outside the closed vocabulary, naming both states."""
    if new not in _ALLOWED_TRANSITIONS[current]:
        raise InvalidValue(f"document processing state cannot move from {current.value} to {new.value}")


@dataclass(frozen=True, slots=True)
class DecodedText:
    """The decode ladder's verdict: text, which rung produced it, and how honest that rung is.

    `fallback_latin1` True means the bytes were not valid UTF-8 and no declaration covered them, so
    Latin-1 rendered them byte-transparently: reversible, but the *characters* may not be what the
    author meant. That flag is the user-correction signal — a re-request with `declared_charset`
    set re-decodes honestly.
    """

    text: str
    encoding: str
    bom_sniffed: bool = False
    declared_charset_used: bool = False
    fallback_latin1: bool = False


def decode_original(data: bytes, declared_charset: str | None = None) -> DecodedText:
    """Decode the immutable original through the strict ladder (BOM -> declared -> UTF-8 -> Latin-1).

    Total over any input: the Latin-1 rung decodes every byte sequence, so decoding itself never
    fails. Honesty lives in the flags, not in silent success. A declared charset that cannot decode
    the bytes raises — the user's explicit instruction wins over any guess.
    """
    if declared_charset is not None:
        codec = declared_charset.lower()
        if codec not in ALLOWED_DECLARED_CHARSETS:
            raise InvalidValue(
                f"declared charset {declared_charset!r} is not one of {sorted(ALLOWED_DECLARED_CHARSETS)}"
            )
        try:
            return DecodedText(text=data.decode(codec), encoding=codec, declared_charset_used=True)
        except UnicodeDecodeError as error:
            raise InvalidValue(
                f"declared charset {codec!r} cannot decode the original bytes ({error}); "
                "correct the declaration instead of guessing"
            ) from error

    if data.startswith(_BOM_UTF8):
        return DecodedText(text=data.decode("utf-8-sig"), encoding="utf-8-sig", bom_sniffed=True)
    if data.startswith(_BOM_UTF16_LE) or data.startswith(_BOM_UTF16_BE):
        return DecodedText(text=data.decode("utf-16"), encoding="utf-16", bom_sniffed=True)
    try:
        return DecodedText(text=data.decode("utf-8"), encoding="utf-8")
    except UnicodeDecodeError:
        return DecodedText(text=data.decode("latin-1"), encoding="latin-1", fallback_latin1=True)


def is_binary_content_type(content_type: str) -> bool:
    """Whether the declared media type must bypass the decode ladder and reach a binary extractor."""
    normalized = content_type.split(";", 1)[0].strip().lower()
    return normalized in BINARY_INGESTIBLE_CONTENT_TYPES


def assert_ingestible_content_type(content_type: str) -> str:
    """Accept only the closed VS2 set of declared media types; anything else is a validation error."""
    normalized = content_type.split(";", 1)[0].strip().lower()
    if normalized not in INGESTIBLE_CONTENT_TYPES:
        accepted = ", ".join(INGESTIBLE_CONTENT_TYPES)
        raise InvalidValue(f"content type {content_type!r} is not ingestible; the accepted set is: {accepted}")
    return normalized


def assert_ingestible_size(size_bytes: int, *, max_bytes: int) -> int:
    """Refuse objects outside the ingestion size bound, before any byte is streamed."""
    if size_bytes <= 0:
        raise InvalidValue(f"object size {size_bytes} is not ingestible (must be positive)")
    if size_bytes > max_bytes:
        raise InvalidValue(f"object size {size_bytes} exceeds the ingestion bound {max_bytes}")
    return size_bytes


def stream_sha256(chunks: Iterator[bytes]) -> str:
    """Hash streamed chunks without ever holding the object whole."""
    digest = hashlib.sha256()
    for chunk in chunks:
        digest.update(chunk)
    return digest.hexdigest()
