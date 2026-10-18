# F5-06 — Activity export and analytics deletion

Export of the user's own activity (versioned, async, short-lived, protected) and a user-level
analytics wipe, per ADR 0033. Insights rebuild by construction (ADR 0031 D1).

## Specs

- **S1** — `POST /api/v1/exports` enqueues an `export_activity` job (idempotency
  `export_activity:{user_id}:{request_id}`) and returns the export row (`pending`); only the
  owner can request; the request purges the user's expired packages first; audited.
- **S2** — The worker branch builds the `activity-export-v1` JSON bundle (sessions, events,
  positions, attempts, calibration runs/trials/profiles across owned documents), stores it under
  the private `exports/{tenant}/{user}/{export_id}.json` key, sha256 + size recorded, and the row
  becomes `ready` with `expires_at` = completion + 24h.
- **S3** — `GET /api/v1/exports` lists the user's exports; `GET /api/v1/exports/{id}` shows
  status/sha256/size/expires_at; `GET /api/v1/exports/{id}/download` streams the object (403
  cross-user/cross-tenant, 409 while `pending`/`failed`, 410 and lazy purge after expiry).
- **S4** — `DELETE /api/v1/me/activity` wipes the user's reading rows, assessment attempts, and
  calibration runs/trials/profiles across owned documents, returning per-area counts; insights
  rebuild empty by construction; audited; the calibration loss is a visible, intended consequence.
- **S5** — Cross-tenant isolation everywhere; expired packages are removed (lazy purge on access
  plus purge on new request); exports are point-in-time snapshots bounded by the 24h expiry (D7).

## Tasks

- **T1** (S1..S5) — ADR 0033 + task doc. Commit: docs(export).
- **T2** (S1, S2, S5) — RED first: `tests/test_export.py` (domain derivation, expiry math, purge,
  isolation) then domain `app/domain/export.py`, `JobType.EXPORT_ACTIVITY`, migration `0013`
  (exports table + CHECK recreate), ports (`ExportRepository`, `CalibrationRepository.delete_for_user`).
- **T3** (S1..S4, S5) — Memory + SQL repos, `application/exports.py` (`ExportService`), worker
  dispatch branch, `DeletionService.delete_activity` (calibration dep added).
- **T4** (S1..S4, S5) — `api/exports.py` routes + `DELETE /api/v1/me/activity`, runtime builders,
  `main.py` wiring; `tests/test_export_api.py` (contract: 202/403/409/410, cross-tenant, expiry,
  wipe counts).
- **T5** (all) — Gates (suite, ruff, mypy, `make ci`), native review, merge FF, task doc closure.

## Log

- **L1** (2026-10-18) — "F5-06" (implicit in the F5-05 deferral answer, which continued the
  package sequence): user-authorized continuation. ADR 0033 written (D1 schema, D2 job, D3 rows,
  D4 expiry, D5 protection, D6 wipe, D7 snapshots).
- **L2** (2026-10-18) — F5-06 closed end-to-end in a single work-unit commit `1ae261c` (19 files,
  +1804 lines; ADR 0033 and this task doc rode with the implementation instead of a separate
  docs(export) commit): domain `export.py` (`activity-export-v1`, 24h expiry, `ExportStatus`,
  pure `build_activity_bundle`), `JobType.EXPORT_ACTIVITY` + migration `0013` (exports table,
  batch CHECK recreate), memory + SQL repos (`ExportRepository`, calibration/reading wipe ports),
  `ExportService` (request/generate/stream/purge, idempotency `export_activity:{export_id}`),
  `DeletionService.delete_activity` (per-area counts), worker `EXPORT_ACTIVITY` branch with a
  failure recorder that never touches document state, `api/exports.py` (202/403/409/410,
  streamed download, `DELETE /api/v1/me/activity`), `main.py`/`runtime.py` wiring. RED observed
  first (`test_export.py` collected failing before the domain existed). Gates: 750 passed /
  44 skipped, ruff, mypy 108 files, `make ci` verde. Native review `review-7ec2e403a8c737fa`
  (tier medium, risk + reliability, 2 reviewer slots) **APPROVED sin bloqueantes**; 2 hallazgos
  informativos (R1-unbounded-export-jobs, R3-failed-export-retry-noop) → backlog (41
  informativos). Authority burned (`acknowledged`), merge FF → main `1ae261c` + push.
