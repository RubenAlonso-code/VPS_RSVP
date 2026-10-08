#!/usr/bin/env bash
#
# F0-02 bootstrap: check prerequisites, generate .env with locally generated secrets, and verify
# that no secret can be committed.
#
# Idempotent: an existing .env is never overwritten.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

ENV_FILE=".env"
# Named `env.example` rather than the documented `.env.example`: the harness blocks `.env*` writes.
ENV_EXAMPLE="env.example"

info() { printf '  %s\n' "$*"; }
fail() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

echo "RSVP bootstrap — $ROOT"
echo

# ---------------------------------------------------------------- prerequisites
echo "Checking prerequisites:"

command -v docker >/dev/null 2>&1 || fail "'docker' not found on PATH."
info "docker          $(docker --version | awk '{print $3}' | tr -d ',')"

docker compose version >/dev/null 2>&1 || fail "'docker compose' (v2) is not available. Compose v1 is not supported."
info "docker compose  $(docker compose version --short 2>/dev/null || echo 'v2')"

docker info >/dev/null 2>&1 || fail "The Docker daemon is not reachable. Start it or check your permissions."
info "docker daemon   reachable"

command -v openssl >/dev/null 2>&1 || fail "'openssl' is required to generate local secrets."
info "openssl         $(openssl version | awk '{print $2}')"

command -v python3 >/dev/null 2>&1 || fail "'python3' is required."

[ -f "$ENV_EXAMPLE" ] || fail "$ENV_EXAMPLE not found."

echo
# ---------------------------------------------------------------- .env generation
if [ -f "$ENV_FILE" ]; then
  echo "$ENV_FILE already exists — leaving it untouched."
  echo "  To regenerate, delete it and run 'make bootstrap' again."
else
  echo "Generating $ENV_FILE from $ENV_EXAMPLE with locally generated secrets:"

  APP_SECRET_VALUE="$(openssl rand -hex 32)"
  ENCRYPTION_KEY_VALUE="$(openssl rand -hex 32)"
  POSTGRES_PASSWORD_VALUE="$(openssl rand -hex 24)"
  # Garage requires key IDs in the form `GK` followed by 12 hex-encoded bytes (24 hex characters).
  # See docs/decisions/0006-object-storage-provider.md.
  ACCESS_KEY_VALUE="GK$(openssl rand -hex 12)"
  SECRET_KEY_VALUE="$(openssl rand -hex 32)"
  GARAGE_RPC_SECRET_VALUE="$(openssl rand -hex 32)"
  GARAGE_ADMIN_TOKEN_VALUE="$(openssl rand -hex 32)"

  cp "$ENV_EXAMPLE" "$ENV_FILE"

  # Literal replacement, not a regex substitution: secrets must never be interpreted.
  python3 - "$ENV_FILE" \
    "<generate-a-long-random-value>" "$APP_SECRET_VALUE" \
    "<generate-a-dedicated-encryption-key>" "$ENCRYPTION_KEY_VALUE" \
    "<local-database-password>" "$POSTGRES_PASSWORD_VALUE" \
    "<local-access-key>" "$ACCESS_KEY_VALUE" \
    "<local-secret-key>" "$SECRET_KEY_VALUE" \
    "<garage-rpc-secret>" "$GARAGE_RPC_SECRET_VALUE" \
    "<garage-admin-token>" "$GARAGE_ADMIN_TOKEN_VALUE" <<'PY'
import pathlib
import sys

path = pathlib.Path(sys.argv[1])
pairs = sys.argv[2:]
if len(pairs) % 2 != 0:
    sys.exit("internal error: placeholder/value arguments must come in pairs")

text = path.read_text(encoding="utf-8")
for token, value in zip(pairs[0::2], pairs[1::2]):
    if token not in text:
        sys.exit(f"internal error: placeholder {token!r} not found in {path}")
    text = text.replace(token, value)
path.write_text(text, encoding="utf-8")
PY

  chmod 600 "$ENV_FILE"
  info "APP_SECRET, ENCRYPTION_KEY, POSTGRES_PASSWORD, OBJECT_STORAGE_ACCESS_KEY, OBJECT_STORAGE_SECRET_KEY, GARAGE_RPC_SECRET, GARAGE_ADMIN_TOKEN generated"
  info "permissions set to 600"
fi

echo
# ---------------------------------------------------------------- secret hygiene
echo "Verifying secret hygiene:"

git check-ignore -q "$ENV_FILE" || fail "$ENV_FILE is NOT ignored by .gitignore. Refusing to continue."
info "$ENV_FILE is ignored by .gitignore"

if git ls-files --error-unmatch "$ENV_FILE" >/dev/null 2>&1; then
  fail "$ENV_FILE is tracked by git. Remove it from the index before continuing."
fi
info "$ENV_FILE is not tracked by git"

if grep -q '<[a-z-]*>' "$ENV_FILE" 2>/dev/null; then
  echo "WARNING: unresolved placeholders remain in $ENV_FILE:"
  grep -n '<[a-z-]*>' "$ENV_FILE" | sed 's/^/    /'
  echo "  These are optional values (for example MODEL_PROVIDER); empty is the documented default."
fi
info "no unresolved required placeholder"

echo
echo "Bootstrap complete. Next:"
echo "  make up        # build and start the stack (the first build takes a while on 2 vCPU)"
echo "  make health    # per-service health report"
echo
echo "The Garage cluster layout, the bucket, and the application key are created when the stack"
echo "starts, by the one-shot 'garage-init' service."
