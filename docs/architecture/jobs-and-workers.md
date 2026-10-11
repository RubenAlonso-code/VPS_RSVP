# Jobs and workers (operators)

How asynchronous work runs: what the API enqueues, what the worker executes, where the truth lives,
and what an operator runs and inspects. The decisions behind this document are in
[ADR 0013](../decisions/0013-job-lifecycle-and-idempotency.md); the broker itself was chosen in
[ADR 0002](../decisions/0002-celery-for-async-work.md).

## The flow, in one paragraph

A client POSTs to the jobs API; the service writes a `queued` row in PostgreSQL (idempotent on
`(job_type, idempotency_key)`), then publishes a pointer message — the job id, nothing else — to the
type's queue. A worker picks it up, loads the authoritative row, claims it (`queued -> running`), does
the work, and records the outcome through the same service. Failure is recorded as an attempt; while
attempts remain the worker requeues the job and schedules its own redelivery with jittered exponential
backoff; at the ceiling the job lands in `dead` and rests. PostgreSQL is the authority end to end;
Redis holds only undelivered messages and task bookkeeping the application never reads.

## The worker

The Celery app is `app.worker.celery_app` (F0-02); tasks live one module per job type under
`app/workers/` and register under the name convention `app.workers.{job_type}.process` on queue
`jobs.{job_type}` — the same convention the enqueue publisher routes by. The first task module is
`app/workers/diagnostic.py`, which hashes a marker string and touches nothing else; it is the
reference implementation for every later task type.

At start the worker runs a self check (`worker_init`): with `DATABASE_URL` configured, the store must
answer `SELECT 1` or the boot aborts loudly; without one, the composition is in-memory (development
only) and the warning says so.

Because the API routes each type to its own queue, the worker must both import the task modules and
consume those queues:

```sh
celery -A app.worker worker --loglevel=info --concurrency=2 -Q jobs.diagnostic
```

> **Deployment wiring note:** the compose `worker` service consumes `jobs.diagnostic` (`-Q` in the
> compose command) and `app/worker.py` imports the task modules via `celery_app.conf.imports`, so
> published messages are consumed. A new job type is wired at three points: a `app/workers/{type}.py`
> module, an entry in `conf.imports`, and its queue in the compose `-Q` list.

Concurrency is set on the command line in compose, not in code, so the limit stays visible next to
the container's resource limits (`--concurrency=2` on this host).

## Queues

| Queue | Task | Work |
| --- | --- | --- |
| `jobs.diagnostic` | `app.workers.diagnostic.process` | Hashes a marker string; proves the lifecycle end to end with no external I/O. |

One queue per job type on purpose: a slow or poisoned type cannot starve the others, and a per-type
attempt ceiling has a place to live.

## Endpoints

All under `/api/v1`, all requiring an authenticated actor; the enqueue additionally requires the CSRF
token for cookie-authenticated calls (same rules as every versioned route). Reads are tenant-scoped: a
wrong tenant, an unknown identifier, and an ownerless system job are the same `403 forbidden`.

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/api/v1/jobs` | Enqueue a diagnostic job for the caller's tenant (201; a duplicate key collapses onto the existing job and returns 200 with the same id). |
| GET | `/api/v1/jobs/{job_id}` | The job's authoritative state from PostgreSQL — never the broker's. |
| GET | `/api/v1/jobs/{job_id}/events` | Server-Sent Events of the job's transitions (see Progress streaming below). Best-effort hints; the status read above stays authoritative. |

### Error mapping

| Domain failure | HTTP | Envelope `error.code` |
| --- | --- | --- |
| `AuthorizationDenied` (foreign, ownerless, absent) | 403 | `forbidden` |
| `InvalidJobState` (a guarded transition was refused) | 409 | `conflict` |
| `InvalidValue` (idempotency key out of range, unknown job) | 422 | `validation_error` |

## Progress streaming

Package F1-05 pushes a job's transitions to subscribers over Server-Sent Events. The decisions are in
[ADR 0014](../decisions/0014-audit-and-progress-streaming.md); the operational summary:

- **Endpoint and authorization.** `GET /api/v1/jobs/{job_id}/events` answers `text/event-stream`.
  Subscription is authorized exactly once at connect: the job is resolved through the same read use
  case as the status endpoint, so a wrong tenant, an ownerless system job, and an unknown job are the
  same information-free `403 forbidden`, audited like every other denial. Unauthenticated requests
  are the usual `401`.
- **Headers.** Send `Last-Event-ID: <stream id>` to resume strictly after a seen event. Without the
  header the connection replays the job's full retained history (oldest first). `Cache-Control:
  no-cache` and `X-Accel-Buffering: no` are set on the response so proxies neither cache nor buffer.
- **Frames.** A transition is one frame:

  ```
  id: 1760000000000-1
  event: progress
  data: {"job_id":"…","job_type":"diagnostic","status":"running","attempts":0,"occurred_at":"…"}
  ```

  The `data` JSON carries exactly those five fields — no free text, so nothing to leak. A lost
  history position is answered with one `event: gap` frame (no `id:`) telling the client to refetch
  job state and reconnect live. While the tail is quiet, `: heartbeat` comment lines keep the
  connection warm; browsers never surface them.
- **Deadline.** The stream ends on its own after `JOB_PROGRESS_STREAM_DEADLINE_SECONDS` (default
  600 s). This is deliberate: clients reconnect with `Last-Event-ID` and lose nothing, while proxies
  and server threadpool slots are released instead of held forever.
- **Client contract** (`apps/web/lib/progress.ts`, `connect(jobId, handlers)`): track `lastEventId`
  from `id:` frames; on `gap`, refetch the job status and let the wrapper reconnect live (a fresh
  connection carries no `Last-Event-ID`); treat every frame as a hint — after any gap or error,
  `GET /api/v1/jobs/{job_id}` is the truth.
- **Retention.** Redis keeps at most ~1000 entries per job (`rsvp:progress:{job_id}`); the in-memory
  bus used in tests and offline development behaves identically within a process. A Redis restart
  legitimately loses history: every reconnecting client is then answered with a gap and refetches —
  the safe direction, because PostgreSQL job state never depended on the stream.

## Lifecycle states

| Status | Meaning |
| --- | --- |
| `queued` | The row exists and is visible to workers; nothing has run yet. |
| `running` | One worker has claimed it. |
| `succeeded` | The work completed. |
| `failed` | An attempt failed and the ceiling is not exhausted; only the explicit `retry` re-arms it. |
| `cancelled` | Stopped deliberately; never overwrites a terminal state. |
| `dead` | Attempts exhausted the ceiling; the dead-letter state. No further transition is legal. |

The retry policy: exponential backoff with jitter — 2 s base, doubling per recorded attempt, capped at
600 s plus up to 25 % jitter — owned by the worker, gated by the service; the default ceiling is 3
attempts (`JOB_MAX_ATTEMPTS`). A poisoned diagnostic job therefore runs at most three times, its
attempts are counted in the row, and it stops in `dead`.

## Inspecting

- **Job state** (the authority): `SELECT id, job_type, status, attempts, max_attempts, last_error,
  correlation_id, created_at, finished_at FROM jobs ORDER BY created_at DESC;`. Dead-letter review is
  `WHERE status = 'dead'`; a stranded delivery (row `queued`, no message — e.g. after a broker loss)
  heals by re-POSTing the enqueue with the job's idempotency key, which republishes the queued row.
- **Audit records**: every enqueue, claim, completion, failure, retry, cancel, and refusal is recorded
  with its reason and the correlation id, in the database (`audit` table) for the API's calls and in
  the worker's structured logs (`job_id`, `correlation_id` fields) for the worker's.
- **Broker**: `celery -A app.worker inspect active`, `inspect reserved`; Redis holds only messages and
  Celery bookkeeping — never a decision the `jobs` table has not already made.
- **Testing without containers**: `PYTHONPATH=apps/api .venv/bin/python -m pytest apps/api/tests -q`
  runs the hermetic suite (transition guards, idempotency, enqueue-first ordering, task behavior on an
  in-memory stack). The Redis-dependent suite (`duplicate delivery, poison task → dead, Redis restart,
  cancellation race`) is wired as `make test-jobs` and runs in-container.

## Cleanup scheduling note

The upload lifecycle sweep (`UploadService.cleanup_expired`, package F1-03, exposed today as
`make storage-cleanup`) is the intended second job type: it will be enqueued as a recurring job and
inherit this entire machinery — idempotency, guards, backoff, dead-lettering — without new policy.
Until that lands, the operator entrypoint remains `make storage-cleanup`.
