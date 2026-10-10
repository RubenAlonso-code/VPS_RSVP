# 0013 — Job lifecycle and idempotency: PostgreSQL is the authority, the broker is a pointer

- Status: accepted
- Date: 2026-10-08
- Deciders: RSVP maintainers
- Related: [ADR 0002](0002-celery-for-async-work.md), [ADR 0010](0010-authorization-boundary.md), [ADR 0011](0011-postgresql-persistence.md), [ADR 0012](0012-resumable-uploads.md), `docs/architecture/jobs-and-workers.md`

## Context

F1-04 makes document work asynchronous. A Celery broker delivers messages **at least once**: a worker
can crash after doing the work but before acknowledging, Redis can restart mid-job, and a redelivery
can arrive while the original attempt is still running. Three forces shape the decision:

1. **The broker cannot be the source of truth.** Celery's result backend is a cache of task return
   values, not a state machine; it survives neither the questions an operator asks ("which jobs are
   dead and why?") nor a Redis flush. A job's state must outlive the process that ran it.
2. **Duplicate work must be impossible, not merely unlikely.** At-least-once delivery means a task can
   run twice. If the second run re-does the work, no amount of broker tuning saves the invariant.
3. **Retry policy must be inspectable.** "The broker retries it" is invisible to the database, the
   audit log, and the operator; a job that failed five times should be visible as five recorded
   attempts and one terminal decision.

## Decision

1. **PostgreSQL job state is authoritative; Celery's result backend is ignored by application logic.**
   Every fact about a job lives in its `jobs` row (migration 0003) and changes only through guarded
   transitions in the `JobService`. The broker message is a pointer — the job's opaque id and its
   correlation id — never a payload. A stale, duplicated, or replayed message therefore cannot
   resurrect a decision the row has already made: the task's first act is to claim the job, and the
   guards refuse a second claim of a non-queued job. Duplicate deliveries become logged no-ops, never
   duplicated work.
2. **The row is inserted before the publish.** An enqueue writes the `queued` row first and only then
   asks the broker to deliver it. A broker failure leaves a visible `queued` row and an error for the
   caller — never a phantom job. The recovery path is the enqueue itself: a retried enqueue with the
   same idempotency key collapses onto the stranded row and republishes it.
3. **One `(job_type, idempotency_key)` pair is exactly one job, ever.** The service looks the key up
   before inserting, and the composite unique index in migration 0003 is the authority when two
   callers race. A collapse onto a still-queued job republishes it (harmless: guards refuse duplicate
   claims; useful: it is the failed-publish heal); a collapse onto a job in any other state returns
   the job unchanged. Clients may supply the key; the API derives one from the request's correlation
   id when they do not, so a client that retries with its `X-Request-ID` still collapses.
4. **Every state change passes a guard, and the guard lives in the domain.** `assert_transition` is the
   single transition table; the service consults it before every save, no matter which process — API,
   worker, or operator tool — asked for the change. The cancel-vs-complete race is resolved by
   ordering: whoever transitions first wins the row, and a cancel arriving after a terminal state is a
   recorded no-op, never an overwrite.
5. **The service owns the retry policy; Celery's own retry machinery is unused.** A failed attempt is
   recorded by `fail`, which counts it and dead-letters at the ceiling. While attempts remain, the
   worker requeues through the service's explicit `retry` and schedules its own redelivery with
   **exponential backoff with jitter** (base 2 s, doubling per recorded attempt, capped at 600 s plus
   up to 25 % jitter) — correlated failures do not retry in lockstep. The row is moved to `queued`
   before the retry message exists, so the row-before-publish ordering holds for retries exactly as
   for enqueues. The default ceiling is 3 (`job_max_attempts`), overridable per enqueue and per type.
6. **Dead is a PostgreSQL state, not a broker-side queue.** A job that exhausts its ceiling lands in
   `dead` — the explicit dead-letter state — and stops there: no retry, no claim, no cancel, no
   redelivery. Poisoned work is visible in the database and auditable, not hidden in a queue's
   parking lot. `failed` (ceiling not yet exhausted) and `cancelled` (the explicit human path) are the
   other non-success terminals.
7. **User-facing reads are tenant-scoped and go through a read use case.** A job is readable when it
   exists, belongs to a tenant, and that tenant is the actor's; an ownerless system job, a wrong
   tenant, and an unknown identifier are the same information-free 403 (ADR 0010). Jobs record no
   per-user owner — user-initiated jobs are tenant-owned resources — so within a tenant the job is
   readable by the tenant's members; per-user scoping would require an owner column and is recorded
   below as a conscious scope cut. Both the job status read and the upload status read go through
   service use cases; no endpoint reaches into a repository or a service's private attributes.

## Consequences

- The worker must consume the per-type queues (`jobs.{job_type}`) and import the task modules; the
  exact invocation and how to inspect the queues are in `docs/architecture/jobs-and-workers.md`.
- Operators read job state from PostgreSQL (`status`-indexed queries), never from Redis; a Redis
  restart loses nothing but undelivered messages, and a stranded `queued` row is redelivered by the
  idempotency heal.
- The correlation id propagates the originating request id into worker logs, audit records, and the
  job row, so a failure reported by a user can be traced to its attempt without touching the broker.
- A worker that cannot reach PostgreSQL refuses to start (`worker_init` self check): a process that
  cannot read authoritative state must not pretend to run.

## Open items

- **Per-user job ownership.** The `jobs` table records `tenant_id` but no owner column (migration
  0003, verified before this decision's API surface). If jobs ever carry user-private meaning, a
  migration adding `owner_user_id` and a use-case change must land together; until then the API's
  enqueue path is the only writer and jobs are tenant resources.
- **Per-type attempt ceilings** arrive with the first type that needs one; the domain bounds
  `max_attempts` and the composition default is 3.
