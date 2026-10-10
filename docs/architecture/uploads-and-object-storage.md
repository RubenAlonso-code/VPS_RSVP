# Uploads and object storage (operators)

How document originals reach private storage, what the API exposes, and what an operator runs to
keep it clean. The decisions behind this document are in
[ADR 0012](../decisions/0012-resumable-uploads.md); the provider choice is [ADR 0006](../decisions/0006-object-storage-provider.md).

## The flow, in one paragraph

A client creates a document (metadata only), starts a resumable multipart upload against it, PUTs
each part directly to storage over a short-lived presigned URL — the API process never holds file
bytes — and then asks the API to complete the upload: the API assembles the parts server-side,
streams the assembled object to compute its SHA-256, checks the actual size against the quota, and
records an object reference. The document's original is then in private storage, reachable only
through the application.

## Endpoints

All under `/api/v1`, all requiring an authenticated actor; the mutating ones additionally require the
CSRF token for cookie-authenticated calls (same rules as every versioned route). Ownership is per
user: a wrong tenant, a wrong user, and an unknown identifier are the same `403 forbidden`.

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/api/v1/documents` | Create a document owned by the caller (201). |
| POST | `/api/v1/documents/{document_id}/uploads` | Start a multipart upload; returns the upload id and one presigned PUT URL per expected part (201). |
| POST | `/api/v1/uploads/{upload_id}/part-urls` | Re-issue presigned PUT URLs for given part numbers (200). |
| POST | `/api/v1/uploads/{upload_id}/complete` | Commit the parts list; assembles, hashes, records the object (200). |
| POST | `/api/v1/uploads/{upload_id}/abort` | Abort and remove everything the upload stored (204). |
| GET | `/api/v1/uploads/{upload_id}` | Upload status. Never carries a presigned URL. |

### Error mapping

| Domain failure | HTTP | Envelope `error.code` |
| --- | --- | --- |
| `AuthorizationDenied` (foreign, absent, wrong user) | 403 | `forbidden` |
| `UploadExpired` (first use after the deadline) | 410 | `gone` |
| `InvalidUploadState` (already terminal; later uses after expiry) | 409 | `conflict` |
| `SizeQuotaExceeded` (declared or assembled) | 413 | `payload_too_large` |
| `InvalidValue` (title, media type, part list) | 422 | `validation_error` |

## Lifecycle and states

`awaiting_parts → completed | aborted | expired`. An upload stays resumable for `UPLOAD_TTL_SECONDS`
(default 24 h). Expiry is enforced lazily — the first use after the deadline gets `410 gone` and
marks the upload `expired` — and eagerly by the cleanup pass, which expires overdue uploads and
deletes everything under the upload's key prefix `tenants/{tenant_id}/uploads/{upload_id}/`. The
prefix is the blast radius: cleanup can never reach outside one upload's namespace.

- **Abort** removes stored parts and the multipart registration. Aborting an already aborted or
  expired upload is a no-op success; aborting a **completed** upload is refused (`409`), because its
  bytes are the document's original — abort must never become a delete.
- **Quota** (`UPLOAD_MAX_BYTES`, default 50 MiB) is enforced on the declared size before any byte
  moves and on the assembled size at completion; an over-quota result is deleted and the upload
  marked `aborted`.

## Presigned URLs: the operator's rules

They are bearer capabilities: whoever holds one can PUT that one part until it expires. Therefore:

- TTL is short (`OBJECT_STORAGE_PRESIGN_TTL_SECONDS`, hard ceiling 15 minutes). Do not raise it.
- They appear only in the two issuing response bodies. They are **never logged** — if you add a log
  line near uploads, log the upload id and part number, never the URL.
- Losing one costs nothing: re-issue from the part-urls endpoint.

## Operations

- `make storage-cleanup` runs the expiry sweep inside the API container (the entrypoint F1-04 will
  schedule): `python -m app.cleanup` → `UploadService.cleanup_expired`. The pass is bounded and
  resumable; run it again until it reports zero.
- Storage composition follows `OBJECT_STORAGE_*` settings: with an endpoint configured, the S3
  adapter (Garage locally, per ADR 0006) is used; without one, an in-memory adapter serves local
  development and nothing survives a restart.
