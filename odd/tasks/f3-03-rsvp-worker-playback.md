# F3-03 — RSVP Worker Playback

Feature: fixed-RSVP playback driven by a Web Worker, with the deterministic F3-02 timing engine,
immediate pause/seek, drift telemetry, and a degraded main-thread fallback.

Plan source: `PLAN_RSVP.md` Fase 3, package F3-03. Prerequisite: F3-02 (engine) done.

## Allowed edit surfaces

- `apps/web/workers/**` (scheduler core + worker entry)
- `apps/web/features/rsvp/**` (playback UI)
- `apps/web/app/**` (playback route, css)
- `apps/web/lib/api.ts` (playback tokens client)
- `apps/api/app/application/ports.py`, `apps/api/app/adapters/canonical_repos.py`,
  `apps/api/app/application/content.py`, `apps/api/app/api/content.py` (playback tokens read path)
- `apps/api/tests/**` (new tests), `apps/api/migrations/**` (none needed)
- `packages/contracts/**` (regenerated), docs

## Tasks

- [x] T-1 Backend: `tokens_in_document_order` port method + SQLAlchemy implementation ordered by
      `(span_start, node_stable_id, ordinal)`; `ContentService.read_tokens_for_playback` with the
      same ownership/version-pinning rules as the page reads; `GET
      /api/v1/documents/{id}/tokens` returning the whole pinned list (`PlaybackTokensResponse`);
      contracts + client regenerated (`make contracts`, `make client`).
- [x] T-2 Scheduler core (`apps/web/workers/scheduler-core.ts`): pure class, absolute-timeline
      targets (no relative-delay chains), drift reported once per incident beyond 50 ms, immediate
      pause (pending tick cancelled + state guard), resume re-anchors without a burst, seek from
      any state, last frame presented for its full duration before `ended`.
- [x] T-3 Worker entry (`rsvp-scheduler.worker.ts`): tiny wire protocol
      (`start/pause/resume/seek/destroy` → `frame/paused/ended/drift`); no network in the worker —
      the plan arrives complete, which is the offline guarantee.
- [x] T-4 Playback UI (`features/rsvp/RsvpReader.tsx`): fetch whole token list once, build plan
      client-side with `buildPlan` (deterministic, POLICY_VERSION pinned), transport = worker with
      a main-thread `LocalTransport` fallback sharing the same core; ORP pivot highlight, space
      play/pause, arrows seek (clamped), scrubber, WPM control that rebuilds the plan while keeping
      the user's position (same first-token frame); `prefers-reduced-motion` disables the pulse;
      drift surfaces as honest device telemetry ("no afecta la lectura").
- [x] T-5 Route `app/documents/[document_id]/rsvp/page.tsx` + CSS (`rsvp-*` classes in
      `reader.css`).
- [x] T-6 Tests: `scheduler-core.test.ts` (6: order, pause/resume, seek, drift-once, last-frame
      duration, empty-plan guard) + `RsvpReader.test.tsx` (6: ORP render, play-through to ended,
      immediate pause without catch-up, keyboard, WPM rebuild keeps position, load error). RED
      observed by removing the state guard in `advance()` (pause let the pending tick through);
      reverted and GREEN.
- [x] T-7 Gates: web `vitest` 29 passed ×4 runs, `tsc --noEmit`, `next lint`, `next build`
      (standalone); api `pytest` 488 passed/37 skipped; `ruff`, `mypy` (70 files), `make ci` all
      green. One non-reproducible failure in a combined parallel run did not recur in 4 isolated
      runs and one concurrent engine+web run; watch for flakiness in future runs.
- [x] T-8 Commit as a reviewable work unit on `feature/f3-03-rsvp-worker-playback`; native review;
      merge `--ff-only`; push.

## Decisions

- **Plan built client-side.** The engine is deterministic and runs in the browser; a server plan
  endpoint would add a trust boundary without removing determinism. Revisit only if a server-side
  policy roll-out (changing `policy` per deployment) becomes real (F8 adaptation).
- **Whole-token read by design.** Playback must survive network loss, so the entire token list
  (bounded by the ingestion size cap) is fetched once before playing. Honest trade-off documented
  in the endpoint docstring; pagination would only move the same bytes.
- **One scheduler core, two transports.** Worker (normal) and main-thread fallback share the exact
  tested class; the wire protocol is deliberately tiny and the worker never touches the network.
- **Resume does not re-fire the frame event.** The current frame is still on screen; resume only
  schedules its remaining duration, so the UI never sees a duplicate frame index.
- **Drift is telemetry, not reading difficulty.** Reported once per incident beyond 50 ms with an
  explicit "no afecta la lectura" message (F2-02 honesty rules carry over).
- **Deliberate failure (RED)**: removing `advance()`'s playing-state guard made the
  pause-immediately test fail; reverted.

## Evidence

- API suite: 488 passed / 37 skipped. Web suite: 29 passed (engine 27 + web 29 across packages).
- `make ci`: all gates green (lint, typecheck, tests, contracts, secrets, audit).
- Native review: lineage `review-d3bb160e0c85ff1e` (medium, review-reliability, budget 200) — APPROVED, authority burned; 5 informational findings (R3-empty-token-list-untested, R3-resume-full-duration, R3-token-cast-no-validation, R3-worker-drift-never-cleared, R3-worker-no-onerror) parked as future cleanup.
