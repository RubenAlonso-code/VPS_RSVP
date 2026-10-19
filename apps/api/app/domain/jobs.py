"""Asynchronous jobs: the vocabulary, the state machine, and nothing else.

Package F1-04. A job is the durable record of asynchronous work. **PostgreSQL job state is
authoritative** (package scope decision 1): Celery's result backend is a transport detail, and no
application decision ever reads it. Everything a worker, an API endpoint, or an operator needs to know
about a job lives in the `Job` row and is changed only through guarded transitions.

Like `app.domain.uploads`, this module is pure: immutable dataclasses, StrEnum vocabularies, total
functions, and normalizers. Nothing here imports a framework, a broker, or a database driver, and time
is passed in, never read — every `datetime` must be timezone-aware UTC.

Transition authority lives here, not in any caller. `assert_transition` is the single definition of
which status may follow which, so the rule is enforced identically no matter which process — API,
worker, or operator tooling — asks for a change.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from app.domain.errors import InvalidJobState, InvalidValue

# Storage bounds, mirroring the column lengths in migration 0003 so the storage layer rejects exactly
# what the domain rejects. The correlation id is the propagated request id, bounded like the audit
# request column; the idempotency key is caller-supplied and bounded against abuse.
MAX_CORRELATION_ID_LENGTH = 64
MAX_IDEMPOTENCY_KEY_LENGTH = 200
MAX_LAST_ERROR_LENGTH = 2000

# Hard ceiling on `max_attempts` for any single job. The per-type ceilings are a policy question
# (package scope decision 4); this bound only stops one malformed enqueue from asking for a billion.
MAX_ATTEMPTS_CEILING = 100


class JobType(StrEnum):
    """The kinds of asynchronous work the platform runs.

    Open vocabulary by design — new work arrives as a new member plus a migration for the CHECK
    constraint, exactly as `UploadStatus` grew. `diagnostic` is the first real task (package scope
    decision 5): it exercises the full lifecycle end to end without touching user data.
    """

    DIAGNOSTIC = "diagnostic"
    INGEST_DOCUMENT = "ingest_document"
    DELETE_DOCUMENT = "delete_document"
    CORRECT_DOCUMENT = "correct_document"
    EXPORT_ACTIVITY = "export_activity"
    NLP_FEATURES = "nlp_features"
    ENRICH_DOCUMENT = "enrich_document"


class JobStatus(StrEnum):
    """The life of a job.

    `queued`: the row exists and is visible to workers; nothing has run yet. `running`: one worker has
    claimed it. `succeeded`: the work completed. `failed`: an attempt failed and the ceiling is not yet
    exhausted — the service's explicit `retry` operation can re-arm it. `cancelled`: a human or the
    system stopped it deliberately. `dead`: attempts exhausted the ceiling; the explicit dead-letter
    state (package scope decision 4) — the job stops in PostgreSQL, not in a broker-side queue.
    """

    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    DEAD = "dead"


# The statuses from which no further transition is legal. `failed` is terminal in the same sense the
# others are: it cannot be cancelled, claimed, or completed. The one way out — the explicit `retry`
# operation re-arming it to `queued` while attempts remain — is a service-level decision gated by
# `is_retry_eligible`, not a status change any caller can ask for directly.
_TERMINAL_STATUSES = frozenset({JobStatus.SUCCEEDED, JobStatus.FAILED, JobStatus.CANCELLED, JobStatus.DEAD})

# The transition table: the only legal (current, next) pairs. The operational transitions are
# queued->running (claim), running->succeeded, running->failed, running->dead (fail, when the ceiling
# is reached), queued->cancelled and running->cancelled (cancel). `failed->queued` is legal only
# through the service's `retry` operation, which additionally requires attempts to remain under the
# ceiling — a failed job with no attempts left is dead-lettered, never requeued.
_TRANSITIONS: dict[JobStatus, frozenset[JobStatus]] = {
    JobStatus.QUEUED: frozenset({JobStatus.RUNNING, JobStatus.CANCELLED}),
    JobStatus.RUNNING: frozenset({JobStatus.SUCCEEDED, JobStatus.FAILED, JobStatus.DEAD, JobStatus.CANCELLED}),
    JobStatus.FAILED: frozenset({JobStatus.QUEUED}),
    JobStatus.SUCCEEDED: frozenset(),
    JobStatus.CANCELLED: frozenset(),
    JobStatus.DEAD: frozenset(),
}


def normalize_job_type(value: str | JobType) -> JobType:
    """Return the `JobType` for a raw (usually transport-supplied) value, or raise."""
    if isinstance(value, JobType):
        return value
    candidate = value.strip().lower()
    try:
        return JobType(candidate)
    except ValueError as error:
        raise InvalidValue(f"unknown job type {value!r}") from error


def normalize_idempotency_key(value: str) -> str:
    """Return an idempotency key with surrounding whitespace removed, or raise.

    The key is the caller's deduplication handle: the same `(job_type, idempotency_key)` pair always
    collapses onto one job row. It is opaque to the system — any stable, caller-chosen string works —
    but it must exist and must fit storage, because an unkeyed enqueue cannot be made idempotent.
    """
    candidate = value.strip()
    if not candidate or len(candidate) > MAX_IDEMPOTENCY_KEY_LENGTH:
        raise InvalidValue("idempotency key length is out of range")
    return candidate


def normalize_correlation_id(value: str | None) -> str | None:
    """Return a trimmed correlation id, or None when none was supplied.

    The correlation id propagates the request id that caused the job, so logs and audit records can be
    tied back to the caller across the process boundary. Empty means absent, not blank.
    """
    if value is None:
        return None
    candidate = value.strip()
    if not candidate:
        return None
    if len(candidate) > MAX_CORRELATION_ID_LENGTH:
        raise InvalidValue("correlation id length is out of range")
    return candidate


def normalize_max_attempts(value: int) -> int:
    """Return a validated attempt ceiling, or raise."""
    if not 1 <= value <= MAX_ATTEMPTS_CEILING:
        raise InvalidValue(f"max_attempts must be between 1 and {MAX_ATTEMPTS_CEILING}")
    return value


def is_terminal(status: JobStatus) -> bool:
    """Whether no further operational transition is legal from this status.

    Total over the vocabulary. `queued` and `running` are the only non-terminal statuses; a terminal
    job cannot be cancelled, claimed, completed, or failed — `cancelled` in particular must never
    overwrite a terminal state.
    """
    return status in _TERMINAL_STATUSES


def is_retry_eligible(job: Job) -> bool:
    """Whether another attempt may still be scheduled for this job.

    True exactly when the job is `failed` with recorded attempts still under its ceiling. `dead` means
    the ceiling is exhausted (never eligible), `succeeded` and `cancelled` need no retry, `queued` is
    still awaiting its first claim, and a `running` job belongs to the worker holding it. Total over
    every job.
    """
    return job.status is JobStatus.FAILED and job.attempts < job.max_attempts


def assert_transition(current: JobStatus, target: JobStatus) -> None:
    """Raise `InvalidJobState` unless `current -> target` is a legal transition.

    This is the single authority for job state changes (package scope decision 4): the service layer
    calls it before every save, so the rule holds no matter which worker process asks for the change.
    """
    if target not in _TRANSITIONS[current]:
        raise InvalidJobState(f"a job cannot transition from {current.value} to {target.value}")


def truncate_last_error(value: str) -> str:
    """Return a failure message bounded to what storage accepts.

    Errors come from arbitrary failure sites — drivers, parsers, providers — and can be arbitrarily
    large or carry newlines. The job row keeps a bounded, single-line version; the full text belongs to
    the worker's logs, correlated by id, not to the state machine.
    """
    flattened = " ".join(value.split())
    if len(flattened) > MAX_LAST_ERROR_LENGTH:
        return flattened[: MAX_LAST_ERROR_LENGTH - 1] + "\u2026"
    return flattened


@dataclass(frozen=True, slots=True)
class Job:
    """One unit of asynchronous work, and the authoritative state for it.

    `id` is the opaque external identifier, minted by the `IdGenerator` port as everywhere else in this
    codebase. `tenant_id` is None for system jobs that no tenant owns (a lifecycle sweep, for example);
    user-initiated jobs always carry one. `correlation_id` is the propagated request id.

    `attempts` counts recorded failed attempts, incremented when a failure is recorded; `max_attempts`
    is the ceiling after which the job lands in `dead`. `idempotency_key` is unique per job type
    (migration 0003 enforces it in storage too), so duplicate enqueues and duplicate broker deliveries
    collapse onto this one row instead of duplicating work.
    """

    id: str
    job_type: JobType
    status: JobStatus
    attempts: int
    max_attempts: int
    idempotency_key: str
    tenant_id: str | None
    correlation_id: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    last_error: str | None
