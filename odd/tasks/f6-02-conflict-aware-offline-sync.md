# F6-02 — Conflict-aware offline synchronization

Package VS4.2: sync positions and events idempotently after reconnect, with a durable offline
mutation queue, a sync worker, visible sync state, and policy-first conflict handling. Design:
ADR 0035. Predecessors: F3-04 (sync-ready server contract), F6-01 (PWA shell + offline store).

## Specs

S1 (verbatim): "Objective: Sync positions, annotations, events, and assessment attempts idempotently after reconnect."
S2 (verbatim): "Steps: Use client IDs and device sequences; queue mutations; deduplicate batches; define furthest-confirmed position plus explicit bookmark behavior; use version checks for annotations; surface conflicts."
S3 (verbatim): "Deliverables: Offline mutation store, sync worker, conflict UI."
S4 (verbatim): "Acceptance criteria: Reconnect does not duplicate events; conflicting annotations are never silently overwritten; sync state is visible."
S5 (verbatim): "Verification: Long disconnect; reordered batches; two devices; service-worker update during pending sync."
S6 (verbatim): "Risks/notes: Append-only events and mutable annotations require different conflict policies."

S7 (scope decision, user 2026-10-19): annotations do not exist as an entity (no package builds
them before F6-02). The annotation conflict policy (S2/S4/S6) is implemented as a tested pure
core with no entity or UI; the entity belongs to a future package. Assessment attempts have no
syncable client surface today (no offline attempt capture); the queue is generic so they can
attach later.

## Tasks

- T1 (S1-S7): ADR 0035 + this document. Route: docs.
- T2 (S2, S3): mutation store core — queue ops with client mutation IDs, per-device sequence,
  dedup on confirmed outcome, bounded with visible count; thin IndexedDB wrapper
  (`lib/sync-store-core.ts` + `lib/sync-store.ts`). Route: RED-first vitest.
- T3 (S2, S4, S6, S7): sync policy core — furthest-confirmed position resolution, explicit
  bookmark override, annotation version-check conflict policy (pure, no entity)
  (`lib/sync-policies.ts`). Route: RED-first vitest.
- T4 (S2, S3, S4): sync worker core — drain in per-device sequence order, one batch at a time,
  replay-safe against the F3-04 endpoints, per-mutation outcomes, bounded backoff, visible state
  machine (`lib/sync-worker.ts`); durable offline capture for reading events/positions.
  Route: RED-first vitest.
- T5 (S3, S4): sync state UI — pending/syncing/failed counts with failed reasons and explicit
  discard, surfaced in the account nav. Route: RED-first vitest.
- T6 (S1, S4): wire the readers' offline paths through the queue (position/event capture offline
  → flush on reconnect). Route: RED-first vitest.
- T7 (S4, S5): plan marks, evidence, honest verification notes (long disconnect, reordered
  batches, two devices, SW update during pending sync — structural + decision tests; browser-level
  races stay pilot verification per F6-01 S5). Route: docs.

## Log

- L1 (2026-10-19) — "F6-02" (user picked F6-02 over processing the P2 backlog). Exploration
  found: the F3-04 server contract is already sync-ready (client IDs, per-device sequence,
  idempotent batch replay, `is_late` for late events); the client's event buffer is in memory and
  best-effort ("an unload can still eat the final in-memory batch"); annotations do not exist as
  an entity (the plan's only mentions are F2-05 dedup context and F7-03 staleness note). One
  scope question was asked; the user chose "Acotar F6-02 a lo que existe" → S7. Cycle: ADR 0035 +
  this doc, then T2-T7 on a feature branch, RED-first, gates, native review, merge FF, push.
- L2 (2026-10-19) — T2-T6 complete on `feature/f6-02-offline-sync`, each RED-first:
  `e7546bb` mutation store core (client mutation IDs idempotent, per-device sequence, confirm
  removes exactly one, bound drops oldest with visible count) + thin IndexedDB wrapper
  (`rsvp-offline-sync`, logout wipes it); `81346f1` policy core (furthest-confirmed by token
  identity, explicit bookmark wins, unresolvable anchors skipped-and-reported; version-check
  conflict policy for the future annotation entity, S7); `422cd56` drain core (strict per-device
  order, stop at first failure with a kept reason, replays safe by F3-04 idempotency);
  `8c46476` SyncStatus (pending/syncing/failed with reasons, explicit discard);
  `9716e2f` wiring (failed PUTs of position captured durably enveloped with their document;
  retryably-failed event batches captured keyed by each event's own id; SyncLoop drains on
  start/reconnect/interval and feeds SyncStatus in the account nav; logout wipes the queue).
  Verification: web suite 126 tests / 19 files green, typecheck clean, `make ci` — see L3.
  Honest scope per S5: long disconnect, reordered batches, and dedup are pinned by decision
  tests over the cores; the two-device story rides F3-04's per-device model; the browser-level
  races (SW update during pending sync, real unload) remain pilot verification, as in F6-01 S5.
- L3 (2026-10-19) — Native review `review-598eb7e31491e027` APPROVED (tier medium, lenses risk +
  readability + reliability, 24 files, 1475 lines, correction budget 200 unused). Authority
  burned: `consumed sha256:eb7316f0…` (`gentle-ai.review-acknowledged/v1`). The reliability
  reviewer's CRITICAL finding (R3-001, `sync-store.ts:71-96`) was **refuted** by the refuter —
  it did not block. 10 advisory findings are non-blocking, none opens a correction, none reopens
  this review; transcribed from the native closure record (full reviewer prose lives in the
  native store revision, not inline): R1-001 (risk, WARNING, `lib/sync-store.ts:84-107`),
  R1-002 (risk, SUGGESTION, `lib/use-sync-loop.ts:24-37`), R1-003 (risk, SUGGESTION,
  `lib/sync-store.ts:104-113`), R2-best-cast (readability, SUGGESTION, `lib/sync-policies.ts:70`),
  R2-discard-confirm-name (readability, WARNING, `lib/use-sync-loop.ts:71-77`),
  R2-event-csrf-asymmetry (readability, SUGGESTION, `lib/use-sync-loop.ts:32-47`),
  R3-002 (reliability, WARNING, `lib/use-sync-loop.ts:24-32`), R3-003 (reliability, WARNING,
  `features/rsvp/RsvpReader.tsx:298-310`), R3-004 (reliability, WARNING,
  `lib/sync-store.ts:106-114`), R3-005 (reliability, WARNING, `lib/use-sync-loop.ts:24-28`).
  All 10 go to the informational backlog (round-3 doc, F6-02 section) for triage with locations
  to re-read; they are separate later work, never a reason to re-run this review.

