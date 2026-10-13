# F3-06 — VS1 End-to-End Acceptance Journey

Feature: prove the whole VS1 slice works against the real local stack — sign in → upload TXT →
processing → ready → read in both modes → switch without losing position → pause/resume → resume
position → delete — with Playwright driving a real browser over real Postgres, real object storage,
and the real worker (AI/OCR disabled).

Plan source: `PLAN_RSVP.md` Fase 3, package F3-06 (gate "Phase 1 / VS1"). Prerequisites: F3-01..F3-05 (done).

## Allowed edit surfaces

- `e2e/**`, `playwright.config.ts`, root `package.json` (Playwright tooling)
- `apps/web/features/library/**` (upload form, delete button, processing gate)
- `apps/web/app/documents/[document_id]/page.tsx`, `app/page.tsx`, `app/reader.css`
- `apps/api/app/application/uploads.py`, `app/api/uploads.py`, `app/adapters/{ports,s3_storage,memory/storage}.py` (part upload)
- `apps/api/app/application/deletion.py`, `app/application/ports.py`, `app/adapters/{memory,sqlalchemy_repos}.py`, `app/domain/deletion.py` (reading-row sweep)
- `apps/api/app/adapters/celery_publisher.py`, `compose.yaml` (broker routing)
- `Makefile`, `docs/operations/**`, task doc

## Tasks

- [x] T-1 Multipart upload path: `ObjectStorage.upload_part` port (+ S3 and memory adapters),
      `UploadService.put_part` (owned/active/unexpired, part-number validation), API endpoint
      `PUT /documents/{id}/uploads/{uid}/parts/{n}` (raw body), contracts + client regenerated.
      Tests: 2 new in `test_upload_service.py` (25 passed). RED observed by breaking the ownership
      guard (`put_part` accepting a foreign document); reverted and GREEN.
- [x] T-2 Web upload surface: `UploadForm` (create doc → start upload → server-proxied part PUTs →
      complete → request ingestion → navigate), `DeleteDocumentButton` (confirm + DELETE 202),
      CSRF double-submit headers on all browser writes (`csrfWriteHeaders` in `lib/config.ts`).
- [x] T-3 Playwright journey: `e2e/vs1.spec.ts` (register → upload → wait ready → read traditionally
      → switch to RSVP → play/pause (immediate pause honored) → switch back with anchor → delete →
      content API answers 401/403/404 to a stranger). Workers 1, baseURL from `E2E_BASE_URL`.
- [x] T-4 Processing gate: the document page polls the processing row and shows an honest
      pending/failed state before rendering the reader (`useProcessingGate.tsx`); the reader mounts
      only when the canonical version is ready.
- [x] T-5 Integration fixes the journey forced out (each a real bug, not a test artifact):
      compose worker `-Q` parsed as config pairs (crash-loop at boot); `CeleryJobPublisher` routed
      `ingest_document` to a task name/queue nobody registers (explicit `_TASK_ROUTES` now pins
      module + queue per job type); the document page fetched content that did not exist yet
      (T-4); the deletion sweep skipped reading rows so the FK from `reading_positions` refused the
      delete (`ReadingRepository.delete_for_document` + sweep step + report field). RED observed by
      skipping the sweep step (1 test failed); reverted and GREEN.
- [x] T-6 `make test-e2e` / `make test-smoke` real targets (stub `exit 1` removed), acceptance
      evidence in `docs/operations/vs1-acceptance.md`.
- [x] T-7 Gates: API 502 passed / 41 skipped; mypy clean (74 files); web 46 passed, `tsc` + lint +
      build green; E2E 2 passed (7.7s) against the full stack; `make ci` green.
- [x] T-8 Commit, native review, merge, push; VS1 gate recorded in `PLAN_RSVP.md`.

## Decisions

- **Server-proxied part upload.** garage is not browser-reachable (internal endpoint, host-bound
  signature), so the API relays part bytes and returns the real ETag; completion reports only
  ETags the server actually received — no invented integrity.
- **The journey is the contract.** Every fix above came from running the real path; hermetic tests
  cannot see broker routing, CSRF wiring, or FK cross-package interactions.
- **Processing is visible.** Uploading navigates immediately; the gate shows pending/failed honestly
  instead of a reader error that looks like data loss.
- **Stale wrong-queue messages are left in place** (dev stack): the fix is forward routing; purging
  broker internals is not a product behavior.

## Evidence

- RED (T-1): foreign-document `put_part` accepted → 2 tests failed → revert.
- RED (T-5): sweep skips reading rows → `test_sweep_purges_everything_and_finalizes_the_report`
  failed (`reading_rows_deleted == 3` assertion) → revert.
- GREEN: API 502 passed / 41 skipped; web 46 passed; E2E 2 passed (7.7s).
- Commits: `065458f` (api), `4355358` (web), this branch (e2e + tooling + docs), plus the
  review correction `fix(web)` (R3-001: transient poll failures kept the gate polling).

## Status

Done.
