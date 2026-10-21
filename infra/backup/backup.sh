#!/usr/bin/env bash
# F9-04 backup job (ADR 0050 D1-D3): encrypted daily artifacts under backups/<stamp>/.
#
# Secrets come from .env and are used in-process only: this script writes encrypted artifacts and a
# checksum manifest, never a plaintext artifact, and never stores the key beside the backups.
# Retention: stamp directories older than 30 days are pruned (ADR 0050 D6).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$REPO_ROOT"

set -a
# shellcheck disable=SC1091  # .env is bootstrap-generated KEY=value lines
source .env
set +a
: "${BACKUP_ENCRYPTION_KEY:?BACKUP_ENCRYPTION_KEY is missing — generate one and add it to .env}"
: "${POSTGRES_USER:?POSTGRES_USER is missing}"
: "${POSTGRES_DB:?POSTGRES_DB is missing}"

# The live stack runs the production overlay (ADR 0049), which forces APP_ENV/SESSION_COOKIE_SECURE.
# Address the SAME project so `run api` satisfies the fail-closed invariant regardless of what .env
# carries, and so the exported objects come from the exact configuration the stack serves with.
COMPOSE="docker compose -f compose.yaml -f infra/compose/local.yaml -f infra/compose/prod.yaml"

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP_ROOT="${BACKUP_ROOT:-$REPO_ROOT/backups}"
DIR="$BACKUP_ROOT/$STAMP"
mkdir -p "$DIR"

enc() { openssl enc -aes-256-cbc -pbkdf2 -salt -pass env:BACKUP_ENCRYPTION_KEY; }

# Database: a consistent hot snapshot (pg_dump), compressed, encrypted. Plaintext exists only in
# the pipe — never on disk.
$COMPOSE exec -T postgres pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB" | gzip | enc > "$DIR/db.sql.gz.enc"

# Objects: the application's own S3 path via the port (python -m app.backup_objects). Objects are
# immutable once an upload completes, so the hot export has no torn reads (ADR 0050 D2).
$COMPOSE run --rm --no-deps -T api python -m app.backup_objects | enc > "$DIR/objects.tar.gz.enc"

# Configuration metadata: layout and identity files. Placeholders only — never secret values.
cp infra/storage/garage.toml "$DIR/garage.toml"
cp env.example "$DIR/env.example"
git rev-parse HEAD > "$DIR/git.sha"
$COMPOSE exec -T postgres pg_dump --version > "$DIR/tools.txt" 2>&1
printf '{"format": "rsvp-backup-v1", "created_utc": "%s", "git_sha": "%s"}\n' "$STAMP" "$(cat "$DIR/git.sha")" > "$DIR/backup.json"

(
  cd "$DIR"
  sha256sum backup.json db.sql.gz.enc objects.tar.gz.enc garage.toml env.example git.sha tools.txt > manifest.sha256
)

# Retention (ADR 0050 D6): only this tool's own stamp directories are ever pruned.
find "$BACKUP_ROOT" -mindepth 1 -maxdepth 1 -type d -name '2*' -mtime +30 -exec rm -rf {} +

echo "backup written to $DIR"
