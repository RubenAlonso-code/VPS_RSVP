# Restore runbook (F9-04, ADR 0050)

How to recover PostgreSQL and object content from an encrypted backup. The **isolated drill** (a
throwaway database and a throwaway storage prefix) is the acceptance path: restore is demonstrated,
not assumed. The **in-place procedure** at the end is for an actual disaster. RPO is 24h (daily
backup, ADR 0050); the RTO is whatever the drill measures — record it in the exercise record, never
quote it from memory.

## Key-access procedure

The backup encryption key is `BACKUP_ENCRYPTION_KEY` in the host's `.env` (bootstrap-style
`KEY=value` lines). Rules:

- The key never lives in the repository, in an image, or inside the backups directory itself.
- The operator holds one offline copy (password manager / sealed envelope) — if the host dies, the
  key in `.env` dies with it, and with it every backup. This copy is the recovery key.
- Rotation is an operator pending (ADR 0050); until it exists, treat the key as long-lived and
  protect it accordingly.

## Before any restore

1. `make verify-backup DIR=backups/<stamp>` — manifest checksums, decryption, and archive structure
   all checked **before** any target is touched. A corrupted backup fails loudly here: do not
   attempt a restore from it; use the previous stamp and record the corruption in the exercise
   log. If every recent stamp fails verification, stop and escalate — that is a failed backup
   chain, not a bad day.
2. Confirm you know the target: drills go to isolated targets only.

## Isolated drill (the acceptance path)

One-time per drill: `export STAMP=<stamp>` of the backup being tested.

### 1. Restore the database into a throwaway database

```bash
docker compose -f compose.yaml -f infra/compose/local.yaml -f infra/compose/prod.yaml \
  exec -T postgres psql -U "$POSTGRES_USER" -d postgres \
  -c "DROP DATABASE IF EXISTS rsvp_restore_drill" \
  -c "CREATE DATABASE rsvp_restore_drill"
openssl enc -d -aes-256-cbc -pbkdf2 -pass env:BACKUP_ENCRYPTION_KEY \
  -in "backups/$STAMP/db.sql.gz.enc" | gunzip | \
docker compose -f compose.yaml -f infra/compose/local.yaml -f infra/compose/prod.yaml \
  exec -T postgres psql -U "$POSTGRES_USER" -d rsvp_restore_drill -q
```

The source env vars come from `.env` (as with the backup job). Success: psql exits 0.

### 2. Restore the objects into a throwaway prefix

`RESTORE_PREFIX` keeps the rehearsal out of the live key space; the app key already has rights on
the bucket, so no storage admin is needed.

```bash
openssl enc -d -aes-256-cbc -pbkdf2 -pass env:BACKUP_ENCRYPTION_KEY \
  -in "backups/$STAMP/objects.tar.gz.enc" | \
docker compose -f compose.yaml -f infra/compose/local.yaml -f infra/compose/prod.yaml \
  run --rm --no-deps -T -e RESTORE_PREFIX="drill/$STAMP/" api python -m app.restore_objects
```

Success: the container prints `restored N object(s) …`.

### 3. Verify content, byte for byte

Every object in the restored database carries a recorded digest. Compare each restored copy against
the throwaway database's `object_references.sha256_hex`:

```bash
docker compose -f compose.yaml -f infra/compose/local.yaml -f infra/compose/prod.yaml \
  run --rm --no-deps -T -e DRILL_STAMP="$STAMP" api python - <<'EOF'
import hashlib
import os
from sqlalchemy import create_engine, text
from app.adapters.s3_storage import S3ObjectStorage
from app.settings.config import get_settings

s = get_settings()
stamp = os.environ["DRILL_STAMP"]
engine = create_engine(f"{s.database_url.rsplit('/', 1)[0]}/rsvp_restore_drill")
storage = S3ObjectStorage(
    endpoint_url=s.object_storage_endpoint, region=s.object_storage_region,
    access_key=s.object_storage_access_key, secret_key=s.object_storage_secret_key,
    force_path_style=s.object_storage_force_path_style,
)
with engine.connect() as connection:
    rows = connection.execute(text("SELECT key, sha256_hex FROM object_references")).fetchall()
bad = 0
for key, digest in rows:
    h = hashlib.sha256()
    for chunk in storage.stream_object(bucket=s.object_storage_bucket,
                                       key=f"drill/{stamp}/{key}", chunk_size=1 << 20):
        h.update(chunk)
    if h.hexdigest() != digest:
        bad += 1
        print(f"MISMATCH: {key}")
print(f"{len(rows) - bad}/{len(rows)} objects byte-identical")
raise SystemExit(1 if bad else 0)
EOF
```

Success: every object byte-identical. This is the "verified references" the plan asks for.

### 4. Clean up the drill

```bash
docker compose -f compose.yaml -f infra/compose/local.yaml -f infra/compose/prod.yaml \
  exec -T postgres psql -U "$POSTGRES_USER" -d postgres -c "DROP DATABASE rsvp_restore_drill"
docker compose -f compose.yaml -f infra/compose/local.yaml -f infra/compose/prod.yaml \
  run --rm --no-deps -T api python -c \
  "from app.settings.config import get_settings; from app.adapters.s3_storage import S3ObjectStorage; s=get_settings(); S3ObjectStorage(endpoint_url=s.object_storage_endpoint, region=s.object_storage_region, access_key=s.object_storage_access_key, secret_key=s.object_storage_secret_key, force_path_style=s.object_storage_force_path_style).delete_prefix(bucket=s.object_storage_bucket, prefix='drill/$STAMP/')"
```

Then fill an exercise record from `docs/deploy/backup-exercises/TEMPLATE.md` (date, stamp, RTO
measured, verification output, anything fixed).

## In-place recovery (actual disaster only)

1. Bring the stack down: `make down-prod` (data volumes are untouched).
2. Restore the database: drop/create the live database and pipe the decrypted dump as in step 1 of
   the drill, targeting the live database name instead of `rsvp_restore_drill`.
3. Restore the objects over the real keys: same pipe as drill step 2 but with **no** `RESTORE_PREFIX`
   (the tar carries the original keys; objects are immutable so overwrites are byte-identical).
4. `make up-prod` — the release migration job runs first (`alembic upgrade head`); a restored
   schema at an older revision migrates forward, which is safe by the additive-migrations policy.
5. `make check-consistency` must report 0 defects; `make health` must be green. Fill the exercise
   record with the measured wall-clock time per step — that is the real RTO.

## Escalation

Any step whose success criterion fails: stop, keep the backup directory untouched, and escalate to
the operator with the stamp, the failing command, and its output. `docs/runbooks/data-inconsistency.md`
covers the checker vocabulary; `docs/runbooks/deletion-failure.md` explains why backups retain
deleted data for the 30-day retention window.
