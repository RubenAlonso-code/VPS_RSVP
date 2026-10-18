"""The export store in dictionaries (F5-06, ADR 0033): one honest row per export.

Rows outlive their objects: `purged` and expired rows stay readable as the audit-facing record of
what was generated and when it stopped being retrievable.
"""

from __future__ import annotations

from app.domain.export import ActivityExport


class InMemoryExportRepository:
    """The whole export store in one dictionary, ordered like the SQL implementation."""

    def __init__(self) -> None:
        self._exports: dict[str, ActivityExport] = {}

    def save(self, export: ActivityExport) -> None:
        self._exports[export.export_id] = export

    def get(self, export_id: str) -> ActivityExport | None:
        return self._exports.get(export_id)

    def for_user(self, tenant_id: str, user_id: str) -> list[ActivityExport]:
        """The user's exports, newest first (their own only — the bundle rule, applied to rows)."""
        rows = [
            export for export in self._exports.values() if export.tenant_id == tenant_id and export.user_id == user_id
        ]
        return sorted(rows, key=lambda export: export.requested_at, reverse=True)
