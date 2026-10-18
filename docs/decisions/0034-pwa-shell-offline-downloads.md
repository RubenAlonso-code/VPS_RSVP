# ADR 0034: PWA shell and explicit offline downloads (F6-01)

- Status: accepted
- Date: 2026-10-19
- Package: F6-01 — Establish PWA shell and explicit offline downloads
- Prerequisites honored: F3-01..F3-05 (same-origin proxy, cookie sessions, contract-typed
  client, CSP).

## Context

The plan (F6-01) requires an installable PWA whose application shell works offline, with
user-selected document downloads — without caching authenticated APIs indiscriminately.
Downloaded content must open offline, tokens must never appear in cache keys or URLs,
unavailable content must be clearly marked, and logout must clean every local store. The web
client is Next.js 15 (app router) talking to the API same-origin through the rewrite proxy
(F3-01); sessions are first-party cookies plus CSRF double-submit (F3-06), so no bearer token
ever appears in a URL today — the offline layer must preserve that property.

## Decisions

- **D1 — Installable shell, versioned service worker.** A same-origin `manifest.webmanifest`
  (standalone display, generated icons) plus `public/sw.js` carrying a `SW_VERSION` constant.
  The SW precaches the shell asset set on install, cleans stale-version caches on activate, and
  claims clients. Its decision logic lives in an extractable core module (`sw-core`) so vitest
  exercises versioning and cache-cleanup decisions without a browser, mirroring the scheduler
  worker precedent.
- **D2 — The service worker never touches `/api/*`.** The SW serves shell assets from the
  versioned shell cache and passes every `/api/` request straight to the network — authenticated
  responses are never stored under SW control, not even transiently. Cache keys are shell asset
  URLs scoped by the version prefix; no request URL can enter a cache from an API call.
- **D3 — Explicit downloads live in IndexedDB, driven by page code.** A per-document download is
  a user action in the library. The page fetches the document's canonical content pages through
  the normal authenticated client and stores the parsed reading payload (text nodes, tokens
  needed for playback, language, title) in an IndexedDB database (`rsvp-offline`), keyed by
  document id with a schema version. Offline reading reads that store directly; the network path
  is unchanged for non-downloaded documents.
- **D4 — Quota is checked before storing.** Before writing a download, the store reads
  `navigator.storage.estimate()` and refuses with a clear typed error when the payload does not
  fit the remaining budget. A failed download leaves no partial entry (single-transaction write).
- **D5 — Protected local-store policy, documented honestly.** Only canonical reading payloads
  are stored offline — never original uploaded files, never credentials. IndexedDB content is
  plain browser storage: the platform provides no user-verified encryption at rest, and remote
  revocation of a device's copy is impossible. The download UI states this in plain language
  (device loss exposes locally downloaded text; logout wipes it). This is the plan's risk note
  answered honestly, not a gap.
- **D6 — Logout wipes everything offline.** The logout flow deletes the `rsvp-offline` database
  and every cache the SW owns before clearing the session. Revocation on the server side cannot
  reach an already-downloaded copy; the honest mitigation is the documented local wipe on the
  device the user controls.
- **D7 — Unavailable content is marked, never silent.** The library marks each document
  `available offline` / `not downloaded` / `unavailable` (processing or failed). The reader,
  when offline with no download, renders a clear unavailable state instead of an error.

## Consequences

- The reader gains an offline branch: when the document is downloaded, playback sources tokens
  from IndexedDB; the online path is byte-for-byte unchanged.
- The SW is deliberately boring: shell cache + network passthrough. Everything dynamic stays in
  page-controlled IndexedDB, where ownership, quota, and cleanup are explicit.
- F6-02 (conflict-aware sync) builds on the same store: downloaded-but-offline sessions queue
  there later.
- Tests: vitest covers `sw-core` decisions (cache cleanup, version handling), the offline store
  core (keying, quota refusal, atomic write), and the logout wipe; the live stack smoke checks
  installability and the offline read path in the browser.
