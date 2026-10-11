# F1-04 — Celery job lifecycle and idempotency

Plan reference: `docs/architecture/PLAN_RSVP.md` (F1-04, Phase 1A). Branch:
`feature/f1-04-celery-job-lifecycle`, stacked on `main` at `78c0a88`.

**Objective:** Run document work asynchronously with reliable, observable, idempotent state
transitions.

**Status:** complete, review pending

## Scope decisions

1. **PostgreSQL job state is authoritative** (plan risk note): Celery's result backend is a
   transport detail, never the source of truth. Every state transition goes through the job service
   with explicit guards; Celery task state is ignored by application logic.
2. **Migration 0003 adds the `jobs` table**: opaque external id, tenant FK (nullable for system
   jobs), job type vocabulary, status vocabulary (`queued`, `running`, `succeeded`, `failed`,
   `cancelled`, `dead`), `attempts`/`max_attempts`, `correlation_id` (propagated request id),
   `idempotency_key` (unique per job type — duplicate delivery and duplicate enqueue collapse onto
   one row), scheduling/timing columns, last error. Same conventions as 0001/0002.
3. **Enqueue port** (Protocol) with a Celery adapter and an in-memory adapter for hermetic tests;
   the enqueue call records the row first, then publishes — a publish failure leaves a visible
   queued row, never a phantom job.
4. **Retry policy with jitter, per-type attempt ceilings**: retries use exponential backoff with
   jitter; when attempts exhaust the ceiling the job lands in `dead` (explicit dead-letter state in
   PostgreSQL), not in a broker-side queue. `failed` is a terminal failure without retry eligibility;
   `cancelled` is the explicit human path. Transition guards live in the domain/service layer and are
   enforced no matter which worker process calls them.
5. **Diagnostic task** (`workers/diagnostic.py`) is the first real task: exercises the full lifecycle
   (enqueue → running → succeeded/failed) through the service layer, with correlation IDs in logs and
   rows. Progress events for SSE wait for F1-05.
6. **API surface stays minimal**: `POST /api/v1/jobs` (enqueue a diagnostic job for the acting user)
   and `GET /api/v1/jobs/{id}` (owner-scoped read). The read use case also closes the F1-03 review
   finding that `main.py` reached into a service's private attribute to read upload status.
7. **Redis-dependent tests run in-container** like `test-schema`/`test-storage` (`make test-jobs`):
   duplicate task execution, poison task → dead after policy, Redis restart mid-job, cancellation
   race. Hermetic unit tests cover transition guards, idempotency collapse, and enqueue-first
   ordering with the in-memory adapter.

## Tasks

- [x] F1-04-a — Job domain, transition guards, JobService (idempotent enqueue row-before-publish,
      claim/succeed/fail/retry/cancel), enqueue port; migration 0003 + repos + composition.
- [x] F1-04-b — Celery adapters: publisher (per-type queue, correlation headers), worker bootstrap
      (`conf.imports` + compose `-Q jobs.diagnostic`), diagnostic task with service-owned retry
      (jittered exponential backoff, redelivery to the consumed queue), boot self check.
- [x] F1-04-c — POST/GET `/api/v1/jobs`, additive schemas, error mapping; `describe_upload` read use
      case replacing the `main.py` private-attribute access (F1-03 finding closed).
- [x] F1-04-d — Hermetic suites (service/API/task) + `make test-jobs`: real broker + real worker
      subprocess + throwaway database, isolated queue `jobs-test.*`.
- [x] F1-04-e — ADR 0013, `docs/architecture/jobs-and-workers.md`.
- [x] V-1 — Full gate verified, including Redis restart and deliberate failure.
- [x] C-1 — Work-unit commit(s).

**C-1 commit identity (chained pair):** `58629ef` — `feat(jobs): add the job core — domain, service,
ports, and migration 0003` (10 files, ~1000 lines) and `568d290` — `feat(jobs): add the diagnostic
worker, job endpoints, and broker integration tests` (22 files, ~2468 lines), both on
`feature/f1-04-celery-job-lifecycle`, based on `main` at `78c0a88`.

**Review:** each commit reviewed as its own candidate with the detached-checkout pattern:
`review-e19fad167e89c687` (core) and `review-1c93199931b1e35b` (surface), both risk medium, one
review-reliability lens each, both **approved** with only informational findings, both authorities
burned. Notable follow-ups recorded from the reviews: `save()` without compare-and-swap on guarded
transitions (a narrow race between two workers), `retry` not republishing (heals only via a repeat
enqueue), the poison probe being triggerable by any authenticated diagnostic enqueue (diagnostic-only,
terminates in `dead`), and unknown-job deliveries raising loudly (intended, but worth a poison-message
quarantine later).

## Evidence

### Delegation

Two writer passes. Core: domain/ports/service/adapters/migration 0003/composition — the writer added
a `retry` operation (the literal transition list made `dead` unreachable), republish-on-collapse for
queued jobs (the heal path for a failed publish), and `cancelled` as terminal; all three accepted by
the parent as the coherent reading of the scope. Surface: diagnostic task, API, hermetic tests, ADR,
operator doc. Parent-owned fixes: task registration (`conf.imports`) and compose queue flag
(`-Q jobs.diagnostic`), lint/format, contract regeneration (additive, no breaking changes), the
poison probe (reads the correlation id from the authoritative row, not transport headers), and the
queue-aware retry redelivery (a retry returns to the queue its delivery was consumed from, not a
statically assumed one — a real isolation defect the broker suite exposed).

### V-1 verification

- `make migrate`: exit 0; live database gained `jobs` (uuid PK, nullable tenant FK for system jobs,
  CHECKs on type/status, `uq_jobs_type_idempotency`, indexes on tenant/status) — 10 tables total.
- `make test-jobs` (new target): 4/4 OK in ~13 s — end-to-end delivery through a real `--pool=solo`
  worker subprocess and real Redis against a throwaway database on an isolated queue; duplicate
  delivery collapsing to one attempt; a poison job (`correlation_id=poison`, a documented canned
  failure probe) dead-lettering after exactly 3 attempts through real fail → retry → redeliver
  cycles; a delivery racing a cancellation refused as a noop (attempts stay 0).
- **Redis restart**: compose-level — worker recreated with the new image/config, `redis` restarted,
  worker stayed `healthy`, and a diagnostic job enqueued through the real stack after the restart ran
  to `succeeded` (row verified in the live database).
- `make ci`: exit 0 — 247 passed + 18 skipped hermetic (schema/storage/jobs suites skip without
  infrastructure), lint/format/typecheck/contracts/secrets/audit green.
- **Deliberate failure:** adding an illegal `SUCCEEDED → RUNNING` transition to the domain table was
  caught by exactly the duplicate-claim/duplicate-delivery tests (2 failed of 29); restoring the
  table returned the module to green.
- **gitleaks false positive:** the reformat of `test_s3_contract.py` made `chunk_size=1024` match the
  generic API-key rule in already-committed history. Fixed at both levels: the test now uses a named
  `STREAM_CHUNK_BYTES` constant (the pattern cannot recur) and a narrow two-axis allowlist entry
  covers the history that cannot be edited.

### Open items recorded

- Job ownership is tenant-scoped, not per-user (migration 0003 has no owner column); recorded in
  ADR 0013 as a deliberate scope cut — a same-tenant colleague can read a job's status.
- Celery beat scheduling of `storage-cleanup` (and future periodic jobs) is noted in the operator doc
  for F1-05/Phase 2 wiring.

## Blockers and notes

- Review context budget (learned in F1-03): keep each committed candidate ≲16 files / ≲2000 lines;
  plan the core/surface split before committing.
- The worker container already exists in compose (F0-02) with `app.worker`; do not duplicate the
  service definition.
