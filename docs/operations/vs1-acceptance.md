# VS1 Acceptance Evidence — F3-06

What the "Phase 1 / VS1" gate ran against the real local stack (real Postgres, real object storage,
real worker, AI/OCR disabled), per `PLAN_RSVP.md` Fase 3, package F3-06.

## The journey (`e2e/vs1.spec.ts`, Playwright, one worker, no mocks)

1. Register a fresh account through the real `/login` page (CSRF + session cookies).
2. Upload a synthetic TXT document from the browser through the whole multipart path: create
   document → start upload → server-proxied part PUTs → complete → ingestion request.
3. See the honest processing state, then the reader when the canonical version is ready.
4. Read traditionally; switch to RSVP; play; pause (frames freeze immediately — wall time during a
   pause must not advance frames); resume; switch back to the traditional reader with the anchor
   (`?at=`) preserved (F3-05 contract).
5. Delete the document (confirm dialog); the library no longer lists it.
6. A stranger request against the deleted document's content API answers 401/403/404 — deletion is
   real, and authorization does not resurrect content (F2-05 + F2-04 boundary).

## Results (2026-10-13)

- `make test-smoke` — stack healthy (`/api/healthz` 200 through the proxy).
- `make test-e2e` — **2 passed (5.3s)**.
- API suite — 502 passed / 41 skipped; mypy clean (74 files).
- Web suite — 46 passed; `tsc`, `next lint`, `next build` green.
- `make ci` — all green.

## Integration defects the journey forced out (fixed in this package)

1. **Worker crash-loop at boot**: `compose.yaml` passed three separate arguments after `-Q`, which
   Celery parses as config key-value pairs. Fixed to one comma-separated list.
2. **Broker routing to nothing**: `CeleryJobPublisher` templated the raw job-type value
   (`app.workers.ingest_document.process` / queue `jobs.ingest_document`) while the worker registers
   `app.workers.ingest.process` and consumes `jobs.ingest`. Replaced with an explicit
   `_TASK_ROUTES` map (module, queue) per job type. Hermetic tests could never see this.
3. **Reader before ready**: the document page fetched content that did not exist yet and showed a
   dead error instead of the promised processing state. Added the processing gate
   (`useProcessingGate.tsx`), polling every 2s with an honest failed state.
4. **Deletion sweep missed reading rows**: F3-04 added `reading_positions` after the F2-05 sweep;
   the FK from positions to documents refused the delete. Added
   `ReadingRepository.delete_for_document` and a sweep step that reports
   `reading_rows_deleted`. RED observed by skipping the step (1 test failed); revert and GREEN.
5. **CSRF on browser writes**: upload, delete, and position PUT needed the double-submit header
   (`csrfWriteHeaders`); the login page already set the cookie.

## Known follow-ups (non-blocking)

- Stale wrong-queue messages from before fix 2 remain in the dev broker; routing is forward-fixed.
- `anchorBefore` may legitimately be empty at the very top of a document; the journey asserts anchor
  preservation in the RSVP → traditional direction, which is the F3-05 contract.
