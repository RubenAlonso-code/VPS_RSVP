"""In-memory adapters for jobs: the repository and the publisher.

Same contract as the other in-memory adapters: not a production store, duplicate identifiers and
duplicate idempotency pairs raise `ValueError` rather than being silently overwritten, and the
publisher records instead of sending so the use-case tests can assert exactly what was published —
including the enqueue-first ordering — without a broker.
"""

from __future__ import annotations

from app.domain.jobs import Job, JobType


class InMemoryJobRepository:
    """Jobs by identifier and by (job type, idempotency key)."""

    def __init__(self) -> None:
        self._by_id: dict[str, Job] = {}
        self._by_idempotency: dict[tuple[JobType, str], str] = {}

    def add(self, job: Job) -> None:
        if job.id in self._by_id:
            raise ValueError(f"job {job.id} already exists")
        idempotency = (job.job_type, job.idempotency_key)
        if idempotency in self._by_idempotency:
            raise ValueError(f"job for ({job.job_type.value}, {job.idempotency_key}) already exists")
        self._by_id[job.id] = job
        self._by_idempotency[idempotency] = job.id

    def get(self, job_id: str) -> Job | None:
        return self._by_id.get(job_id)

    def find_by_idempotency_key(self, job_type: JobType, idempotency_key: str) -> Job | None:
        job_id = self._by_idempotency.get((job_type, idempotency_key))
        return self._by_id.get(job_id) if job_id is not None else None

    def save(self, job: Job) -> None:
        if job.id not in self._by_id:
            raise ValueError(f"job {job.id} does not exist")
        self._by_id[job.id] = job


class InMemoryJobPublisher:
    """A publisher that records publications instead of sending them.

    `pending` is the queue a worker would consume; `drain` plays the worker. `fail_next_publish_with`
    injects a broker failure for exactly one publish call, which is how a test proves the enqueue-first
    ordering: the row is already queued when the publish raises.
    """

    def __init__(self) -> None:
        self._pending: list[Job] = []
        self.fail_next_publish_with: BaseException | None = None

    def publish(self, job: Job) -> None:
        failure = self.fail_next_publish_with
        if failure is not None:
            self.fail_next_publish_with = None
            raise failure
        self._pending.append(job)

    @property
    def pending(self) -> tuple[Job, ...]:
        """Every published job not yet drained, oldest first."""
        return tuple(self._pending)

    def drain(self) -> tuple[Job, ...]:
        """Return every pending publication, oldest first, and clear the queue."""
        drained = tuple(self._pending)
        self._pending.clear()
        return drained
