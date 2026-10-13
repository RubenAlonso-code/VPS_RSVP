# F3-05 — Mode Synchronization (Traditional ↔ RSVP)

Feature: switch between the traditional reader and RSVP playback instantly without losing the
semantic position.

Plan source: `PLAN_RSVP.md` Fase 3, package F3-05. Prerequisites: F3-01, F3-02, F3-04 (done).

## Allowed edit surfaces

- `apps/web/features/reading/**` (new: mode-sync contract + control)
- `apps/web/features/reader/TraditionalReader.tsx` (switch control)
- `apps/web/features/rsvp/RsvpReader.tsx` (anchor seek, version check, position persistence)
- `apps/web/app/documents/[document_id]/rsvp/page.tsx` (`?at=`, `?v=` params), `app/reader.css`
- tests; task doc

## Tasks

- [x] T-1 Canonical position contract (`mode-sync.ts`): `(version, node_stable_id, token_ordinal,
      mode)`; node-anchored mapping both directions — `nodeToFrameIndex` (exact first-token frame,
      nearest-following fallback, unknown node → 0) and `frameToNodeAnchor` (clamped);
      `otherModeHref` builds the `?at=&v=` URL; repeated mapping is stable (layout and pagination
      cannot change the stored identity).
- [x] T-2 `ModeSwitch` control: one anchor-preserving link to the other mode; rendered by the
      traditional reader (with its live `stable_id` anchor) and by the RSVP playback view (with the
      current frame's node anchor and version).
- [x] T-3 Switch transaction on the RSVP side: `?at=` + `?v=` params drive `initialNodeAnchor` /
      `anchorVersion`; a version match seeks to the anchor's frame immediately (on screen before
      the first play); a version mismatch ignores the anchor honestly and starts at the top.
- [x] T-4 Position persistence (F3-04 store): pause, seek, and end PUT the resumable position
      (token identity) best-effort; the recorder keeps batching events.
- [x] T-5 Tests: `mode-sync.test.ts` (10: mapping at start/middle/end, token-less headings,
      round-trips, clamping, hrefs); 2 new reader tests (anchor seek with version match, honest
      version-mismatch start). RED observed by making `nodeToFrameIndex` ignore the anchor (4
      tests failed); reverted and GREEN.
- [x] T-6 Gates: web 46 passed; `tsc`, `next lint`, `next build` green; `make ci` all green;
      commit; native review; merge; push.

## Decisions

- **Node-anchored, not offset-anchored.** Both modes already speak node `stable_id` (F3-01 anchor,
  F2-04 token identity); the switch maps node → frame via the deterministic plan, so layout changes
  and pagination cannot move the stored position.
- **"What you see is what you keep."** The switch preserves exactly the position on screen;
  "furthest position wins" is rejected (it breaks rereading). Explicit bookmarks stay out of scope
  (no bookmark feature exists yet in VS1).
- **Version mismatch is honest, not best-effort**: a pinned anchor whose version differs from the
  served version starts at the top rather than guessing a location in a changed document.
- **Position persistence rides the F3-04 store** (PUT position, token identity); cross-device
  resume uses the same per-device position endpoints — the E2E "another device" case lands with
  F3-06's Playwright journey.
- **Deliberate failure (RED)**: `nodeToFrameIndex` forced to return 0 → 4 mapping tests fail;
  reverted.

## Evidence

- Web suite: 46 passed (10 new mode-sync, 2 new reader). `make ci`: all gates green.
- Native review: lineage `review-63f43fcb65127c0a` (medium, review-reliability, budget 188) — APPROVED, authority burned; 5 informational findings (WARNING: malformed-version-param; SUGGESTIONs: fallback-doc-mismatch, frameindex-not-reset, persist-untested, redundant-play-ternary) parked as future cleanup.
