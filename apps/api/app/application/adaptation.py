"""Append-only adaptation decision log (F8-01, ADR 0043 D9).

The log is the audit substrate for F8-03's explanation and undo: every decision cites its
policy version, evidence, and reasons. Nothing here applies decisions to plans - that is
F8-02's job, gated by the experiment contract (D8).
"""

from app.domain.adaptation import DecisionRecord


class InMemoryDecisionLog:
    """Per-reader append-only storage; callers always receive copies."""

    def __init__(self) -> None:
        self._records: dict[str, list[DecisionRecord]] = {}

    def append(self, reader_key: str, record: DecisionRecord) -> None:
        self._records.setdefault(reader_key, []).append(record)

    def records_for(self, reader_key: str) -> list[DecisionRecord]:
        return list(self._records.get(reader_key, []))
