"""In-memory audit log, for tests.

It records rather than prints, so a test can assert what a denial said and to whom. That matters: the
reason must exist somewhere, and the only honest way to show it exists only here is to assert both that
this log has it and that the response does not.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class AuditRecord:
    """One recorded event.

    `resource_type` and `resource_id` mirror the port's optional resource context (package F1-05 scope
    decision 1). Unlike the durable and logging adapters, this recorder keeps `reason` verbatim: tests
    assert on the real reason text, and the redaction guarantee is pinned against the adapters that
    write somewhere durable, not against the test double.
    """

    action: str
    outcome: str
    reason: str
    actor_user_id: str | None
    tenant_id: str | None
    request_id: str | None
    resource_type: str | None = None
    resource_id: str | None = None


class RecordingAuditLog:
    """An audit log that keeps every record in memory."""

    def __init__(self) -> None:
        self._records: list[AuditRecord] = []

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
        self._records.append(
            AuditRecord(
                action=action,
                outcome=outcome,
                reason=reason,
                actor_user_id=actor_user_id,
                tenant_id=tenant_id,
                request_id=request_id,
                resource_type=resource_type,
                resource_id=resource_id,
            )
        )

    @property
    def records(self) -> tuple[AuditRecord, ...]:
        """Every record, oldest first."""
        return tuple(self._records)

    def reasons_for(self, action: str) -> list[str]:
        """The reasons recorded for one action, oldest first."""
        return [record.reason for record in self._records if record.action == action]

    def outcomes_for(self, action: str) -> list[str]:
        """The outcomes recorded for one action, oldest first."""
        return [record.outcome for record in self._records if record.action == action]
