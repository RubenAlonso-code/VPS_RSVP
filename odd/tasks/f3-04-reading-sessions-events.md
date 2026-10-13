# F3-04 — Reading Sessions, Positions, and Append-Only Events

Feature: resumable reading progress and append-only behavior events, batched and idempotent,
without making analytics a prerequisite for reading.

Plan source: `PLAN_RSVP.md` Fase 3, package F3-04. Prerequisites: F1-02, F3-01, F3-03 (done).

## Allowed edit surfaces

- `apps/api/app/domain/reading.py` (new), `apps/api/app/application/{ports,reading}.py`
- `apps/api/app/adapters/{sqlalchemy_repos.py,memory/reading.py}` (new repo + ORM rows)
- `apps/api/app/api/{reading.py,schemas.py}`, `apps/api/app/{main,runtime}` wiring
- `apps/api/migrations/versions/0008_reading_*.py`
- `apps/api/tests/**` (new tests)
- `apps/web/lib/reading.ts` + tests; minimal hook in `apps/web/features/rsvp/RsvpReader.tsx`
- `packages/contracts/**` (regenerated), `Makefile`, docs

## Tasks

- [x] T-1 Domain (`domain/reading.py`): `ReadingSession` (client-generated id, device, mode),
      `ReadingPosition` (references canonical token identity: node_stable_id + token ordinal +
      version + mode anchor), `ReadingEvent` (client UUID id, per-device seq, closed event-type
      vocabulary, payload JSON with size cap, `is_late` computed at ingest), batch result types,
      `ReadingSummary` carrying `computation_version`.
- [x] T-2 Migration `0008_reading_events.py`: `reading_sessions`, `reading_positions`
      (unique per device+document), `reading_events` (append-only; PK event id; unique
      `(device_id, seq)`; FKs to documents with tenant indexes; no UPDATE path in code).
- [x] T-3 Ports + adapters: `ReadingRepository` protocol; SQLAlchemy implementation (batch insert
      with conflict-aware dedup, position upsert, per-device watermark, summary query);
      `InMemoryReadingRepository` mirroring semantics for hermetic tests.
- [x] T-4 `ReadingService`: register_session (idempotent on client id), ingest_events (idempotent
      retries: duplicates reported, late events accepted with `is_late`, gaps allowed, per-event
      result list), upsert/get position, summary recomputation (`reading-summary-v1`).
- [x] T-5 API: `POST /documents/{id}/reading/sessions`, `POST
      /documents/{id}/reading/events` (batch), `PUT/GET /documents/{id}/reading/position`,
      `GET /documents/{id}/reading/summary`; contracts + client regenerated.
- [x] T-6 Tests: hermetic service tests (dedup, duplicates idempotent, late events, watermark,
      summary version), API contract tests, container tests against real Postgres (duplicate
      batch retry idempotent; position upsert across devices; crash-resume via position read).
- [x] T-7 Web batching (`lib/reading.ts`): `ReadingEventRecorder` with buffer, size+interval
      flush, visibilitychange flush, bounded retry with backoff; server dedup makes retries safe;
      hook position reporting into `RsvpReader` (pause/seek/ended). Unit tests.
- [x] T-8 Deliberate failure (RED) → revert; `make ci` green; commit; native review; merge; push.

## Decisions

- **Client-generated IDs everywhere** (session id, event id): the client can work fully offline;
  the server treats IDs as opaque UUIDs and dedups on PK conflict.
- **Per-device sequence**: unique `(device_id, seq)` is the dedup key for retries; gaps are allowed
  (never reject honest liveness); late events (seq ≤ watermark at arrival) are stored with
  `is_late` and never mutate history — summaries only advance monotonically.
- **Position references token identity**: `(node_stable_id, token_ordinal, version)` — F3-05's
  mode-sync contract anchors on the same stable id.
- **Append-only**: no code path updates or deletes `reading_events`; the migration's downgrade
  drops tables (irreversible-by-design, documented).
- **Summary is derived and versioned**: `computation_version: "reading-summary-v1"`; rebuildable
  from the event store.
- **Event vocabulary closed**: playback_started, playback_paused, playback_ended, seek,
  position_report, mode_switch; unknown types are rejected at the edge.

## Evidence

- API suite: 500 passed / 41 skipped (hermetic). Container suite `make test-reading`: 4 passed
  against real Postgres (throwaway database; retried-batch idempotence, late-event flagging,
  per-device positions, summary version).
- Web suite: 34 passed (recorder batching/retry/dedup 5, reader+blocks+library 29). `tsc`,
  `next lint`, `next build` green. `make ci`: all gates green.
- Deliberate failure (RED): removing the `(device_id, seq)` dedup key from the in-memory repo made
  `test_same_sequence_with_a_new_event_id_is_a_duplicate` fail; reverted and GREEN. The same
  guarantee in SQL is the `uq_reading_events_device_seq` unique index (IntegrityError → duplicate).
- Native review: lineage `review-066b1f018b6d513b` (medium, review-reliability, budget 200) — APPROVED, authority burned; 8 informational findings (WARNINGs: pagehide-flush-lossy, position-race, retry-timer-untracked, sql-dedup-catchall; SUGGESTIONs: container-audit-expr, dead-seq-base, localstorage-guard, playback-ended-unwired) parked as future cleanup.
