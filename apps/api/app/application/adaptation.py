"""Adaptive timing control loop (F8-02, ADR 0044) on top of the adaptation boundary.

The store owns cooldown bookkeeping (D4): `last_change_at` moves only when a decision
actually changes the target (increase/decrease), and callers cannot forge it. The F8-01
log stays as the audit substrate for F8-03; the store adds the loop state the controller
needs: checkpoint progress, cooldown source, and append-only per-reader records.
"""

from dataclasses import dataclass, field
from datetime import datetime

from app.domain.adaptation import DecisionAction, DecisionRecord


class InMemoryDecisionLog:
    """Per-reader append-only storage; callers always receive copies (F8-01 D9)."""

    def __init__(self) -> None:
        self._records: dict[str, list[DecisionRecord]] = {}

    def append(self, reader_key: str, record: DecisionRecord) -> None:
        self._records.setdefault(reader_key, []).append(record)

    def records_for(self, reader_key: str) -> list[DecisionRecord]:
        return list(self._records.get(reader_key, []))


@dataclass
class _ReaderState:
    """One reader's loop state: checkpoint progress, cooldown source, and decisions."""

    last_index: int | None = None
    last_change_at: datetime | None = None
    records: list[DecisionRecord] = field(default_factory=list)


class DecisionStore:
    """Per-reader loop state for the controller: checkpoint index, cooldown, records (D4)."""

    def __init__(self) -> None:
        self._state: dict[str, _ReaderState] = {}

    def _reader(self, reader_key: str) -> _ReaderState:
        return self._state.setdefault(reader_key, _ReaderState())

    def last_checkpoint_index(self, reader_key: str) -> int | None:
        return self._reader(reader_key).last_index

    def last_change_at(self, reader_key: str) -> datetime | None:
        return self._reader(reader_key).last_change_at

    def commit(self, reader_key: str, checkpoint_index: int, record: DecisionRecord) -> None:
        """Append the record and advance the loop state; only target changes move the cooldown."""
        reader = self._reader(reader_key)
        reader.last_index = checkpoint_index
        if record.action in (DecisionAction.INCREASE, DecisionAction.DECREASE):
            reader.last_change_at = record.at
        reader.records.append(record)

    def records_for(self, reader_key: str) -> list[DecisionRecord]:
        return list(self._reader(reader_key).records)
