# F6-01 — PWA shell and explicit offline downloads

VS4's first package: installable PWA, versioned service worker over a versioned shell cache,
explicit per-document downloads into IndexedDB, quota checks, a protected local-store policy,
and logout cleanup. Design: ADR 0034.

## Specs

- S1 (plan F6-01 Objective, verbatim): "Cache the application shell and user-selected document
  ranges without caching authenticated APIs indiscriminately."
- S2 (plan F6-01 Steps, verbatim): "Add manifest/service worker versioning, offline shell,
  explicit download UI, storage quota checks, protected local-store policy, and
  logout/revocation cleanup behavior."
- S3 (plan F6-01 Deliverables, verbatim): "Installable PWA and offline library state."
- S4 (plan F6-01 Acceptance criteria, verbatim): "Downloaded content opens in both modes
  offline; tokens never appear in cache keys/URLs; unavailable content is clearly marked."
- S5 (plan F6-01 Verification, verbatim): "Browser offline E2E; service-worker upgrade; quota
  exceeded; logout cleanup."
- S6 (plan F6-01 Risks/notes, verbatim): "Browser encryption and remote revocation have platform
  limits; document those limits honestly."

## Tasks

- T1 (S2, S3) — manifest.webmanifest + generated icons + layout metadata/link: the app is
  installable. Route: inline. Commit: feature branch.
- T2 (S1, S2, S4) — `sw-core` decision module (RED first: version cleanup, shell cache naming,
  API passthrough rule) + `public/sw.js` + client registration in the layout. Route: inline.
  Commit: feature branch.
- T3 (S1, S2, S4) — offline store core (RED first: keying by document id, schema version, atomic
  write, quota refusal from `storage.estimate`) + IndexedDB wrapper. Route: inline. Commit:
  feature branch.
- T4 (S2, S4) — download action + per-document offline state in the library (available offline /
  not downloaded / unavailable). Route: inline. Commit: feature branch.
- T5 (S4) — reader offline branch: downloaded documents read their payload from IndexedDB;
  offline without a download renders a clear unavailable state. Route: inline. Commit: feature
  branch.
- T6 (S2, S5) — logout cleanup: wipe the `rsvp-offline` database and every SW-owned cache. Route:
  inline. Commit: feature branch.
- T7 (S5, S6) — gates (`npm run lint/typecheck/test` in apps/web, `make ci`), live smoke of the
  offline path, native review, merge FF + push. Route: inline.

## Log

- L1 (2026-10-19) — "pasamos al siguiente paquete" (after the P1/P2/P3 backlog and the F4-04
  re-review closed): the next plan package post-VS3 is F6-01, the first VS4 package. Standing
  authorizations apply (commit, native review cycle, merge FF, push).
- L2 (2026-10-19) — Tasks T1-T6 implemented in six work-unit commits on the feature branch
  (5a42bc7 docs, 65d6b3f T1+T2, 547a03d T3, b60989c T4, 15aa7e2 T5, 2bfe09d T6); web suite
  75 tests green, typecheck/lint clean, `make ci` passed. Live smoke: rebuilt web container
  serves manifest.webmanifest (application/manifest+json), sw/sw.js and sw/sw-core.mjs
  (application/javascript), icons (image/png), and the home page links the manifest. Honest
  scope note: the offline playback path itself is pinned by unit tests of the decision cores
  (sw-core, offline-store-core, offline-download); a scripted browser-offline E2E does not exist
  in this repo yet, so the browser-level offline walk is documented as future verification
  (S5's "Browser offline E2E" remains a manual/pilot step).
- L3 (2026-10-19) — Native review `review-f36293e9d8f7246f` (medium tier, readability + reliability,
  22 files, 1199 lines, correction budget 200): APPROVED, no blockers, no correction offered;
  authority burned (`consumed 5bf36409`). Twelve informational findings, transcribed in full
  (the P3 lesson — ids alone are not enough for later triage). They are unprocessed backlog
  material for the next cleanup batch:
  - `R2-anchor-duplication` (SUGGESTION) `RsvpReader.tsx:233-247` — the anchor-restoration logic
    (version match + nodeToFrameIndex + setStartFrame) is duplicated between the network and
    offline paths.
  - `R2-language-default` (SUGGESTION) `offline-download.ts:90-92` — the download falls back to
    `language || "es"`: an arbitrary hardcoded default when a content page served no language.
  - `R2-offline-hint-condition` (SUGGESTION) `RsvpReader.tsx:252-257` — the offline guidance
    suffix is appended based on a payload-presence condition that is easy to misread.
  - `R2-opaque-logout-arg` (WARNING) `LogoutButton.tsx:19` — `logout("")` passes an opaque empty
    base URL instead of `API_BASE_URL`.
  - `R2-remove-silent` (WARNING) `DocumentLibrary.tsx:90-95` — handleRemove does not surface a
    failure to remove a download; the mark would silently stay.
  - `R3-download-partial-silent` (WARNING) `offline-download.ts:36-42` — a failure mid-cursor-walk
    propagates, but the library shows a generic message without distinguishing partial causes.
  - `R3-logout-empty-arg` (SUGGESTION) `LogoutButton.tsx:20` — same empty-base-URL call from the
    reliability lens.
  - `R3-logout-silent-failure` (WARNING) `LogoutButton.tsx:15-26` — a wipe or logout failure has
    no catch: unhandled rejection, the user never learns the wipe failed.
  - `R3-offline-fallback-masks-server-errors` (WARNING) `RsvpReader.tsx:216-248` — the offline
    fallback triggers on any fetch failure, including 5xx while online, which can mask a server
    error as an offline state.
  - `R3-offline-version-anchor` (SUGGESTION) `TraditionalReader.tsx:86-99` — the offline render
    leaves versionId null, so `?at=` anchors cannot pin a version offline.
  - `R3-remove-unhandled-rejection` (WARNING) `DocumentLibrary.tsx:90-95` — the void-awaited
    remove handler can raise an unhandled rejection.
  - `R3-wipe-deletes-foreign-caches` (WARNING) `offline-store.ts:114-119` — wipeServiceWorkerCaches
    deletes every cache, including foreign ones the SW itself declares "not ours to manage".

