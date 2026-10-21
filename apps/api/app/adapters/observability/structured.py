"""The structured event log (F9-02, ADR 0048 D1/D2).

One vocabulary for the operational events a pilot needs to trace, with a fixed field allowlist:
`StructuredLogger.event` refuses unknown fields loudly instead of silently dropping them, because
a silent drop would hide exactly the drift the allowlist exists to prevent. Free text only
travels through `detail`, which the shared redactor (`redact_audit_text`, the audit trail's own
path) neutralizes — signed URLs, bearer tokens, credential assignments — and bounds.
"""

from __future__ import annotations

import logging

from app.domain.observability import redact_audit_text

# The fields an event may carry. Every addition is a deliberate contract change, reviewed as such:
# content-bearing fields (document text, prompts, model answers, payloads) have no entry here and
# must never get one — that exclusion is the structural half of the redaction guarantee.
LOG_FIELDS = frozenset(
    {
        "event",
        "request_id",
        "job_id",
        "job_type",
        "attempt",
        "status",
        "duration_ms",
        "outcome",
        "actor_user_id",
        "tenant_id",
        "resource_type",
        "resource_id",
        "detail",
    }
)

# `detail` carries reason-like strings, not content: the same ceiling class the audit reason and
# the job `last_error` columns use, tight enough to keep a log line a log line.
MAX_DETAIL_LENGTH = 512

_EVENT_LOGGER_NAME = "rsvp.events"


class StructuredLogger:
    """Emits operational events as allowlisted structured log fields."""

    def __init__(self, logger: logging.Logger | None = None) -> None:
        self._logger = logger if logger is not None else logging.getLogger(_EVENT_LOGGER_NAME)

    def event(self, event: str, **fields: object) -> None:
        """Emit one event; unknown field names raise instead of dropping."""
        unknown = set(fields) - LOG_FIELDS
        if unknown:
            raise ValueError(
                f"structured log fields are allowlisted; refused: {sorted(unknown)}. "
                "Adding a field is a contract change — extend LOG_FIELDS deliberately, or carry "
                "the value in the redacted, bounded `detail`."
            )
        extra: dict[str, object] = {"event": event}
        for name, value in fields.items():
            extra[name] = redact_audit_text(str(value)) if name == "detail" else value
        self._logger.info("event", extra=extra)
