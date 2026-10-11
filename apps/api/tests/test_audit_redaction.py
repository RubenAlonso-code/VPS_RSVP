"""Audit-text redaction: the guarantee that free text is neutralized before it is written.

`redact_audit_text` (package F1-05 scope decision 2) is where untrusted free text becomes safe to
store: presigned-URL query strings are neutralized, control whitespace is flattened, and length is
bounded. The unit tests pin each step of that contract; the adapter and service tests prove it holds
at the entry points that actually write — `LoggingAuditLog`'s structured fields and an audit reason a
use case composes out of caller input.
"""

from __future__ import annotations

import logging

from app.adapters.memory.identity import CountingIdGenerator, FixedClock
from app.adapters.memory.jobs import InMemoryJobPublisher, InMemoryJobRepository
from app.adapters.observability.audit import LoggingAuditLog
from app.application.jobs import JobService
from app.domain.observability import MAX_AUDIT_REASON_LENGTH, redact_audit_text
from tests.helpers import BASE_TIME

# A realistic presigned PUT URL: the signature in the query is the bearer capability that must never
# survive into any audit sink.
PRESIGNED_URL = (
    "https://garage:9000/rsvp-private/documents/doc-123/original"
    "?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Signature=deadbeefcafe&X-Amz-Credential=secretkey/20261008"
)
PRESIGNED_SIGNATURE = "deadbeefcafe"


# --------------------------------------------------------------------- the redaction contract


def test_a_presigned_url_query_is_neutralized() -> None:
    redacted = redact_audit_text(f"upload failed for {PRESIGNED_URL}")
    assert PRESIGNED_SIGNATURE not in redacted
    assert "secretkey" not in redacted
    # Scheme, host, and path survive so the record stays investigable; only the query is cut.
    assert "https://garage:9000/rsvp-private/documents/doc-123/original?<redacted>" in redacted


def test_a_url_without_a_query_passes_through_untouched() -> None:
    url = "https://garage:9000/rsvp-private/documents/doc-123/original"
    assert redact_audit_text(f"object stored at {url}") == f"object stored at {url}"


def test_control_whitespace_is_flattened_to_single_spaces() -> None:
    redacted = redact_audit_text("line one\nline two\ttabbed\r\nlast")
    assert redacted == "line one line two tabbed last"


def test_length_is_bounded_with_the_shared_ellipsis_convention() -> None:
    redacted = redact_audit_text("x" * (MAX_AUDIT_REASON_LENGTH * 2))
    assert len(redacted) == MAX_AUDIT_REASON_LENGTH
    assert redacted.endswith("\u2026")


def test_redaction_never_raises() -> None:
    assert redact_audit_text("") == ""
    assert redact_audit_text("?\n\t") == "?"


# --------------------------------------------------------------------- the write-side guarantees


def test_the_logging_audit_log_writes_the_redacted_reason(caplog) -> None:
    logger = logging.getLogger("test.audit.redaction")
    audit = LoggingAuditLog(logger=logger)
    with caplog.at_level(logging.INFO, logger="test.audit.redaction"):
        audit.record(
            action="enqueue_job",
            outcome="failed",
            reason=f"job job-1 queued but publish failed: {PRESIGNED_URL}",
        )

    record = caplog.records[-1]
    assert record.audit_reason.startswith("job job-1 queued but publish failed: ")
    assert PRESIGNED_SIGNATURE not in record.audit_reason
    assert "secretkey" not in record.audit_reason
    # The message itself is the fixed word "audit"; the reason travels only in the redacted field.
    assert PRESIGNED_SIGNATURE not in record.getMessage()


def test_a_presigned_url_a_service_caller_puts_in_an_audit_reason_comes_out_redacted(caplog) -> None:
    """The service-level path: a caller-supplied reason reaching an audit sink arrives neutralized."""
    logger = logging.getLogger("test.audit.service")
    audit = LoggingAuditLog(logger=logger)
    service = JobService(
        jobs=InMemoryJobRepository(),
        publisher=InMemoryJobPublisher(),
        identifiers=CountingIdGenerator(prefix="job"),
        clock=FixedClock(BASE_TIME),
        audit=audit,
    )
    job = service.enqueue(job_type="diagnostic", idempotency_key="with-url")
    with caplog.at_level(logging.INFO, logger="test.audit.service"):
        service.cancel(job_id=job.id, reason=f"operator stopped it; retry URL {PRESIGNED_URL}")

    record = caplog.records[-1]
    assert record.audit_action == "cancel_job"
    assert PRESIGNED_SIGNATURE not in record.audit_reason
    assert "secretkey" not in record.audit_reason
    assert "?<redacted>" in record.audit_reason
