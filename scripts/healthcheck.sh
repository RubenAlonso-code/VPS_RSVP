#!/usr/bin/env bash
#
# F0-02 health report: per-service state and health, plus an end-to-end check through the entrypoint.
#
# Exits non-zero if any service is unhealthy, if a one-shot service failed, or if the entrypoint does
# not answer. Startup order is not readiness, so this checks the running system rather than waiting
# for it.

set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

COMPOSE_FILES="-f compose.yaml -f infra/compose/local.yaml ${COMPOSE_EXTRA_FILES:-}"
# shellcheck disable=SC2086
COMPOSE="docker compose $COMPOSE_FILES"

APP_PORT="$(grep -E '^APP_PORT=' .env 2>/dev/null | tail -1 | cut -d= -f2)"
APP_PORT="${APP_PORT:-8080}"

failures=0

echo "RSVP health report — $(date -u '+%Y-%m-%dT%H:%M:%SZ')"
echo

printf '  %-12s %-12s %-10s %s\n' "SERVICE" "STATE" "HEALTH" "NOTE"
printf '  %-12s %-12s %-10s %s\n' "------------" "------------" "----------" "----"

while IFS='|' read -r service state health exit_code; do
  [ -n "$service" ] || continue
  note=""

  case "$service" in
    garage-init)
      # A one-shot bootstrap job is expected to have exited.
      if [ "$state" = "exited" ] && [ "$exit_code" = "0" ]; then
        note="bucket bootstrap completed"
      else
        note="bootstrap job did NOT complete successfully"
        failures=$((failures + 1))
      fi
      ;;
    migrate)
      # One-shot release migration job (prod overlay): expected to have exited 0.
      if [ "$state" = "exited" ] && [ "$exit_code" = "0" ]; then
        note="migrations applied"
      else
        note="migration job did NOT complete successfully"
        failures=$((failures + 1))
      fi
      ;;
    *)
      if [ "$state" != "running" ]; then
        note="not running"
        failures=$((failures + 1))
      elif [ -n "$health" ] && [ "$health" != "healthy" ]; then
        note="health is '$health'"
        failures=$((failures + 1))
      fi
      ;;
  esac

  printf '  %-12s %-12s %-10s %s\n' "$service" "${state:-?}" "${health:--}" "$note"
done < <($COMPOSE ps -a --format '{{.Service}}|{{.State}}|{{.Health}}|{{.ExitCode}}' 2>/dev/null)

echo
echo "End-to-end checks through the entrypoint (127.0.0.1:$APP_PORT):"

check_url() {
  local label="$1" url="$2"
  local code
  code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "$url" 2>/dev/null)"
  if [ "$code" = "200" ]; then
    printf '  OK    %-28s %s\n' "$label" "$url"
  else
    printf '  FAIL  %-28s %s (HTTP %s)\n' "$label" "$url" "${code:-no response}"
    failures=$((failures + 1))
  fi
}

check_url "api through proxy" "http://127.0.0.1:${APP_PORT}/api/healthz"
check_url "web through proxy" "http://127.0.0.1:${APP_PORT}/"

echo
if [ "$failures" -eq 0 ]; then
  echo "OK: every service is healthy and the entrypoint answers."
  exit 0
fi

echo "FAIL: $failures problem(s) detected."
echo "Inspect with: make ps && make logs"
exit 1
