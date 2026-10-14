# Cleanup — Accumulated Informational Review Findings (F3-03..F3-06)

Feature: resolve the 24 informational findings the F3 native reviews parked as future cleanup —
F3-03×5 (`review-d3bb160e0c85ff1e`), F3-04×8 (`review-066b1f018b6d513b`), F3-05×5
(`review-63f43fcb65127c0a`), F3-06×6 (`review-944754e356179769`).

Plan source: `PLAN_RSVP.md` follow-ups; each finding's identity is the review's finding id, not a
new product decision. Every item below is classified: **fix** (with its mechanism), **doc** (the
behavior is deliberate; the documentation was wrong), or **accept** (recorded with the reason).

## Allowed edit surfaces

- `apps/web/workers/{scheduler-core,rsvp-scheduler.worker}.ts`, `apps/web/features/rsvp/RsvpReader.tsx` (+ tests)
- `apps/web/lib/reading.ts` (+ `reading.test.ts`), `apps/web/features/reading/mode-sync.ts` (+ tests)
- `apps/web/features/library/{UploadForm,useProcessingGate}.tsx`
- `apps/web/app/documents/[document_id]/rsvp/page.tsx`
- `apps/api/app/adapters/{sqlalchemy_repos,memory/reading}.py`, `apps/api/app/application/uploads.py`
- `apps/api/app/api/{uploads,schemas}.py`, `packages/contracts/**` (part_size field), `apps/api/tests/**`

## Findings and dispositions

### F3-03 (worker playback) — 5

1. `R3-empty-token-list-untested` — **fix**: test the empty-token error path in
   `RsvpReader.test.tsx`.
2. `R3-resume-full-duration` — **doc**: resume re-anchors the timeline, so the on-screen frame gets
   its full duration again (not the elapsed remainder). Deliberate (recorded in F3-03); the
   docstring claimed "remaining time". Fix the docstring.
3. `R3-token-cast-no-validation` — **fix**: validate the wire token fields (`typeof` checks) instead
   of blind `as` casts; a malformed token is an honest error, not a corrupt plan.
4. `R3-worker-drift-never-cleared` — **fix**: reset the per-frame drift flag in `start()` (like
   `seek()` does) and clear the stale drift warning when playback restarts.
5. `R3-worker-no-onerror` — **fix**: `worker.onerror` disposes the worker and falls back to the
   LocalTransport (the degraded main-thread path), instead of a silent dead UI.

### F3-04 (reading sessions/events) — 8

6. `pagehide-flush-lossy` (WARNING) — **fix**: `keepalive: true` on the batch fetch plus a
   `pagehide` listener, so the final flush survives unload; total losslessness stays impossible and
   the doc says so.
7. `position-race` (WARNING) — **fix**: conditional position upsert — a stale `updated_at` may not
   overwrite a newer row (SQL `WHERE updated_at <= incoming`, same rule in the memory mirror); test
   that an older write loses.
8. `retry-timer-untracked` (WARNING) — **fix**: track the backoff retry timer and clear it in
   `dispose()`; a disposed recorder no longer fires background retries.
9. `sql-dedup-catchall` (WARNING) — **fix**: only a unique violation (PG 23505) is a duplicate; any
   other `IntegrityError` (e.g. FK violation on an unknown session) re-raises as a contract error;
   test.
10. `container-audit-expr` — **fix**: `audit=FixedClock(start=BASE_TIME) and _NullAudit()` was a
    bogus truthy expression; use `_NullAudit()`.
11. `dead-seq-base` — **fix**: remove the vestigial `nextSeqBase`/`currentSeq` (always 0; the
    monotonic `seq` field is the real counter).
12. `localstorage-guard` — **fix**: `ensureDeviceId()` tolerates a throwing `localStorage` (private
    mode) with an in-memory fallback.
13. `playback-ended-unwired` — **fix**: the `ended` handler records the `playback_ended` event (the
    vocabulary member no client ever emitted).

### F3-05 (mode sync) — 5

14. `malformed-version-param` (WARNING) — **fix**: parse `?v=` strictly (`Number.isSafeInteger`);
    a malformed version is `null` (honest mismatch), not `NaN`.
15. `fallback-doc-mismatch` — **doc**: `nodeToFrameIndex` returns 0 for an unknown node — the
    recorded decision — but the docstring describes a "nearest following" fallback that the last
    branch does not implement; align the comment with the behavior.
16. `frameindex-not-reset` — **fix**: same mechanism as (4): the scheduler's drift/anchor state
    resets on `start()`, which is the path the WPM rebuild takes.
17. `persist-untested` — **fix**: a reader test asserts the position PUT (body + mode) fires on seek.
18. `redundant-play-ternary` — **fix**: `start(playing ? frameIndex : frameIndex || startFrame)` →
    `start(frameIndex || startFrame)`.

### F3-06 (VS1 journey) — 6

19. `R3-002` (`sqlalchemy_repos.py` reading-row sweep) — **fix**: the `getattr(rowcount)` fallback
    hides a wrong return type; use a typed `CursorResult` cast so mypy and the runtime agree.
20. `R3-003` (`api/uploads.py` part endpoint) — **fix**: `put_part` caps the relayed body at the
    configured `part_size` (and rejects an empty part); an oversized part is a 422, not an
    unbounded read into storage. Test.
21. `R3-004` (`UploadForm.tsx` slice math) — **fix**: the start-upload response carries the
    server-declared `part_size_bytes`; the client slices by it instead of recomputing
    `ceil(size / partCount)`. Contracts + client regenerated.
22. `R3-005` (`UploadForm.tsx` etag) — **fix**: validate the part response's `etag` is a non-empty
    string before recording it; completion never reports a forged or empty ETag.
23–24. `R3-006`/`R3-007` — the original advisory texts were not retained after the authority burn;
    re-derived by self-review of the same surfaces: **fix** the missing double-submit guard in
    `UploadForm` (a second file selection during `working` overlapped the running upload), and the
    file input is disabled while working. Self-review of the remaining F3-06 surfaces surfaced no
    further candidate-caused defects worth a change.

## Tasks

- [x] T-1 API group: findings 7, 9, 19, 20, 21 (backend half), 10; tests for the position race,
      the dedup re-raise, and the part-size cap; contracts regen. RED observed on (7).
- [x] T-2 Web group: findings 1, 2, 3, 4, 5, 6, 8, 11, 12, 13, 14, 15, 16, 17, 18, 21 (web half), 22, 23–24.
- [x] T-3 Gates: API suite, web suite, `tsc`/lint/build, `make ci`.
- [x] T-4 Commit(s), native review, merge, push; update this doc with commit evidence.

## Evidence

- RED (T-1): three new tests failed against the pre-fix code — the stale-position write won,
  the oversized part was accepted, and the FK-violation event was swallowed as a duplicate
  (`1 failed` hermetic, `2 failures` container). Reverted nothing manually: the fixes themselves
  turned them GREEN (observed after each implementation step).
- Gates: API 504 passed / 43 skipped; container `make test-reading` OK (6 tests); web 50 passed;
  mypy clean (74 files); `make ci` all green.
- Commits: `4639600` (api), `86d79cf` (web), merged FF to main and pushed.
- Native review: lineage `review-f264e16bb629de55` (medium, review-reliability, 19 files / 479
  lines) — APPROVED, authority burned; 4 new informational findings (R3-onerror-stuck-playing,
  R3-position-race-toctou, R3-randomuuid-catch, R3-upload-tail-bytes) recorded below as the next
  generation of follow-ups.

## Next generation (recorded, not acted on)

- `R3-onerror-stuck-playing` (`RsvpReader.tsx`): after a worker error swaps to the LocalTransport,
  a playing session keeps its `playing` state while the replacement transport is idle.
- `R3-position-race-toctou` (`sqlalchemy_repos.py`): the get-then-guard is a TOCTOU window;
  a conditional `UPDATE ... WHERE updated_at <= ?` would make the ordering atomic.
- `R3-randomuuid-catch` (`RsvpReader.tsx`): `crypto.randomUUID()` in the fallback path is outside
  the try, so a degraded environment could still throw there.
- `R3-upload-tail-bytes` (`UploadForm.tsx`): with the server-declared part size, the final
  part-count arithmetic should assert full byte coverage (no dropped tail).

## Status

Done.
