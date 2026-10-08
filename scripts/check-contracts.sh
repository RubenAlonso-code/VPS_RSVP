#!/usr/bin/env bash
#
# Contract verification for the RSVP repository (package F0-03).
#
# 1. Regenerates the specification from the application and compares it with the committed golden file.
#    Drift means the API changed without the contract being regenerated.
# 2. Classifies compatibility against a baseline ref, and fails on an unversioned breaking change.
#
# Requires the API image and a working .env (run `make bootstrap` first).

set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

COMPOSE_FILES="-f compose.yaml -f infra/compose/local.yaml ${COMPOSE_EXTRA_FILES:-}"
# shellcheck disable=SC2086
COMPOSE="docker compose $COMPOSE_FILES"

GOLDEN="packages/contracts/openapi.json"
BASELINE_REF="${BASELINE_REF:-main}"
# Set BASELINE_FILE to compare against a specific file instead of a git ref. Useful when the contract
# has not been committed on any tracked branch yet, and for demonstrating the gate deliberately.
BASELINE_FILE="${BASELINE_FILE:-}"

if [ ! -f "$GOLDEN" ]; then
  echo "FAIL: $GOLDEN does not exist. Run 'make contracts' first."
  exit 1
fi

CANDIDATE="$(mktemp)"
trap 'rm -f "$CANDIDATE"' EXIT

echo "Contract check"
echo "  regenerating the specification inside the API container"

if ! $COMPOSE run --rm --no-deps -T api python -m app.contract > "$CANDIDATE" 2>/tmp/rsvp-contract-export.err; then
  echo "FAIL: could not generate the specification"
  tail -20 /tmp/rsvp-contract-export.err
  exit 1
fi

if [ ! -s "$CANDIDATE" ]; then
  echo "FAIL: the generator produced no output"
  exit 1
fi

echo "  comparing with the committed golden file"
if ! cmp -s "$GOLDEN" "$CANDIDATE"; then
  echo
  echo "FAIL: $GOLDEN has drifted from the application."
  echo "      The API changed without the contract being regenerated."
  echo "      Run 'make contracts', review the diff, and commit it."
  echo
  diff -u "$GOLDEN" "$CANDIDATE" | head -60
  exit 1
fi
echo "  OK: the golden file matches the application"

echo
echo "  checking compatibility against ${BASELINE_FILE:-$BASELINE_REF}"
if [ -n "$BASELINE_FILE" ]; then
  python3 scripts/check_openapi_compatibility.py \
    --baseline-file "$BASELINE_FILE" \
    --candidate "$CANDIDATE"
else
  python3 scripts/check_openapi_compatibility.py \
    --baseline-ref "$BASELINE_REF" \
    --candidate "$CANDIDATE"
fi
