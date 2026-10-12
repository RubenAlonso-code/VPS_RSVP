# 19. Deletion and deduplication foundations

Date: 2026-10-11

## Status

Accepted (package F2-05, closes Phase 1B)

## Context

F2-04 gave readers content ranges and a Markdown export; nothing yet gave users the right to
leave. The plan's Phase 1B exit criteria require "deletion and deduplication foundations": a user
can delete their document and its extracted data — database rows, stored objects, derived artifacts
— and identical uploads in a tenant can safely share one stored object without ever sharing
permissions, annotations, or progress.

Three forces collide:

1. **Ownership is a tenant guarantee.** The object storage layer is dumb bytes; if two uploads
   stored the same bytes twice, deleting one document could not safely delete "the" object without
   knowing whether another document still needs it. Either bytes are never shared, or sharing must
   be counted and tenant-scoped.
2. **Deletion must be honest, not theatrical.** A tombstone that says "deleted" while rows remain,
   or a job that claims success while the broker may redeliver, breaks the contract. Backups,
   however, expire asynchronously — live removal and backup expiry are different clocks and the
   state must say so.
3. **Every operation must survive partial failure.** The sweep touches canonical rows, the
   processing row, reference rows, storage objects, upload rows, and the document row. A crash
   between any two steps must leave a state the retry can converge from.

## Decision

**Dedup shares bytes only, tenant-scoped, behind a flag.** At upload completion (off by default:
`UPLOAD_DEDUP_ENABLED=false`), after streaming the SHA-256, the service looks up an existing
reference with the same `sha256_hex` **in the same tenant**. A hit means the just-assembled object
is deleted and the new reference points at the existing `(bucket, key)` — the object is
reference-counted by its rows, not by a mutable blob manifest. Everything else stays per-upload:
content type, upload id, document id, permissions. Bytes in another tenant are invisible to the
lookup; dedup never merges accounts. Re-running a completion against the same bytes is a no-op by
the same content-addressed rule as ingestion (F2-03): same hash plus same canonical JSON means the
upload is already recorded.

**Deletion state is a tombstone row that outlives the document.** Migration 0007 creates
`document_deletions` keyed by `document_id` with **no foreign key to documents** — the row must
survive the death of the row it describes, or "was this document deleted?" becomes unanswerable.
The state machine is closed (`pending → running → completed`, `running → failed`,
`running → running` for crash replay, `failed → running` for retry) and lives in the domain where
ingestion's lives, with the same bounded-error discipline (500 characters).

**Deletion is asynchronous, one job type, one idempotency key.** `DELETE /api/v1/documents/{id}`
records the tombstone and enqueues a `delete_document` job with key `delete:{document_id}` — the
same request twice collapses onto one job. A completed tombstone makes the request an honest no-op
(reported as completed, nothing re-runs); a dead-job collapse (attempts exhausted) refuses with an
actionable correction path instead of queueing work that can never run. The sweep order is
FK-safe: canonical tokens → nodes → versions → processing row → reference rows → storage objects →
upload rows → document row → `completed` + report.

**Storage removal is reference-counted, deferred when shared.** The sweep deletes a stored object
only when no other reference row names its `(bucket, key)`. A shared object is *deferred*, counted
in the report — the honest signal that live removal is not (yet) complete for those bytes, while
the deleting document's data is fully gone.

**The report is the receipt, and it distinguishes clocks.** `DeletionReport` counts canonical
versions, tokens, references, uploads, objects deleted and deferred — and always sets
`backups_pending: true` while backup expiry remains asynchronous. A completed tombstone answers
"what happened to my data" without pretending backups vanished instantly.

**Retry is honest about one known gap.** A crash between the reference-row delete and the storage
delete orphans the object: the retry finds no reference rows to re-drive the storage delete, and
the sweep does not re-discover orphans from storage side. The tombstone still converges
(`failed → completed` on retry; metadata always converges); the orphaned object is unreachable by
any surviving row, never serves any document, and backup expiry is the final backstop. Closing
that gap needs a storage-side orphan scan, which is future work and deliberately not faked here.

**Worker and queue follow ADR 0013.** The task mirrors the ingestion worker: claim → sweep →
succeed; on failure, record, requeue while attempts remain, and self-schedule redelivery with
jittered exponential backoff on the same queue. The worker consumes a dedicated `jobs.delete`
queue: a poisoned deletion cannot starve ingestions, and deletion is exactly the work you want
isolated.

## Consequences

- Identical bytes in a tenant share one object; deleting one document never removes bytes another
  document's reference still counts. The shared-object contract is proven against real PostgreSQL
  (`test_deletion_container.py`).
- "Delete my document" is idempotent end to end: request twice, redeliver the job, retry a failed
  sweep — each converges to one completed tombstone and one report.
- The tombstone survives the document, so a client can poll
  `GET /api/v1/documents/{id}/deletion` after the 404 on the document itself becomes permanent.
- The dedup flag defaults off: the reference-counting machinery exists and is tested, but tenants
  opt in. This keeps the blast radius of a new storage-sharing mode bounded while its foundations
  are exercised.
- Known gap (orphaned objects after a mid-sweep crash) is documented, not hidden; it is unreachable
  data, and a storage-side scan is future work.
