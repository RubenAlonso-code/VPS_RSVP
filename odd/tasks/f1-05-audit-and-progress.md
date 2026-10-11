# F1-05 — Audit events and tenant-safe realtime progress

Plan reference: `docs/architecture/PLAN_RSVP.md` (F1-05, Phase 1A). Branch:
`feature/f1-05-audit-and-progress`, stacked on `main` at `9e7a101`.

**Objective:** Expose job progress through authorized SSE while preserving an immutable security
trail.

**Status:** complete, review pending

## Scope decisions

1. **Audit context grows additively (migration 0004).** The `audit_events` table gains nullable
   `resource_type` and `resource_id` columns; the `AuditLog.port` gains the same optional fields.
   Every existing call site keeps working; job and upload transitions start naming their resource.
   Bounded columns stay bounded: no free-form field can hold document text.
2. **Audit redaction is a domain helper, not a hope.** A `redact_audit_text` helper strips anything
   that looks like a presigned URL (query-string signatures) and bounds length; `AuditLog.record`
   runs it over free-text fields. The plan's risk note (never place document text, credentials, or
   signed URLs in event payloads or audit logs) is enforced where the strings enter, and pinned by a
   redaction test.
3. **Progress delivery rides Redis Streams, not a new table.** Job state in PostgreSQL stays the only
   source of truth (F1-04 scope decision 1); SSE is a best-effort hint stream. Redis Streams give the
   plan's monotonic stream IDs and `Last-Event-ID` replay for free, with no new tables. The
   `JobProgressBus` port has an in-memory adapter for hermetic tests and offline development, exactly
   like every other infrastructure port.
4. **Subscription is checked per topic at connect, and the stream carries no secrets.** Connecting to
   `/api/v1/jobs/{id}/events` resolves the job through the actor (tenant match; ownerless system jobs
   are 403-shaped like unknown, mirroring F1-04). Event payloads contain job id, status, attempt
   count, and timestamps only — never document text, credentials, or signed URLs.
5. **Gap handling is refetch, not replay-forever.** If `Last-Event-ID` is unknown to the stream (out
   of the retention window), the endpoint emits a `gap` event telling the client to refetch job state
   via `GET /api/v1/jobs/{id}` and continue from the current tail. Heartbeats keep intermediaries
   from closing idle connections.
6. **The web progress client is a typed module, not a page.** Ingestion UI arrives with Phase 2;
   F1-05 ships `apps/web/lib/progress.ts` (EventSource wrapper with `Last-Event-ID`, gap refetch,
   typed events) plus unit tests. No route consumes it yet.

## Tasks

- [x] F1-05-a — Audit resource context: port fields (backward compatible), migration 0004 (additive
      `resource_type`/`resource_id`), redaction helper applied in the durable/logging adapters, call
      sites naming their resource.
- [x] F1-05-b — `JobProgressBus` port (documented `read` contract: replay, live, resume, gap),
      Redis Streams + in-memory adapters, JobService best-effort emission after every guarded
      transition (row first, then broadcast; a broken bus never fails a transition).
- [x] F1-05-c — SSE endpoint `GET /api/v1/jobs/{job_id}/events`: per-topic authorization at connect,
      `Last-Event-ID` resume, exactly-one gap frame then live, heartbeats, total stream deadline;
      five-field frames, no free text.
- [x] F1-05-d — `apps/web/lib/progress.ts`: typed EventSource wrapper (lastEventId tracking, gap →
      refetch + live reconnect, structural frame validation); no web test runner exists, so the
      module carries JSDoc + strict validation instead of a test file.
- [x] F1-05-e — Tests: progress API suite (authorization equivalence, replay, gap, heartbeat,
      no-leak), audit redaction suite, bus-emission tests, boundary update, and a real-Redis
      end-to-end progress test in the broker suite (worker transitions → stream → monotonic replay →
      resume).
- [x] F1-05-f — ADR 0014 + operator doc section.
- [x] V-1 — Full gate verified, including deliberate failure.
- [ ] C-1 — Work-unit commit(s).

**C-1 commit identity (chained pair):** `f768f2f` — `feat(observability): add audit resource context
and the job progress bus` (14 files, ~697 lines) and `fcc3c38` — `feat(observability): add the SSE
progress endpoint, web client, and streaming tests` (15 files, ~1347 lines), both on
`feature/f1-05-audit-and-progress`, based on `main` at `9e7a101`.

**Review:** each commit reviewed as its own candidate: `review-1d9a4514e3e7e283` (core) and
`review-aea5c2b0d7ac6672` (surface), both risk medium, one review-reliability lens each, both
**approved** with only informational findings, both authorities burned. Follow-ups recorded from the
reviews: reconnect backoff for the gap path in the web client (a rapid gap storm can loop), a doc
mismatch in the gap description in progress.ts, empty `Last-Event-ID` header semantics (replays from
start), threadpool hold on the sync streaming generator, and the worker ignoring the
`job_progress_enabled` gate.

## Evidence

### Delegation

Two writer passes. Core: audit context + redaction + progress bus + emission — the writer needed the
derived surface `adapters/memory/audit.py` (the test-suite audit recorder had to accept the new
fields); approved and applied. Redis pinned to the venv-resolved 6.4.0 (transitive via celery), not
the latest 5.x. Surface: SSE endpoint, web client, tests, ADR. Parent-owned fixes: a lint nit in the
endpoint description (followed by contract regeneration), the **worker wiring gap** — the diagnostic
worker composed its service without `redis_url`, so progress events would never have been published
in production; `redis_url=settings.redis_url` now flows through — and the end-to-end Redis progress
test that proves the whole chain.

### V-1 verification

- `make migrate`: exit 0; `audit_events` gained nullable `resource_type varchar(32)` and
  `resource_id varchar(64)` (10 tables, additive only).
- `make test-jobs`: 5/5 OK — the new progress test proves the full chain: worker subprocess
  transitions → Redis Streams → monotonic replay from stream start (`running` first, `succeeded`
  last), resume strictly-after an id, per-job stream isolation.
- `make ci`: exit 0 — 266 passed + 19 skipped hermetic, lint/format/typecheck/contracts (additive,
  no breaking changes)/secrets/audit green.
- **Deliberate failure:** replacing `redact_audit_text` with an identity function failed 6 of 7
  redaction tests; restoring it returned both suites to green (16 passed).
- Contract and TS client regenerated in-container; the SSE endpoint appears as a `text/event-stream`
  200 without a body schema (additive).

### Design notes recorded

- The bus `read` contract (ports.py) is the SSE-facing spec: `after=None` live, `after=START`
  full history, `after=<id>` strict replay, unknown/trimmed id → `JobProgressGap` (refetch, not
  replay-forever), `block_seconds` for the tail.
- Event payloads are structurally secret-free: the dataclass has no free-text field.
- Known test-stack limit: Starlette's TestClient buffers streaming responses, so live-tail delivery
  over HTTP is asserted at the frame-generator level; the Redis suite covers live delivery end to end.

## Blockers and notes

- Review budget: split core/surface before committing (F1-03/F1-04 pattern).
- SSE in Starlette/FastAPI: use `StreamingResponse` with `media_type="text/event-stream"`; the test
  client (httpx) supports streaming reads.
