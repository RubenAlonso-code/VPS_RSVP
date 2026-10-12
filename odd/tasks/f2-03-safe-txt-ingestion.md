# F2-03 — Safe TXT ingestion

Plan reference: `docs/architecture/PLAN_RSVP.md` (F2-03, Phase 1B). Branch:
`feature/f2-03-safe-txt-ingestion`, stacked on `main` at `c13f543`.

**Objective:** Deliver the smallest complete format path from upload to canonical content.

**Status:** in progress

## Scope decisions

1. **One new job type: `ingest_document`.** A new `JobType` member plus migration 0006 updating the
   `job_type` CHECK constraint (batch alter, drop + recreate). The task owns its queue
   (`jobs.ingest`, per-type queues per ADR 0013) and composes its service from settings exactly like
   the diagnostic task. `compose.yaml` adds the queue to `-Q` — deployment opt-in, not implicit.
2. **Processing state is a new additive table, not a documents mutation.** `document_processing`
   (document_id PK/FK, status CHECK `pending/processing/ready/failed`, declared_charset nullable,
   last_error nullable and bounded, last_job_id nullable, updated_at). `documents` stays
   metadata-only (F1-03 decision); the processing row is the pipeline's state machine.
   States: `pending` → `processing` → `ready` | `failed`, plus the replay transitions
   `pending → pending` (re-arm with new charset), `processing → processing` (crash replay; the job
   claim guard is the single-writer lock), and `ready → processing` (re-delivered job; dedup
   decides). Every transition is audited with resource context.
3. **Encoding ladder is strict and total, never silently corrupting.** BOM sniff (UTF-8/UTF-16)
   first; then the user-declared charset (small allowlist, stored on the processing row as the
   correction path), which fails loudly when it cannot decode; then strict UTF-8; then Latin-1,
   which is byte-transparent (total and reversible) but flagged `fallback=True` in the result.
   Probabilistic detection is out — a wrong guess corrupts content silently; a flagged reversible
   fallback does not. A wrong-but-decodable declaration wins and is reversible.
4. **TXT validation before any decode:** declared content type must be `text/plain` (family),
   object size within the re-checked bound, and the stored SHA-256 must match the streamed bytes
   (integrity against bit rot between upload and ingestion). Malformed input lands in `failed`
   with a bounded, actionable `last_error` — a stable safe state, never a crash loop.
5. **The TXT extractor is the pipeline.** A `TextExtractor` port (application layer) with
   `TxtExtractor` as the first adapter: bytes → decoded text → `build_document_from_text` (F2-02).
   Future formats (Markdown, PDF) implement the same port; the normalization/tokenization stage is
   shared and never format-specific.
6. **Idempotency and dedup are one mechanism, refined by implementation.** Enqueue idempotency key
   `ingest:{document_id}:{reference.sha256_hex}:{charset or "auto"}` — the same bytes under the same
   charset never enqueue twice; the same bytes under a corrected charset are a new run. On run:
   content-addressed dedup (same source hash AND identical canonical JSON) skips the save and marks
   `ready` — a crash between `save_version` and the state update replays as a no-op, so a retry
   cannot duplicate nodes or tokens. Version numbers are contiguous per document (service-level,
   per ADR 0015): each successful ingestion of *changed content* is version N+1. A re-request of
   already-ingested bytes short-circuits (existing job id, `ready`); a request whose collapse lands
   on a terminal (`dead`/`cancelled`) job is refused with the correction path in the message.
   Details in ADR 0017, decisions 2–4.
7. **The job payload is still a pointer.** The task claims the job, reads authoritative state
   (document, processing row, latest object reference) from PostgreSQL, and reads object bytes from
   storage by key. No document bytes ever travel in the broker message.
8. **Endpoints are owner-scoped and boring.** `POST /api/v1/documents/{id}/ingestion` (request
   ingestion; requires a completed object reference; returns the job, 202) and
   `GET /api/v1/documents/{id}/processing` (state read). Same actor/tenant policy as uploads; the
   OpenAPI golden is regenerated — an endpoint without a reviewed contract does not exist here.

## Tasks

- [x] F2-03-a — Domain (`app/domain/ingestion.py`: processing states + transitions, decode ladder,
      TXT validation policy) and migration 0006 (`ingest_document` job type, `document_processing`).
- [x] F2-03-b — Ports + adapters: `DocumentProcessingRepository` (SQLAlchemy + in-memory),
      `ObjectReferenceRepository.find_latest_for_document`, `TextExtractor` port, `TxtExtractor`
      adapter; `IngestionService` (application) with the run/retry/dedup logic.
- [x] F2-03-c — Worker task `app/workers/ingest.py` (queue `jobs.ingest`), compose wiring, document
      endpoints + OpenAPI regeneration.
- [x] F2-03-d — Tests: hermetic (ladder, service success/retry/dedup/failure paths) and container
      suite against real Postgres + Redis + Garage (upload → ingest → ready, duplicate execution,
      encoding matrix, malformed input).
- [x] F2-03-e — ADR 0017 + task doc evidence.
- [x] V-1 — `make ci` green + deliberate failure verified + container suites.
- [x] C-1 — Commits sized under the review budget + native review + merge.

## Evidence

- F2-03-a/b/c: implemented inline (delegation unavailable; see blockers). Domain
  `app/domain/ingestion.py`; migration `0006_document_processing.py` (CHECK `ingest_document`,
  `document_processing` table); ports/adapters (`DocumentProcessingRepository` SQLAlchemy +
  in-memory, `find_latest_for_document`, `TextExtractor`/`TxtExtractor`); `IngestionService`
  (application) with request/run/dedup/correction logic; worker `app/workers/ingest.py` on queue
  `jobs.ingest` with jittered backoff and bounded failure records; endpoints
  `POST /documents/{id}/ingestion` (202) and `GET /documents/{id}/processing`; OpenAPI golden
  regenerated (+231 lines, both endpoints and schemas present).
- Design corrections found by the failing tests (recorded per ADR 0017): charset in the
  idempotency key; `pending→pending`, `processing→processing` (resume), `ready→processing`
  (replay) transitions; content-addressed dedup; terminal-collapse refusal; request-time no-op for
  already-ingested bytes. A test premise was corrected: cp1252 strict only fails on its 5 undefined
  bytes (0x81…), and the cp1252/latin-1 divergence test needed a byte where the codecs differ
  (0x80, the euro sign).
- F2-03-d: hermetic suite 22 tests green; container suite 4 tests green against real PostgreSQL
  with migrations 0001–0006 (`make test-ingestion`, new Makefile target). Full hermetic gate:
  440 passed, 29 skipped; mypy clean (63 files); ruff clean.
- F2-03-e: ADR 0017 written.
- V-1: `make ci` green; deliberate-failure check recorded below.
- C-1: work-unit commit `6e11d29` (19 files, +2478) on `feature/f2-03-safe-txt-ingestion`;
  native review lineage `review-86649388997b2c05`, tier medium, lens review-reliability,
  **APPROVED**, authority burned (consumed revision b270e81d). 4 informational findings
  (non-blocking, recorded as later work): R3-001 `application/ingestion.py:229-239` (WARNING),
  R3-002 `api/documents.py:74-79` (WARNING), R3-003 `test_ingestion.py:219-227` (SUGGESTION),
  R3-004 `application/ingestion.py:224-227` (SUGGESTION). Merge --ff-only to main + docs commit
  (ADR 0017 + this doc) + push recorded in the session log.

## Blockers and notes

- Delegation (explore/worker/verify) is unavailable this session: the runtime rejects every
  subagent route with "Select an existing worktree in the same Git clone as this session" because
  the session root is not a Git clone. Inline implementation, reported as fallback.
- Container suites (`make test-schema`, `test-storage`, `test-jobs`) require the Compose stack; the
  parent runs them via `make`, never hermetically.
