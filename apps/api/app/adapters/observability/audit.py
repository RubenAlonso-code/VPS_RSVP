"""The audit logs the application writes to.

Every security-relevant refusal is recorded with its real reason, joined to the request by
`request_id`. This is the only place a reason is written, and it is deliberately the only place a reason
can be read: `AuditLog.record` returns nothing, so there is no call path from it into a response.

Two implementations exist behind the same port: `LoggingAuditLog` writes structured log fields, and
`DatabaseAuditLog` writes the durable `audit_events` table (package F1-02, ADR 0011). The durable one
is wired in exactly when the repositories are — an audit trail that outlives the process while the
sessions it audits do not would be the worst of both halves.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy.orm import Session as SqlSession

from app.adapters.sqlalchemy_repos import AuditEventRow
from app.domain.observability import redact_audit_text

if TYPE_CHECKING:
    from sqlalchemy import Engine

    from app.application.ports import Clock, IdGenerator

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
        resource_type: str | None = None,
        resource_id: str | None = None,
    ) -> None:
        extra: dict[str, Any] = {
            "audit_action": action,
            "audit_outcome": outcome,
            # Redaction happens at the entry point (package F1-05 scope decision 2): a reason carrying
            # a presigned URL must be neutralized before it reaches any sink.
            "audit_reason": redact_audit_text(reason),
            "actor_user_id": actor_user_id,
            "tenant_id": tenant_id,
            "request_id": request_id,
            "audit_resource_type": resource_type,
            "audit_resource_id": resource_id,
        }
        self._logger.info("audit", extra=extra)


class DatabaseAuditLog:
    """Writes audit records to the append-only `audit_events` table.

    The row identifier is minted by the injected `IdGenerator`, not by the database: like every other
    external identifier, the opacity guarantee has exactly one implementation (package F1-02 design
    decision 2). The timestamp comes from the injected `Clock` for the same reason the domain never
    reads the wall clock itself.

    A storage failure propagates rather than being swallowed: an audit record that silently vanished
    would defeat the purpose of the log, and `record` returning normally while having written nothing
    would be a lie about the one thing this port exists to make true.
    """

    def __init__(self, engine: Engine, identifiers: IdGenerator, clock: Clock) -> None:
        self._engine = engine
        self._identifiers = identifiers
        self._clock = clock

    def record(
        self,
        *,
        action: str,
        outcome: str,
        reason: str,
        actor_user_id: str | None = None,
        tenant_id: str | None = None,
        request_id: str | None = None,
        resource_type: str | None = None,
        resource_id: str | None = None,
    ) -> None:
        with SqlSession(self._engine) as session:
            session.add(
                AuditEventRow(
                    id=UUID(self._identifiers.new_id()),
                    action=action,
                    outcome=outcome,
                    # Redaction happens at the entry point (package F1-05 scope decision 2): the
                    # `reason` column is Text and would otherwise accept an unbounded, unredacted
                    # string. Resource ids are opaque application-minted ids and need no redaction.
                    reason=redact_audit_text(reason),
                    actor_user_id=UUID(actor_user_id) if actor_user_id is not None else None,
                    tenant_id=UUID(tenant_id) if tenant_id is not None else None,
                    request_id=request_id,
                    resource_type=resource_type,
                    resource_id=resource_id,
                    created_at=self._clock.now(),
                )
            )
            session.commit()
