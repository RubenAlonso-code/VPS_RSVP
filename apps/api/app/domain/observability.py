"""Audit-text redaction: where untrusted free text becomes safe to store.

Package F1-05 scope decision 2. The plan's risk note (never place document text, credentials, or
signed URLs in event payloads or audit logs) is enforced where the strings enter, not hoped away
downstream: `AuditLog.record` implementations run `redact_audit_text` over free-text fields before
anything is written.

The helper never raises. A redaction failure during the recording of a failure would lose the record
itself, so every step degrades: URL query strings are neutralized, control whitespace is flattened,
and length is bounded with the same ellipsis convention `truncate_last_error` uses.
"""

from __future__ import annotations

import re

# The application-level bound for free-text audit reasons. The durable `audit_events.reason` column is
# `Text` and accepts anything, so the bound is enforced here instead — one convention for bounded free
# text in this codebase, the same ceiling the job `last_error` column enforces in the domain
# (`MAX_LAST_ERROR_LENGTH` in `app.domain.jobs`).
MAX_AUDIT_REASON_LENGTH = 2000

# An http(s) URL followed by its query string, inside one whitespace-delimited token. Presigned URLs
# are bearer capabilities whose entire authority lives in the query string (AWS `X-Amz-Signature`,
# S3-compatible equivalents), so cutting the query neutralizes the capability while keeping enough of
# the URL — scheme, host, path — to make the record investigable.
_URL_WITH_QUERY = re.compile(r"(https?://[^\s?]*)\?[^\s]*")

_REDACTED_QUERY_SUFFIX = r"\1?<redacted>"

_ELLIPSIS = "\u2026"


def redact_audit_text(value: str) -> str:
    """Return a storage-safe version of a free-text audit field.

    In order, before anything else:

    1. Every `http://` or `https://` URL that carries a query string has the query replaced with
       `?<redacted>`, removing signatures, credentials, and other bearer material a URL might carry.
    2. Control whitespace (newlines, tabs, and their whitespace relatives) is flattened to single
       spaces — the same characters `normalize_title` refuses, flattened rather than refused because
       this helper must never raise.
    3. The result is bounded to `MAX_AUDIT_REASON_LENGTH` with a trailing ellipsis when longer.

    Resource identifiers (`resource_type`, `resource_id`) are opaque application-minted ids and do not
    pass through this helper; only free text does.
    """
    candidate = _URL_WITH_QUERY.sub(_REDACTED_QUERY_SUFFIX, value)
    candidate = " ".join(candidate.split())
    if len(candidate) > MAX_AUDIT_REASON_LENGTH:
        return candidate[: MAX_AUDIT_REASON_LENGTH - 1] + _ELLIPSIS
    return candidate
