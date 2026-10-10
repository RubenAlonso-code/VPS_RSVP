# F1-03 — Private object storage and resumable uploads

Plan reference: `docs/architecture/PLAN_RSVP.md` (F1-03, Phase 1A). Branch:
`feature/f1-03-private-object-storage`, stacked on `main` at `d3969a1`.

**Objective:** Stream originals to quarantine/private storage without buffering whole files in API
memory, with owner-scoped resumable multipart uploads.

**Status:** complete, review pending

## Scope decisions

1. **Garage, not MinIO, for the adapter target.** The plan text says "MinIO for local development",
   but ADR 0006 (F0-02) already chose Garage as the S3-compatible provider and the compose stack
   bootstraps bucket + key. The adapter is therefore plain S3 (boto3, sync — the ports are sync),
   tested against Garage in-container. MinIO remains a valid deployment target of the same adapter.
2. **Sync boto3.** Every port in this codebase is synchronous; introducing an async client would be a
   second execution model. Pins: `boto3` (latest stable at time of work).
3. **Migration 0002 covers `documents`, `uploads`, `object_references`.** Uploads need document rows
   to attach to (documents = tenant/user-owned metadata created with or by the upload). Immutable
   versions wait for the canonical model (F2), ingestion jobs for F1-04 — recorded as the data
   migration order's step 2 being split across F1-03/F1-04.
4. **Object keys carry tenant scoping.** Key convention: `tenants/{tenant_id}/uploads/{upload_id}/`
   plus part objects and the assembled object, so storage-level layout mirrors authorization.
5. **Lifecycle cleanup is a callable job, not a Celery task.** Celery arrives in F1-04; F1-03 ships
   the cleanup entrypoint (port method + `make storage-cleanup` target) that F1-04 will schedule.
6. **Streaming hash without full buffering.** The API never holds a whole file: parts go
   browser→storage via presigned PUT URLs; completion assembles server-side (multipart complete),
   and the sha256 is computed by streaming the assembled object in chunks.

## Tasks

- [x] F1-03-a — Domain (uploads.py), storage/repo ports, UploadService use cases.
- [x] F1-03-b — S3ObjectStorage (sync boto3) + in-memory adapter; streamed sha256; presigned part
      URLs capped at 15 min.
- [x] F1-03-c — Migration 0002 + SQLAlchemy repos + composition (`build_upload_service`).
- [x] F1-03-d — API endpoints (6 routes), schemas, error mapping, wiring.
- [x] F1-03-e — Tests: 23 service unit tests, 12 API tests, cleanup-entrypoint tests, boundary
      update, 4 in-container Garage contract tests.
- [x] F1-03-f — ADR 0012, operator doc, Makefile (`storage-cleanup`, `test-storage`), env.example.
- [x] V-1 — Full gate verified with deliberate failure.
- [x] C-1 — Work-unit commit.

**C-1 commit identity (chained pair):** `b4cc9bf` — `feat(storage): add the storage core — port,
adapters, and upload use cases` (13 files, ~1717 lines) and `12efedf` — `feat(storage): add upload
endpoints, tests, and lifecycle operations` (16 files, ~3150 lines), both on
`feature/f1-03-private-object-storage`, based on `main` at `d3969a1`.

**Review note:** the first native attempt over the single combined commit was stopped by the provider
with `lens_context_budget_exceeded` (29 files exceeded the reviewer context budget; no lineage was
created). The work unit was restructured into the two chained commits above and each was reviewed as
its own candidate: `review-5b5f7bafbc1fcef1` (core) and `review-55088d032fcb20c0` (surface), both
risk medium, one review-reliability lens each, both **approved** with only informational findings,
and both authorities burned. Splitting used a detached checkout of the core commit (never a hard
reset); the surface commit waited on a temporary branch deleted after review.

## Evidence

### Delegation

Two writer passes (same `gentle-ai-worker` via `repository_root`): (1) storage core — domain, ports,
adapters, migration 0002, composition; it found the working tree already carried most of this from an
earlier aborted pass, verified it, and closed two gaps (boto3 pin, env.example tunables). (2) API
layer, tests, Makefile, ADR 0012, operator doc. The parent closed the reported service gap
(`part_upload_urls` now validates part numbers before presigning) with its test, fixed lint/format
nits, and owns contract regeneration and container verification.

### V-1 verification

- `make migrate`: exit 0; live database gained `documents`, `uploads`, `object_references` (9 tables
  total); indexes verified, including the partial unique index `uq_uploads_active_document` (one
  active upload per document) and `uq_object_references_bucket_key`.
- `make test-schema`: 10/10 OK — the migration round-trip now covers 0001 + 0002.
- `make test-storage` (new target): 4/4 OK in ~3.8 s against real Garage in-container — full
  multipart lifecycle with parts uploaded through real presigned PUT URLs (5 MiB parts), streamed
  sha256 equals the concatenated digest, interrupted-multipart abort idempotence, expired presigned
  URL rejected (403 or connection cut), `delete_prefix` reports and removes nested keys. Tests write
  only under a per-run random `tenants/test-{uuid}/` prefix and clean it up.
- `make ci`: exit 0 — 209 passed + 14 skipped on the hermetic gate (schema + storage contract tests
  skip without their infrastructure), lint/format, typecheck, contracts (no breaking changes; golden
  file matches), secrets, audit all green.
- **Deliberate failure:** removing the part-number vocabulary check from `part_upload_urls` made
  exactly `test_part_urls_reject_out_of_vocabulary_part_numbers` fail; restoring the check returned
  the module to 23/23.
- Contract and TS client regenerated in-container (`make contracts`, `make client`); add-only diff.

## Blockers and notes

- Garage publishes no ports to the host; storage tests must run inside the compose network like the
  F1-02 schema tests (unittest-style, container-run).
- Presigned URLs are bearer capabilities: short lifetimes, never logged (plan risk note).
