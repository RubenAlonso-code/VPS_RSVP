# cleanup-informational-findings-4 — the ten F6-02 native-review advisories

Closes the last open backlog items: the ten advisories from F6-02's native review
`review-598eb7e31491e027` (APPROVED, medium; authority burned; non-blocking). Locations are the
authoritative record (full prose lives in the native store); triage decides per finding from
reading the code at each location.

## Specs

- **S1:** "R1-001 — risk, WARNING — `apps/web/lib/sync-store.ts:84-107`" — the enqueue
  read-modify-write spans two transactions; the drop path's `store.clear()` rewrite can erase a
  concurrent enqueue.
- **S2:** "R1-002 — risk, SUGGESTION — `apps/web/lib/use-sync-loop.ts:24-37`" — `sendMutation`
  casts payloads without validation; a malformed stored row must degrade to a failed send, not
  produce a garbage URL.
- **S3:** "R1-003 — risk, SUGGESTION — `apps/web/lib/sync-store.ts:104-113`" —
  `confirmSyncMutation` computes on a separate read then deletes; the decision and the delete
  belong in one transaction.
- **S4:** "R2-best-cast — readability, SUGGESTION — `apps/web/lib/sync-policies.ts:70`" — the
  `best as {...}` cast is redundant after the null check.
- **S5:** "R2-discard-confirm-name — readability, WARNING — `apps/web/lib/use-sync-loop.ts:71-77`"
  — the loop's `discard` callback calls `confirmSyncMutation`; the name must state the intent.
- **S6:** "R2-event-csrf-asymmetry — readability, SUGGESTION — `apps/web/lib/use-sync-loop.ts:32-47`"
  — the reading-event POST sends no CSRF headers while the position PUT does. Triage upgraded with
  evidence: `WriterDep = csrf_protect` on `ingest_events` means a cookie-session POST without
  `X-CSRF-Token` is refused 403 — and the online path (`reading.ts` `defaultPostBatch`) has the
  same defect, so no browser event batch could ever have been accepted.
- **S7:** "R3-002 — reliability, WARNING — `apps/web/lib/use-sync-loop.ts:24-32`" — a rejecting
  `send` (fetch throws on network failure) escapes `drainDeviceQueue` and the `triggerDrain` IIFE,
  leaving `syncing` stuck true and the loop dead until reload.
- **S8:** "R3-003 — reliability, WARNING — `apps/web/features/rsvp/RsvpReader.tsx:298-310`" — the
  durable-capture loop awaits each enqueue; one rejection abandons the remaining events and is
  never surfaced.
- **S9:** "R3-004 — reliability, WARNING — `apps/web/lib/sync-store.ts:106-114`" — same
  transaction shape as S3; deduped with it.
- **S10:** "R3-005 — reliability, WARNING — `apps/web/lib/use-sync-loop.ts:24-28`" — same defect
  as S7 on the events branch; deduped with it.

## Tasks

- **T1** [S1-S10] — this feature doc + visible todo. Route: docs.
- **T2** [S7,S10,S6,S2,S5] — sync-loop reliability batch: send-rejection containment (drain +
  loop), CSRF headers on both event POST paths, payload guard in `sendMutation`, discard naming.
  RED-first per behavior change. Route: inline.
- **T3** [S1,S3,S9] — sync-store transaction batch: one-transaction enqueue, one-transaction
  confirm. Route: inline.
- **T4** [S4,S8] — policies cast removal + per-event capture containment extracted to a testable
  helper. Route: inline.
- **T5** [S1-S10] — gates (`make ci`), feature-doc log, merge FF, push, memory.

## Log

- **L1** (2026-10-19) — "F6-02 Los 10 avisos" (user picked the advisory batch over F7-03).
  Permanent authorization covers commit, FF merge, push. Processing follows the round-1/3
  pattern: read each location, decide from evidence, RED-first where behavior changes, one
  work-unit commit per batch.
- **L2** (2026-10-19) — All ten advisories closed on `feature/cleanup-round4-p4`. Triage
  upgraded two of them with evidence beyond the reviewer's readability label: R2-event-csrf-
  asymmetry (S6) is a real break — `WriterDep = csrf_protect` refuses cookie-session event
  POSTs without the token, and neither the sync loop nor `reading.ts`'s online `defaultPostBatch`
  echoed it, so no browser event batch could ever have been accepted; R3-002/R3-005 (S7) is a
  loop-killing wedge — a rejecting send escaped both `drainDeviceQueue` and the `triggerDrain`
  IIFE, leaving `syncing` stuck true until reload. Evidence: containment + CSRF + payload guard
  + naming (`53ad65e`, RED 7 failed → 27 passed), one-transaction enqueue/removal (`5c6813b`,
  race reproduced red at 5001 > MAX then green; first direct tests for the IDB wrapper, via
  fake-indexeddb), per-event capture + cast removal (`3ad9d18`, forEach → for-of so tsc tracks
  assignments without the cast). Full gates: `make ci` green; web 181+ tests, tsc clean.
  Honest notes: R1-002's malformed-payload guard degrades to a failed outcome rather than
  attempting repair; the CSRF defect means event batches were never delivered from a browser —
  server-side dedup makes replay-after-fix safe (no data was lost, only delayed).
