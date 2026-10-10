# 0012 — Resumable private uploads: presigned parts, server-side assembly, streamed hashing

- Status: accepted
- Date: 2026-10-08
- Deciders: RSVP maintainers
- Related: [ADR 0006](0006-object-storage-provider.md), [ADR 0010](0010-authorization-boundary.md), [ADR 0011](0011-postgresql-persistence.md), `docs/architecture/uploads-and-object-storage.md`

## Context

F1-03 moves document originals into private object storage. Three forces shape the decision:

1. **The API process must never hold a whole file.** The plan's memory constraint is a hard one:
   originals are user documents of unbounded size, and a monolith that buffers them scales its memory
   with its least careful client's largest upload.
2. **The bucket is private and unconditionally so.** ADR 0006 chose Garage as the S3-compatible
   provider; nothing in it is ever publicly readable. Every byte that reaches it must travel under a
   credential that is scoped, short-lived, and auditable.
3. **The ports are synchronous and the identifiers are opaque** (ADR 0011). An async storage client or
   a sequential key scheme would fork the codebase's execution or leak its shape.

## Decision

1. **Parts travel browser → storage over presigned PUT URLs; the API never holds file bytes.** The
   service pre-issues one URL per expected part (derived from the declared size and the configured
   part size, default 8 MiB), and re-issues URLs for any part numbers on request, so an interrupted
   upload resumes without a second "start".
2. **Presigned URLs are bearer capabilities with a short TTL (15-minute ceiling), and are never
   logged.** They appear in exactly two response bodies (`UploadStarted`, `ReissuedPartUrls`) and in
   no log line, error, or status response. The status schema has no URL field, so the guarantee is
   structural. Leaking one grants a single-part PUT for minutes; leaking a log full of them grants
   the file.
3. **Object keys carry the authorization boundary.** Every object an upload touches lives under
   `tenants/{tenant_id}/uploads/{upload_id}/` (assembled original at `.../original`). The prefix is
   the blast radius: abort and cleanup delete by prefix, so a lifecycle job can never reach outside
   one upload's own namespace, and the layout mirrors tenant isolation physically.
4. **Completion assembles server-side, and the SHA-256 is computed by streaming the assembled object
   in fixed-size chunks.** The client reports `(part_number, etag)` pairs; the service validates the
   list (non-empty, strictly increasing, distinct, ETag required, part numbers within S3's multipart
   vocabulary) before storage sees it, assembles via multipart complete, and hashes by streaming —
   memory stays constant whatever the file size. The assembled size is re-checked against the quota
   after assembly: the declaration is a claim, not a control, and an over-quota result is deleted,
   never kept.
5. **Ownership is per user, not per tenant, and denials are information-free.** Only the document's
   owner touches its upload; a wrong tenant, a wrong user, and a nonexistent resource are the same
   `AuthorizationDenied` → the same 403 envelope, with the real reason only in the audit log (ADR
   0010).
6. **Expiry is a decision against the `Clock` port, enforced lazily and swept eagerly.** An upload
   past its deadline (default 24 h) fails the next use with `UploadExpired` → 410 Gone and is marked
   `expired` in that same call; a bounded, resumable cleanup pass (`cleanup_expired`, exposed as
   `make storage-cleanup`) sweeps overdue uploads so their parts do not linger until someone tries.
   Aborting an already-aborted or expired upload is a no-op; aborting a completed upload is refused —
   "abort" must never become a delete of the document's original.
7. **Quota applies twice: on the declared size before any storage call, and on the assembled size at
   completion.** Refusing an over-quota declaration is cheap; refusing an over-quota reality is
   necessary. A post-assembly violation deletes the object and marks the upload aborted.

## Consequences

- The storage contract (bucket, key, multipart vocabulary) is isolated in the `ObjectStorage` port;
  S3/Garage and in-memory adapters are interchangeable behind it, and the unit suite is hermetic.
- Storage contract tests against in-container Garage are a separate, container-run suite (like the
  F1-02 schema tests); the hermetic suite proves the use-case rules over any adapter.
- Celery does not enter until F1-04, which will schedule the same `cleanup_expired` entrypoint this
  package ships as `make storage-cleanup`.
- A completed upload's object reference records bucket, key, size, content type, and streamed
  SHA-256, giving ingestion (F1-04) an integrity anchor without re-reading the file.
