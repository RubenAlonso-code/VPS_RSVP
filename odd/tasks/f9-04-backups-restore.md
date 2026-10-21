# F9-04 — Backups, restore, and data consistency checks

Recover PostgreSQL and object content into an isolated environment with verified references; make
restore demonstrated rather than assumed. Scope: "Esencial verificable" (eleventh consecutive
choice). Product decision recorded: **RPO 24h** (daily backup); RTO measured by the drill, not
fabricated. Operator pendings: PITR/WAL archiving, offsite replica, automated scheduling, key
rotation.

## Specs

- **S1** — Backup job (`infra/backup/`): encrypted daily artifacts — `pg_dump` of the live
  database, per-object S3 download of the bucket, configuration metadata + integrity manifest —
  with `BACKUP_ENCRYPTION_KEY` from `.env`; no secret or plaintext artifact lands in the backups
  directory (D1–D3).
- **S2** — Corrupted backup fails loudly at restore: decryption + integrity checks run before any
  database or storage target is touched (D3).
- **S3** — Restore demonstrated into a throwaway database and throwaway Garage prefix, never the
  live stack; the in-place path is documented but not the acceptance (D4).
- **S4** — Consistency checker: pure domain classification (missing / orphan / mismatch) + adapter
  + `make check-consistency` against the real stack (D5).
- **S5** — Retention 30 days documented to match the deletion policy; threat-model T18 and the
  privacy doc updated to the exact statement (D6).
- **S6** — Exercise record template under `docs/deploy/backup-exercises/`; the live drill fills one
  with measured RTO and checker output (D6).
- **S7** — Acceptance per plan: restore demonstrated, secrets not plaintext with backups, retention
  matches deletion policy; verification per plan: isolated restore, missing/orphan detection,
  corrupted-backup failure, key-access procedure documented.

## Tasks

- **T1** [S1-S7] — ADR 0050 + this feature doc. ✅ `38f4d4d`
- **T2** [S1,S2] — Backup job: `infra/backup/backup.sh` (hot pg_dump → gzip → openssl AES-256;
  bucket streamed through the ObjectStorage port; placeholder-only metadata; sha256 manifest;
  30-day retention) + `verify.sh` + `list_keys` added to the port additively + exporter
  round-trip tests. ✅ `c6a0015`
- **T3** [S4] — Consistency checker: pure domain (RED→GREEN, 6 tests) + `app.check_consistency`
  + `make check-consistency`. ✅ `947844b`
- **T4** [S3,S7] — Object restore through the port (round-trip GREEN) + `RESTORE_PREFIX` drill
  isolation + `docs/runbooks/restore.md` (key-access, isolated drill, in-place path). ✅ `9809125`
- **T5** [S5,S6] — 30-day retention in privacy doc, threat model T18, deletion runbook +
  exercise TEMPLATE. ✅ `82af559`
- **T6** [S3,S6,S7] — Live drills on the stack (first backup `20261021T223104Z` verified; isolated
  restore 12/12 byte-identical, ~10 s RTO on the tiny pilot dataset; corrupted backup fails exit 1;
  `check-consistency` 0 defects), exercise record committed, gitleaks false positive audited
  (`.gitleaksignore` + `_CHUNK` constant). Gates green. Marks, merge, push, memory.

## Log

- **L1** (2026-10-19) — User: "F09-04" — the plan's F9-04 (backups, restore, and data consistency
  checks). Scope chosen: "Esencial verificable (recomendado)" (eleventh consecutive time) with
  **RPO diario 24h** as the recorded recovery objective (second question in the same ask; the plan
  forbids fabricating numbers).
- **L2** (2026-10-21) — Live rehearsal findings, all fixed: (1) the api image predated the backup
  module — `make build` before `make backup`; the deploy path rebuilds anyway. (2) `verify.sh`'s
  decrypt helper dropped its arguments (bash -x: openssl ran without `-in`); fixed with `"$@"`
  (`63c1df3`) — the backup artifact was intact throughout. (3) gitleaks flagged the inline
  `chunk_size=1` literal as generic-api-key; fixed with a module constant plus an audited
  `.gitleaksignore` entry for the historical commit. Drill evidence: isolated restore 12/12
  byte-identical against the restored database's digests, ~10 s total RTO (re-measure at scale),
  corrupted backup exit 1 before any target touched, `make check-consistency` 0 defects.
