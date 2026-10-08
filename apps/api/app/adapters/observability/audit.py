"""The audit log the application writes to.

Every security-relevant refusal is recorded with its real reason, joined to the request by
`request_id`. This is the only place a reason is written, and it is deliberately the only place a reason
can be read: `AuditLog.record` returns nothing, so there is no call path from it into a response.
"""

from __future__ import annotations

import logging
from typing import Any

AUDIT_LOGGER_NAME = "rsvp.audit"


class LoggingAuditLog:
    """Writes audit records as structured log fields."""

    def __init__(self, logger: logging.Logger | None = None) -> None:
        self._logger = logger if logger is not None else logging.getLogger(AUDIT_LOGGER_NAME)

    def record(
        self,
        *,
        action: str,
        outcome: str,
        reason: str,
        actor_user_id: str | None = None,
        tenant_id: str | None = None,
        request_id: str | None = None,
    ) -> None:
        extra: dict[str, Any] = {
            "audit_action": action,
            "audit_outcome": outcome,
            "audit_reason": reason,
            "actor_user_id": actor_user_id,
            "tenant_id": tenant_id,
            "request_id": request_id,
        }
        self._logger.info("audit", extra=extra)
