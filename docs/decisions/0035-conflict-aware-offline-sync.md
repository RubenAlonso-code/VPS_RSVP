# ADR 0035 — Conflict-aware offline synchronization (F6-02)

Date: 2026-10-19. Status: accepted. Predecessors: 0034 (PWA shell), 0031 (transparent insights).

## Context

F3-04 made the reading domain sync-ready on the server: clients generate their own session and
event IDs, number events with a per-device sequence, batch them whenever they can, and the server
never rewrites history — replayed batches report duplicates instead of re-ingesting, and late
events are accepted with an honest `is_late` flag. F6-01 added the PWA shell and explicit offline
downloads.

Two gaps remain. First, the client's event buffer is in memory and best-effort ("an unload can
still eat the final in-memory batch" — `lib/reading.ts`), so a long disconnect loses mutations.
Second, there is no reconnect story at all: no durable queue, no position policy across devices,
no visible sync state.

The plan's F6-02 spec names annotations as a sync target. Annotations do not exist as an entity —
no package builds them before F6-02 (user decision 2026-10-19: scope this package to what
exists; the annotation conflict policy is designed and pinned as a tested decision core, the
entity itself belongs to a future package).

## Decisions

- **D1 — Sync what exists, policy-first for what does not.** The mutation queue carries reading
  events and position updates. The annotation conflict policy (version checks, never silently
  overwrite, surface conflicts) is implemented as a tested pure core with no entity attached, so
  the future annotation package reuses it instead of inventing its own.
- **D2 — The queue is durable and page-owned.** Offline mutations live in IndexedDB
  (`rsvp-offline-sync`), separate from the F6-01 read-payload store. Each mutation carries a
  client mutation ID (UUID) and the per-device sequence. The service worker never owns the queue:
  sync runs in page context, so a service-worker update cannot lose pending work. The queue is
  bounded (drop-oldest) with the count visible, never silently unbounded.
- **D3 — Ordering and deduplication stay per device.** Mutations flush in per-device sequence
  order, one batch at a time. The server's existing idempotency (dedup on event id and per-device
  sequence) makes replays safe; the client removes a mutation only after its confirmed outcome,
  so a crashed flush replays, never duplicates.
- **D4 — Furthest-confirmed position wins; the bookmark is explicit.** On reconnect, the restored
  position is the furthest position confirmed by token identity (`node_stable_id`, `token_ordinal`,
  `version`). A user-set bookmark overrides the furthest-confirmed rule — it is a deliberate act,
  not a race winner. Position conflicts across devices are resolved deterministically, never
  silently for the user: the outcome is visible.
- **D5 — Version-checked mutation policy.** A mutation that depends on mutable state carries the
  version it was made against. A version mismatch is a surfaced conflict, not a silent overwrite
  or a silent discard. The annotation entity will attach this policy when it exists.
- **D6 — Sync state is visible.** Pending, syncing, and failed states are shown in the UI. A
  failed mutation stays queued with its reason (F6-01 D7 honesty); only an explicit user action
  discards it.
- **D7 — Service-worker update during pending sync.** The queue survives by construction
  (IndexedDB owned by the page, worker re-reads the queue on start). Browser-level E2E for the
  update race remains pilot verification, stated honestly in the feature doc.

## Consequences

- Reading offline no longer loses events or positions after a reload or SW update.
- The client gains a small sync worker and a visible sync state; the server needs no new
  endpoints — it already speaks idempotent batches.
- The future annotation package inherits a tested conflict policy instead of designing one under
  sync pressure.
