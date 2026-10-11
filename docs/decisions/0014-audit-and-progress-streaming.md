# 0014 — Audit resource context and tenant-safe progress streaming

- Status: accepted
- Date: 2026-10-11
- Deciders: RSVP maintainers
- Related: [ADR 0010](0010-authorization-boundary.md), [ADR 0011](0011-postgresql-persistence.md), [ADR 0012](0012-resumable-uploads.md), [ADR 0013](0013-job-lifecycle-and-idempotency.md), `docs/architecture/jobs-and-workers.md`

## Context

Two package F1-05 needs shape this decision. First, audit refusals must be investigable per resource:
"job X was denied at 12:03" must be one query, not a grep over reason text. Second, clients watching a
long-running job need its transitions pushed to them. The plan's risk note applies to both: never
place document text, credentials, or signed URLs in event payloads or audit logs.

Three forces constrain the streaming half:

1. **The stream cannot be a second source of truth.** ADR 0013 made PostgreSQL the authority for job
   state on purpose; a push channel that can lose events (and it can — processes restart, retention
   is bounded) must be allowed to be wrong in exactly one direction: silent.
2. **Subscription authorization must be airtight.** A progress stream is a read of a job's existence
   and lifecycle. Tenant isolation (ADR 0010) must hold at connect time, before any byte is written.
3. **The transport must survive real infrastructure.** Proxies buffer, browsers disconnect, Redis
   restarts, and history retention is finite. The protocol has to have an answer for each, without a
   new stateful service.

## Decision

1. **Audit records carry an optional resource context.** `AuditLog.record` takes `resource_type`
   (`"job"`, `"upload"`, `"document"`, ...) and `resource_id` alongside the existing fields
   (migration 0004 adds the columns). They are opaque application-minted ids — never free text — and
   name the resource the record is about, so an operator follows one resource's trail without parsing
   reasons. Records that are not about a single resource (a quota denial before an upload exists)
   leave both unset.
2. **Free text is redacted where it enters, not hoped away downstream.** Every `AuditLog`
   implementation runs `redact_audit_text` over free-text fields before writing. In order: every
   `http(s)` URL carrying a query string has the query replaced with `?<redacted>` (presigned URLs
   are bearer capabilities whose entire authority is the query string — ADR 0012's risk note,
   enforced structurally); control whitespace is flattened to single spaces; length is bounded to
   2000 characters with the same ellipsis convention the job `last_error` column uses. The helper
   never raises — a redaction failure during the recording of a failure must not lose the record.
   Resource ids do not pass through it; there is nothing in an application-minted id to redact.
3. **Progress is delivered over Redis Streams behind a `JobProgressBus` port.** One stream per job
   (`rsvp:progress:{job_id}`), `MAXLEN ~ 1000` approximate trimming, events published best-effort by
   `JobService` strictly after the row is saved. Redis Streams gives per-entry monotonic ids and
   `XRANGE` replay without a new table or service; the in-memory adapter implements the same
   contract for tests and offline development. A publish failure is logged and never fails the
   transition it broadcasts — PostgreSQL stays the only source of truth (ADR 0013), so a lost hint
   costs a client refresh, never correctness. An in-memory bus would also satisfy the port; Redis is
   chosen because progress must survive an API process restart while a worker keeps running the job.
4. **Payloads are structurally safe.** A `JobProgressEvent` is a frozen dataclass with five fields:
   the job's opaque id, its type and status vocabulary values, the attempt count, and a timestamp.
   There is no free-text field — document text, credentials, and signed URLs are structurally absent,
   not merely discouraged. Anything richer requires a security review of the domain module, not of
   the adapters that serialize it.
5. **Subscription is authorized exactly once, at connect time.** `GET /api/v1/jobs/{job_id}/events`
   resolves the job through `JobService.get_for_actor` before the response starts: a wrong tenant, an
   ownerless system job, and an unknown identifier are the same information-free 403 (ADR 0010),
   audited with the real reason and the resource context. The bus carries no tenant knowledge —
   topics are per job id, and the endpoint is the only reader — so per-topic checks happen there and
   nowhere else.
6. **Resume is `Last-Event-ID`; a gap is refetch.** Frames carry the bus-assigned stream id in the
   SSE `id:` line. A client reconnecting sends `Last-Event-ID` and is replayed strictly after it,
   within retention. An id the bus never saw or has trimmed raises `JobProgressGap`, answered with
   exactly one `event: gap` frame telling the client to refetch job state and reconnect live — never
   by guessing a resume point, which could replay a wrong position or leak another job's history
   through a mistyped id. After a gap the stream continues live from now (`after=None`).
7. **Quiet tails are kept warm and connections are bounded.** `: heartbeat` comment lines flow on a
   settings-driven interval while no events arrive (SSE comment lines are invisible to clients but
   reset proxy idle timers). The whole response ends at `job_progress_stream_deadline_seconds`
   (default 600 s), so clients reconnect with their last seen id. A permanent connection is not a
   goal: bounded streams release threadpool slots and proxy connections, and the `Last-Event-ID`
   contract makes the reconnect seamless.
8. **SSE is never the source of truth.** Every frame is a best-effort hint alongside
   `GET /api/v1/jobs/{job_id}`, which stays the authoritative read. The web client's `connect`
   wrapper treats a gap as "refetch now" and reconnects live without a resume position; frames are
   validated field by field client-side and malformed ones dropped.

## Consequences

- The golden OpenAPI contract gains one operation (a 200 `text/event-stream` response with no body
  schema — SSE frames are rendered text, not a JSON document). It is additive; regenerate with
  `make contracts/client`.
- The hermetic unit suite covers the endpoint over the in-memory bus; the Redis adapter's replay and
  trimming behavior is exercised by the container suite. The TestClient buffers streaming responses,
  so live-tail delivery after a gap is proven against the frame generator directly.
- A client that ignores `gap` frames may silently stop receiving useful events until its next
  reconnect; the web wrapper handles it, and API-level clients must implement the same two-line rule.
- Operators inspect stream health with `XINFO STREAM rsvp:progress:{job_id}`; a Redis restart loses
  retained history by design, and every client's next `Last-Event-ID` is answered with a gap and a
  refetch — the safe direction.
