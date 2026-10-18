# ADR 0033: Activity export and analytics deletion (F5-06)

- Status: accepted
- Date: 2026-10-18
- Package: F5-06 — Add exports and analytics deletion
- Prerequisites honored: F2-05 (deletion journey, sweep, reference counting), F5-04 (ADR 0031,
  derived-on-read insights).

## Context

The plan (F5-06) requires portable activity data and complete deletion controls: a versioned
export schema, asynchronous generation, short expiry, authorization, deletion coverage for
events/aggregates, and audit evidence. Exports contain sensitive reading behavior and must be
protected like original documents.

## Decisions

- **D1 — Export schema `activity-export-v1`.** A point-in-time JSON bundle of the requesting
  user's own activity across their owned documents: reading sessions, append-only events (with
  payloads), positions, scored attempts, and calibration runs/trials/profiles. The bundle carries
  `schema_version`, `generated_at`, and per-document sections. The schema is documented in the
  domain module and served through the API contract.
- **D2 — Asynchronous generation via the open job vocabulary.** `JobType.EXPORT_ACTIVITY` joins
  the vocabulary with migration 0013 (exports table + CHECK recreate, the `0003→0006` batch
  pattern). Requests enqueue with idempotency `export_activity:{user_id}:{request_id}`; a worker
  branch builds the bundle, stores it in private object storage, and finalizes the export row.
- **D3 — Export rows are stateful and auditable.** One row per export: tenant, user, status
  (`pending|ready|failed|purged`), storage key, sha256, size, schema version, `expires_at`. The
  row is the honest record even when the object is gone.
- **D4 — Short expiry, enforced twice.** `EXPORT_TTL_HOURS = 24`. Download after expiry answers
  410 and purges lazily; every new export request first purges the user's expired packages. The
  acceptance criterion "expired packages are removed" is met without a scheduler.
- **D5 — Protected like original documents.** Objects live under a private key prefix
  (`exports/{tenant_id}/{user_id}/{export_id}.json`) and downloads **stream through the API**
  (no presigned URLs in responses). Only the owner can see or download; cross-tenant and
  cross-user access is 403 and audited.
- **D6 — User-level analytics deletion.** `DELETE /api/v1/me/activity` wipes the requesting
  user's reading sessions/events/positions, assessment attempts, and calibration runs/trials/
  profiles across their owned documents, returning per-area counts and an audit record. Because
  insights are derived on read (ADR 0031 D1), "deleting source activity invalidates/rebuilds
  aggregates" holds by construction — there is nothing else to clean.
- **D7 — Exports are point-in-time snapshots.** Deleting source activity does not retroactively
  edit in-flight packages; the 24-hour expiry bounds their exposure, and the bundle records when
  it was generated. This is documented honesty, not a gap.

## Consequences

- The worker gains one dispatch branch and one service dependency (contextvar, like ingestion).
- Calibration deletion removes the evidence the speed guardrail (ADR 0030 D5) reads: after a wipe,
  speed targets fall back to guidance — an intended, visible consequence of the user's choice.
- The export bundle is O(user activity); streaming keeps the API process from holding it whole.
