# ADR 0050: Backups, restore, and data consistency checks

Date: 2026-10-19
Status: Accepted (F9-04)
Related: 0006 (object storage), 0040 (deletion/supersession), 0049 (production release),
F9-03 (release checklist), threat-model T18, privacy-retention doc

## Context

The stack now runs the production overlay (ADR 0049) but has no backup tooling: the deletion runbook
honestly states backups are a residual until an operator backup policy exists (threat-model T18).
F9-04 closes that before the pilot. The plan records a product decision we adopt here: **RPO 24h**
(daily backup; a disk failure loses at most the last day) — recorded, not fabricated. The **RTO is
not a number we invent**: it is what the restore drill measures, recorded with evidence.

Available on the host: `pg_dump` 16 inside the postgres image, `openssl`/`gpg` on the host, and the
application's boto3 S3 adapter speaking to Garage.

## Decisions

### D1 — Scripts and docs, not a daemon

The backup job is a shell script plus Makefile targets (`infra/backup/`), run by an operator or a
host cron the pilot installs; nothing schedules itself inside the stack. Automated scheduling is an
operator pending — when adopted it must call these exact commands, so the drill and the cron share
one code path.

### D2 — Hot, consistent-by-construction backup via the app's own paths

- **PostgreSQL**: `pg_dump` from inside the postgres container — a consistent snapshot of a live
  database, hot-safe, the tool migrations already trust. Not filesystem copying of `pgdata`.
- **Objects**: per-object GET through the S3 adapter (boto3 → Garage). Objects are immutable once
  an upload completes (F1-03), so there are no torn reads; we never tar a live LSM volume.
- **Configuration metadata**: the encrypted tar includes the Garage layout files and a manifest
  (versions, settings needed to rebuild). Secrets are pulled from `.env` at runtime by the
  operator's compose contract and are **never** written into a backup; the backup records which
  variables existed, not their values.

### D3 — Encryption at rest, key never beside the backups

Backups are compressed then encrypted with `openssl` AES-256 (PBKDF2, salted) using
`BACKUP_ENCRYPTION_KEY` from `.env`. The backups directory never contains the key or any plaintext
artifact; the integrity manifest (sha256 per artifact) is written after encryption. Corrupted
backups fail loudly at restore time: decryption and `gzip -t` run before any database is touched.

### D4 — Restore is isolated first, in-place only as a documented second step

The drill restores into a **throwaway database and a throwaway Garage prefix** — never over the
live stack. The runbook documents the in-place recovery path for a real disaster, but acceptance is
the isolated restore: demonstrated, timed, and recorded (RTO evidence), not assumed.

### D5 — The consistency checker is a pure domain function over real listings

`app/consistency` classifies, given the database's object references (documents, canonical content,
their stored-object checksums) and the storage listing, three defects: **missing** (referenced in
DB, absent in storage), **orphan** (present in storage, unreferenced), **mismatch** (both present,
bytes differ from the recorded checksum). Domain logic is pure and unit-tested; an adapter wires it
to the live S3 client and a `make check-consistency` target runs it against the real stack. This is
the checker F9-05's pilot-readiness will reference.

### D6 — Retention matches the deletion policy, honestly

Daily backups are retained **30 days**; the privacy doc's caveat becomes an exact statement: a user
deletion completes on the live stack immediately, and the data ages out of encrypted backups within
the 30-day retention window (threat-model T18 stays aligned). Exercise records live in
`docs/deploy/backup-exercises/` from a template; each records date, sha, RTO measured, defects the
checker found, and what was fixed.

## Consequences

- Recovery on this host is restore-the-dump + restore-the-objects — simple, rehearsed, and good
  enough for a single-node pilot at RPO 24h.
- PITR/WAL archiving, offsite replicas, key rotation, and automated scheduling stay operator
  pendings; each has a named owner moment (pilot growth), not a date.
- The checker turns silent drift (manual volume fiddling, partial deletions) into a report; running
  it becomes part of the release checklist's backup checkpoint.
