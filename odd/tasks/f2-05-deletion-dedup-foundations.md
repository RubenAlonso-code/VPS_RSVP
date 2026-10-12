# F2-05 — Deletion and deduplication foundations

Feature document for package F2-05 of Phase 1B (`docs/architecture/PLAN_RSVP.md`), the last
package of the phase.

**Objective:** delete user data across database, objects, and derived artifacts while safely
reusing policy-compatible stored bytes; report the deletion's state honestly.

**Prerequisites:** F1-03 (storage), F1-04 (jobs), F2-03 (ingestion) — all satisfied.

## Scope decisions

1. **Dedup shares bytes, never rows that carry ownership.** At upload completion, after the
   streamed SHA-256 is computed, an exact-hash lookup scoped to the same tenant finds an existing
   reference with the same digest; when one exists, the just-assembled object is deleted and the
   new reference points at the *existing* `(bucket, key)`. The reference keeps its own
   `content_type`, `upload_id`, and `document_id`: permissions, annotations, and progress never
   merge — only identical bytes are shared (the plan's first acceptance criterion, by construction).
   Dedup is tenant-scoped and policy-flagged (a setting), off by default until proven.
2. **Deletion is reference-counted over `(tenant, bucket, key)`.** Several references may share one
   stored object after dedup. Deleting a document removes its references and deletes from storage
   only the objects whose last reference in that tenant just disappeared. A shared artifact can
   therefore never be deleted prematurely (the plan's second acceptance criterion).
3. **The tombstone is a `document_deletions` row; the document row is really deleted.** The
   deletion record (PK `document_id`) carries the closed status machine `pending → running →
   completed | failed` (plus `running → running` crash replay and `failed → running` retry), a
   typed report (versions, tokens, references, objects deleted, objects deferred as shared), a
   bounded `last_error`, and timestamps. A client polls `GET /documents/{id}/deletion` even after
   the document itself is gone; a re-request of a completed deletion is an idempotent no-op.
4. **The deletion worker is one idempotent sweep.** `delete_document` job (queue `jobs.delete`,
   idempotency key `delete:{document_id}`): purge canonical tokens/nodes/versions, purge the
   processing row, purge references (computing storage deletions by refcount), purge uploads,
   delete the document row, then finalize the report and mark `completed`. Every step tolerates
   already-deleted state, so a retry after a partial failure converges — the plan's "partial
   deletion retry". `completed` distinguishes live removal from backup-retention completion: the
   report notes that backup expiry is asynchronous (plan risk note).
5. **Cache invalidation is honest about what exists.** There is no derived cache to invalidate yet
   (F2-04's reads hit PostgreSQL directly); the progress bus receives the job's transitions like
   every other job. The consistency check the plan asks for is the refcount rule plus the
   container tests asserting storage matches references after deletion.
6. **Endpoints are owner-scoped.** `DELETE /api/v1/documents/{id}` (202, tombstone id) and
   `GET /api/v1/documents/{id}/deletion` (status read, works post-deletion). Same actor/tenant
   policy; OpenAPI regenerated.
7. **No export/derived artifact store exists yet** (F2-04 export renders on read), so "derived
   artifacts" today are the canonical rows themselves — purged by the sweep.

## Tasks

- [ ] F2-05-a — Domain `app/domain/deletion.py` (status machine, record, report), migration 0007
      (`delete_document` job type + `document_deletions`), ports + adapters
      (`DocumentDeletionRepository` SQL/memory, `find_by_hash` on references, delete methods on
      canonical/documents/uploads/reference repositories).
- [ ] F2-05-b — Dedup at upload completion (`UploadService`, tenant-scoped hash lookup, assembly
      discarded on reuse) with tests proving bytes-only sharing.
- [ ] F2-05-c — `DeletionService` (request path + idempotent worker sweep with refcounted storage
      deletion) + canonical purge method.
- [ ] F2-05-d — Worker task `app/workers/delete.py`, compose wiring, endpoints, OpenAPI
      regeneration.
- [ ] F2-05-e — Tests hermetic (status machine, dedup, sweep idempotence, refcount safety) and
      container (real Postgres: shared-artifact reference test, partial-deletion retry,
      object/database consistency); ADR 0019 + evidence.
- [ ] V-1 — `make ci` green + deliberate failure verified + container suites.
- [ ] C-1 — Commits sized under the review budget + native review + merge + push.

## Evidence

Pending.

## Blockers and notes

- Delegation remains unavailable this session (session root is not a Git clone). Inline
  implementation, reported as fallback.
- Informational findings from F2-02/F2-03/F2-04 native reviews remain tracked as a later cleanup
  pass, out of scope here.
