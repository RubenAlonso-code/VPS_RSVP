"""Job use cases: enqueue with idempotency, the guarded lifecycle, and queries.

Package F1-04. The security-relevant rule of this module is that **every state change goes through a
guard**: each operation resolves the job's current status, asks the domain whether the transition is
legal, and only then saves. No caller — API endpoint, worker task, or operator tool — can move a job
somewhere the state machine forbids, because the guard lives here and nowhere else (package scope
decision 4).

Idempotency (package scope decision 3): the same `(job_type, idempotency_key)` always returns the same
job. The row is inserted BEFORE the publish call, so a broker failure leaves a visible `queued` row
rather than a phantom job — the caller sees the publish failure, and a later enqueue with the same key
collapses onto the existing row instead of duplicating the work.

The cancel-vs-complete race is resolved here, by ordering: whoever transitions first wins the row, and
a `cancel` arriving after a terminal state is a recorded noop, never an overwrite.

Time comes from the `Clock` port and nothing else, and every transition is audited — enqueues, claims,
completions, failures, retries, cancels, and refusals all leave a record with their real reason.
"""

from __future__ import annotations

import logging
from dataclasses import replace

from app.application.ports import (
    AuditLog,
    Clock,
    IdGenerator,
    JobProgressBus,
    JobPublisher,
    JobRepository,
)
from app.domain.authorization import Actor
from app.domain.errors import AuthorizationDenied, InvalidJobState, InvalidValue
from app.domain.jobs import (
    Job,
    JobStatus,
    JobType,
    assert_transition,
    is_retry_eligible,
    is_terminal,
    normalize_correlation_id,
    normalize_idempotency_key,
    normalize_job_type,
    normalize_max_attempts,
    truncate_last_error,
)
from app.domain.progress import JobProgressEvent

# Progress broadcasts are best-effort: a failed publish is logged here and never fails the transition.
PROGRESS_LOGGER_NAME = "rsvp.jobs.progress"

# The default attempt ceiling. A per-type ceiling arrives with the types that need one (package scope
# decision 4); until then every job gets this, overridable per enqueue.
DEFAULT_MAX_ATTEMPTS = 3


class JobService:
    """Enqueue, claim, complete, fail, retry, and cancel jobs; plus the queries callers need."""

    def __init__(
        self,
        *,
        jobs: JobRepository,
        publisher: JobPublisher,
        identifiers: IdGenerator,
        clock: Clock,
        audit: AuditLog,
        default_max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        progress: JobProgressBus | None = None,
    ) -> None:
        self._jobs = jobs
        self._publisher = publisher
        self._identifiers = identifiers
        self._clock = clock
        self._audit = audit
        self._default_max_attempts = normalize_max_attempts(default_max_attempts)
        # Optional progress bus (package F1-05): None keeps existing compositions and tests unchanged.
        self._progress = progress

    # ------------------------------------------------------------------ enqueue

    def enqueue(
        self,
        *,
        job_type: str | JobType,
        idempotency_key: str,
        tenant_id: str | None = None,
        correlation_id: str | None = None,
        max_attempts: int | None = None,
        request_id: str | None = None,
    ) -> Job:
        """Queue a job, or return the job an earlier enqueue already created for the same key.

        The idempotency contract: one `(job_type, idempotency_key)` pair is exactly one job, ever. The
        lookup runs first, so a repeat caller gets the existing row — whatever state it is now in —
        instead of a duplicate. A concurrent enqueue that slips past the lookup is caught by the
        storage-level unique index and collapsed the same way. Collapsing onto a job that is still
        `queued` republishes it, which is both harmless (duplicate delivery is refused by the guards,
        not duplicated into work) and the recovery path for a publish failure.

        The row is inserted before the publish (package scope decision 3): if the broker rejects the
        publish, the audit log records it and the error propagates, but the `queued` row stays visible.
        The caller knows the job was accepted and not delivered, and can simply retry the enqueue — the
        idempotency key turns that retry into a collapse onto the same row, not a second job.
        """
        resolved_type = normalize_job_type(job_type)
        key = normalize_idempotency_key(idempotency_key)
        correlation = normalize_correlation_id(correlation_id)
        ceiling = normalize_max_attempts(max_attempts if max_attempts is not None else self._default_max_attempts)

        existing = self._jobs.find_by_idempotency_key(resolved_type, key)
        if existing is not None:
            return self._collapsed(existing, request_id=request_id)

        now = self._clock.now()
        job = Job(
            id=self._identifiers.new_id(),
            job_type=resolved_type,
            status=JobStatus.QUEUED,
            attempts=0,
            max_attempts=ceiling,
            idempotency_key=key,
            tenant_id=tenant_id,
            correlation_id=correlation,
            created_at=now,
            started_at=None,
            finished_at=None,
            last_error=None,
        )
        try:
            self._jobs.add(job)
        except ValueError:
            # Lost a race against a concurrent enqueue with the same key: the unique index is the
            # authority, and the winner's row is the answer for both callers.
            existing = self._jobs.find_by_idempotency_key(resolved_type, key)
            if existing is None:
                raise
            return self._collapsed(existing, request_id=request_id)

        self._audit.record(
            action="enqueue_job",
            outcome="allowed",
            reason="job queued",
            tenant_id=tenant_id,
            request_id=request_id,
            resource_type="job",
            resource_id=job.id,
        )
        try:
            self._publisher.publish(job)
        except Exception as error:
            # Row first, publish second: the queued row survives this failure on purpose.
            self._audit.record(
                action="enqueue_job",
                outcome="failed",
                reason=f"job {job.id} queued but publish failed: {error}",
                tenant_id=tenant_id,
                request_id=request_id,
                resource_type="job",
                resource_id=job.id,
            )
            raise
        return job

    # ------------------------------------------------------------------ lifecycle

    def claim(self, *, job_id: str, request_id: str | None = None) -> Job:
        """Move a queued job to `running`: the start of one attempt, by the worker that will run it."""
        job = self._existing(job_id, action="claim_job", request_id=request_id)
        self._guard(job, JobStatus.RUNNING, action="claim_job", request_id=request_id)
        claimed = replace(job, status=JobStatus.RUNNING, started_at=self._clock.now())
        self._jobs.save(claimed)
        self._audit.record(
            action="claim_job",
            outcome="allowed",
            reason="job claimed for processing",
            tenant_id=job.tenant_id,
            request_id=request_id,
            resource_type="job",
            resource_id=job.id,
        )
        self._emit_progress(claimed)
        return claimed

    def succeed(self, *, job_id: str, request_id: str | None = None) -> Job:
        """Move a running job to `succeeded`: its work completed."""
        job = self._existing(job_id, action="succeed_job", request_id=request_id)
        self._guard(job, JobStatus.SUCCEEDED, action="succeed_job", request_id=request_id)
        completed = replace(job, status=JobStatus.SUCCEEDED, finished_at=self._clock.now())
        self._jobs.save(completed)
        self._audit.record(
            action="succeed_job",
            outcome="allowed",
            reason="job completed",
            tenant_id=job.tenant_id,
            request_id=request_id,
            resource_type="job",
            resource_id=job.id,
        )
        self._emit_progress(completed)
        return completed

    def fail(self, *, job_id: str, error: str, request_id: str | None = None) -> Job:
        """Record a failed attempt: `dead` when the ceiling is reached, `failed` otherwise.

        The attempt count is recorded here (package requirement), and the ceiling decision is made in
        the same breath: a job that has used up its `max_attempts` lands in `dead` — the explicit
        dead-letter state in PostgreSQL — and never returns; a job with attempts to spare lands in
        `failed`, from which only the explicit `retry` operation can re-arm it.
        """
        job = self._existing(job_id, action="fail_job", request_id=request_id)
        attempts = job.attempts + 1
        target = JobStatus.DEAD if attempts >= job.max_attempts else JobStatus.FAILED
        self._guard(job, target, action="fail_job", request_id=request_id)
        failed = replace(
            job,
            status=target,
            attempts=attempts,
            last_error=truncate_last_error(self._failure_message(error)),
            finished_at=self._clock.now(),
        )
        self._jobs.save(failed)
        self._audit.record(
            action="fail_job",
            outcome="allowed",
            reason=f"attempt {attempts} of {job.max_attempts} failed; job is {target}",
            tenant_id=job.tenant_id,
            request_id=request_id,
            resource_type="job",
            resource_id=job.id,
        )
        self._emit_progress(failed)
        return failed

    def retry(self, *, job_id: str, request_id: str | None = None) -> Job:
        """Re-arm a failed job whose ceiling is not yet exhausted: `failed -> queued`.

        This is the only way out of `failed`, and it is explicit rather than automatic on purpose
        (package scope decision 4): the worker decides when a retry is scheduled — with backoff and
        jitter — and the service decides whether one is allowed at all. A job with no attempts left is
        `dead` long before this could be called, so the guard below is the ceiling's enforcement point.
        """
        job = self._existing(job_id, action="retry_job", request_id=request_id)
        if not is_retry_eligible(job):
            self._audit.record(
                action="retry_job",
                outcome="denied",
                reason=f"job is {job.status} with {job.attempts} of {job.max_attempts} attempts recorded",
                tenant_id=job.tenant_id,
                request_id=request_id,
                resource_type="job",
                resource_id=job.id,
            )
            raise InvalidJobState("job is not eligible for retry")
        self._guard(job, JobStatus.QUEUED, action="retry_job", request_id=request_id)
        requeued = replace(job, status=JobStatus.QUEUED, started_at=None, finished_at=None)
        self._jobs.save(requeued)
        self._audit.record(
            action="retry_job",
            outcome="allowed",
            reason="failed job requeued for another attempt",
            tenant_id=job.tenant_id,
            request_id=request_id,
            resource_type="job",
            resource_id=job.id,
        )
        self._emit_progress(requeued)
        return requeued

    def cancel(self, *, job_id: str, reason: str | None = None, request_id: str | None = None) -> Job:
        """Cancel a queued or running job; a no-op on a job that already reached a terminal state.

        This is where the cancel-vs-complete race is resolved: the transition guard sees the status as
        it is when the operation runs, so whoever lands first wins the row. A cancel that arrives after
        `succeeded`, `failed`, or `dead` is recorded as a noop and returns the job unchanged — it must
        never overwrite a terminal state, and it must not fail the caller for being second.
        """
        job = self._existing(job_id, action="cancel_job", request_id=request_id)
        if is_terminal(job.status):
            self._audit.record(
                action="cancel_job",
                outcome="noop",
                reason=f"job already {job.status}",
                tenant_id=job.tenant_id,
                request_id=request_id,
                resource_type="job",
                resource_id=job.id,
            )
            return job
        self._guard(job, JobStatus.CANCELLED, action="cancel_job", request_id=request_id)
        cancelled = replace(job, status=JobStatus.CANCELLED, finished_at=self._clock.now())
        self._jobs.save(cancelled)
        self._audit.record(
            action="cancel_job",
            outcome="allowed",
            reason=reason.strip() if reason and reason.strip() else "job cancelled",
            tenant_id=job.tenant_id,
            request_id=request_id,
            resource_type="job",
            resource_id=job.id,
        )
        self._emit_progress(cancelled)
        return cancelled

    # ------------------------------------------------------------------ queries

    def get(self, job_id: str) -> Job | None:
        """Return the job with this identifier, or None when it does not exist.

        Internal and operator-facing: no authorization, because the caller has none. User-facing reads
        go through `get_for_actor`, which is where the ownership rules live.
        """
        return self._jobs.get(job_id)

    def get_for_actor(self, *, actor: Actor, job_id: str, request_id: str | None = None) -> Job:
        """Return a job the actor may read, or raise `AuthorizationDenied`.

        The ownership rule for user-facing reads: the job must exist, must belong to a tenant (an
        ownerless system job is nobody's), and that tenant must be the actor's. A wrong tenant, an
        unknown identifier, and an ownerless job are therefore the same information-free denial — the
        same shape the upload endpoints answer with (package F1-04 scope decision 6). Jobs record no
        per-user owner (migration 0003 has no such column; user-initiated jobs are tenant-owned
        resources), so within a tenant the job is readable by the tenant's members.
        """
        job = self._jobs.get(job_id)
        if job is None or job.tenant_id is None or job.tenant_id != actor.tenant_id:
            self._audit.record(
                action="get_job",
                outcome="denied",
                reason="job is absent, ownerless, or outside the actor's tenant",
                actor_user_id=actor.user_id,
                tenant_id=actor.tenant_id,
                request_id=request_id,
                resource_type="job",
                resource_id=job_id,
            )
            raise AuthorizationDenied()
        return job

    def find_by_idempotency_key(self, *, job_type: str | JobType, idempotency_key: str) -> Job | None:
        """Return the job a duplicate enqueue would collapse onto, or None when none exists."""
        return self._jobs.find_by_idempotency_key(normalize_job_type(job_type), idempotency_key)

    # ------------------------------------------------------------------ helpers

    def _existing(self, job_id: str, *, action: str, request_id: str | None) -> Job:
        job = self._jobs.get(job_id)
        if job is None:
            self._audit.record(
                action=action,
                outcome="denied",
                reason="job does not exist",
                request_id=request_id,
                resource_type="job",
                resource_id=job_id,
            )
            raise InvalidValue(f"job {job_id} does not exist")
        return job

    def _guard(self, job: Job, target: JobStatus, *, action: str, request_id: str | None) -> None:
        try:
            assert_transition(job.status, target)
        except InvalidJobState:
            self._audit.record(
                action=action,
                outcome="denied",
                reason=f"job status is {job.status}",
                tenant_id=job.tenant_id,
                request_id=request_id,
                resource_type="job",
                resource_id=job.id,
            )
            raise

    def _collapsed(self, existing: Job, *, request_id: str | None) -> Job:
        """Return the job an earlier enqueue already created, republishing it while it is still queued.

        Republishing a queued job is safe by design (package scope decision 1): the message is a pointer,
        the worker loads authoritative state from PostgreSQL, and the transition guards refuse a second
        claim. It is also how a failed publish heals: the first enqueue left the row queued when the
        broker rejected the message, and a retried enqueue delivers what was lost. A job in any other
        state is returned as-is — its lifecycle has moved past delivery.
        """
        if existing.status is JobStatus.QUEUED:
            try:
                self._publisher.publish(existing)
            except Exception as error:
                self._audit.record(
                    action="enqueue_job",
                    outcome="failed",
                    reason=f"job {existing.id} already queued but republish failed: {error}",
                    tenant_id=existing.tenant_id,
                    request_id=request_id,
                    resource_type="job",
                    resource_id=existing.id,
                )
                raise
        self._audit.record(
            action="enqueue_job",
            outcome="noop",
            reason=f"idempotency key already enqueued for this job type; existing job is {existing.status}",
            tenant_id=existing.tenant_id,
            request_id=request_id,
            resource_type="job",
            resource_id=existing.id,
        )
        return existing

    @staticmethod
    def _failure_message(error: str) -> str:
        candidate = error.strip()
        if not candidate:
            raise InvalidValue("a recorded failure requires an error message")
        return candidate

    def _emit_progress(self, job: Job) -> None:
        """Broadcast one transition as a progress event, best-effort and never raising.

        Called strictly after the row is saved (row first, then broadcast — the same ordering philosophy
        as enqueue's row-before-publish, ADR 0013): a subscriber must never be told a state the row has
        not reached. A bus failure is logged and swallowed on purpose: PostgreSQL job state is the only
        source of truth, so a lost progress hint costs a client refresh, never correctness.
        """
        if self._progress is None:
            return
        event = JobProgressEvent(
            job_id=job.id,
            job_type=job.job_type,
            status=job.status,
            attempts=job.attempts,
            occurred_at=self._clock.now(),
        )
        try:
            self._progress.publish(job.id, event)
        except Exception:
            logging.getLogger(PROGRESS_LOGGER_NAME).warning(
                "job progress publish failed",
                extra={"job_id": job.id, "job_status": job.status.value, "attempts": job.attempts},
                exc_info=True,
            )
