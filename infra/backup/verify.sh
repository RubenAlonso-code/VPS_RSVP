#!/usr/bin/env bash
# F9-04 backup verification (ADR 0050 D3): a corrupted backup fails LOUDLY here, before any
# restore touches a database or a storage target. Run this on every backup before trusting it.
#
# Usage: infra/backup/verify.sh [DIR]   (default: the latest backup under BACKUP_ROOT/backups)
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$REPO_ROOT"

set -a
# shellcheck disable=SC1091  # .env is bootstrap-generated KEY=value lines
source .env
set +a
: "${BACKUP_ENCRYPTION_KEY:?BACKUP_ENCRYPTION_KEY is missing — the one that created the backup}"

BACKUP_ROOT="${BACKUP_ROOT:-$REPO_ROOT/backups}"
DIR="${1:-$(ls -1d "$BACKUP_ROOT"/2* 2>/dev/null | sort | tail -1)}"
if [ -z "$DIR" ] || [ ! -d "$DIR" ]; then
  echo "FAIL: no backup directory to verify ($DIR)" >&2
  exit 1
fi

cd "$DIR"
echo "verifying $DIR"

# Integrity first: every manifest entry must match byte for byte.
sha256sum -c manifest.sha256

dec() { openssl enc -d -aes-256-cbc -pbkdf2 -pass env:BACKUP_ENCRYPTION_KEY "$@"; }

# Decryption + archive structure: plaintext again exists only in the pipe.
dec -in db.sql.gz.enc | gzip -t
echo "OK: db archive integrity (decrypts, gzip-valid)"

dec -in objects.tar.gz.enc | tar -tzf - > /dev/null
echo "OK: objects tar integrity (decrypts, tar-readable)"

echo "VERIFIED: $DIR"
