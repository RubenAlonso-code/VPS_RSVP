"""The deletion domain: one document's deletion state machine and report (package F2-05).

Deletion is asynchronous work governed like ingestion: a request records a tombstone row (the
`document_deletions` state machine), enqueues a `delete_document` job whose delivery is a pointer,
and the worker sweeps the document's data through an idempotent, retry-safe run. This module owns
the vocabulary and the closed transitions; the sweep's steps live in the application service.

Two honesty rules shape it:

- **The tombstone outlives the document.** The document row (and its canonical versions, tokens,
  processing state, references, and uploads) is really deleted; the deletion row is what a client
  polls afterwards.
- **Completed means live removal is done.** Backup expiry is asynchronous and outside this
  machine's reach; the report states that distinction instead of pretending it away.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from app.domain.errors import InvalidValue

__all__ = [
    "DeletionReport",
    "DeletionStatus",
    "DocumentDeletion",
    "assert_transition",
]


class DeletionStatus(StrEnum):
    """The deletion state machine's vocabulary, mirrored by the storage CHECK constraint."""

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


_ALLOWED_TRANSITIONS: dict[DeletionStatus, frozenset[DeletionStatus]] = {
    DeletionStatus.PENDING: frozenset({DeletionStatus.RUNNING}),
    # RUNNING -> RUNNING is the crash-replay path. Mutual exclusion does not live in this row: the
    # job's claim guard (one claim per job, ever) is the single-writer lock, so a re-delivered job
    # re-entering `running` is an honest resume of an idempotent sweep, not a race.
    DeletionStatus.RUNNING: frozenset({DeletionStatus.COMPLETED, DeletionStatus.FAILED, DeletionStatus.RUNNING}),
    # A failed sweep re-enters `running` when its retry policy re-delivers the job (F2-05 scope
    # decision 4: every step tolerates already-deleted state, so the re-run converges).
    DeletionStatus.FAILED: frozenset({DeletionStatus.RUNNING}),
    DeletionStatus.COMPLETED: frozenset(),
}


def assert_transition(current: DeletionStatus, new: DeletionStatus) -> None:
    """Move the deletion state machine, or raise `InvalidValue` on a vocabulary violation."""
    if new not in _ALLOWED_TRANSITIONS[current]:
        raise InvalidValue(f"document deletion state cannot move from {current.value} to {new.value}")


@dataclass(frozen=True, slots=True)
class DeletionReport:
    """What one deletion sweep actually removed, plus what it deliberately did not.

    `objects_deferred` counts stored objects left in place because another reference in the same
    tenant still points at them (reference counting, F2-05 scope decision 2). `backups_pending`
    records the honest distinction: live removal is this sweep's contract, backup expiry is an
    asynchronous downstream process this row can only report about.
    """

    canonical_versions_deleted: int = 0
    tokens_deleted: int = 0
    references_deleted: int = 0
    uploads_deleted: int = 0
    reading_rows_deleted: int = 0
    assessment_rows_deleted: int = 0
    objects_deleted: int = 0
    objects_deferred: int = 0
    backups_pending: bool = True


@dataclass(frozen=True, slots=True)
class ActivityDeletionReport:
    """What one user-level activity wipe removed (F5-06, ADR 0033 D6): per-area counts.

    There is no aggregate cleanup step: insights derive on read (ADR 0031 D1), so removing the
    sources rebuilds them empty by construction.
    """

    documents: int = 0
    reading_rows_deleted: int = 0
    attempts_deleted: int = 0
    calibration_rows_deleted: int = 0


@dataclass(frozen=True, slots=True)
class DocumentDeletion:
    """One document's deletion state: the tombstone row the state machine moves.

    The record exists before the document row dies and survives it; a completed record is
    terminal. `report` is None until a sweep finalizes. `last_error` is bounded operator-facing
    text (the storage layer enforces the same 500-character bound as ingestion's state row).
    """

    document_id: str
    tenant_id: str
    requested_by_user_id: str
    status: DeletionStatus
    report: DeletionReport | None
    last_error: str | None
    last_job_id: str | None
    created_at: datetime
    updated_at: datetime | None

    def __post_init__(self) -> None:
        if self.last_error is not None and len(self.last_error) > 500:
            raise InvalidValue("deletion last_error exceeds 500 characters")
