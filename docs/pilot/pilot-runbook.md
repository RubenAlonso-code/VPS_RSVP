# Pilot runbook (F9-05, ADR 0051 D6)

How to run and support the controlled pilot. The pilot's feature set is core reading only —
upload, traditional and RSVP reading, progress, offline downloads — with `MODEL_MODE=disabled`
(ADR 0051). Everything else is built but disabled; enabling it is a separately gated decision.

## Pre-flight (all must be true before inviting the first reader)

1. `make ci` green on the deployed commit; the deployed image tag names that sha.
2. Fresh verified backup: `make backup && make verify-backup`, then `make check-consistency` —
   0 defects (F9-04). Record the exercise under `docs/deploy/backup-exercises/`.
3. Failure drills passed on the current release (`docs/pilot/failure-drills.md`).
4. Rollback rehearsal passed for the release pair (`docs/deploy/release-checklist.md`, drill
   records) — the `<PREV_SHA>` tags exist.
5. Stack healthy: `make health`; `healthz`/`metricsz` 200; `docker compose ps` all healthy.
6. Known limits reviewed (`docs/pilot/known-limits.md`) — every reader-facing limitation is one
   the pilot explicitly accepts.

## During the pilot

- **Watch**: `metricsz` counters (requests, 5xx, rate-limited, auth failures, job counters) and
  `docker compose ps`. The alert catalog (`docs/runbooks/alerts.md`) maps symptoms to runbooks;
  queue-age and storage-latency alerts are an honest gap (operator pending, no shared metrics
  store) — check job age manually once a day.
- **Daily rhythm**: one `make backup` + `make verify-backup` cycle, one `make check-consistency`,
   a glance at dead-letter and stuck-job queries (runbooks define them).
- **Change discipline**: no schema migrations, no feature-set widening, no rate-limit retuning
  during the pilot without recording it here as an addendum. Fixes deploy as new releases with
  the same pre-flight.

## Support / escalation matrix

| Severity | Symptom (examples) | First response | Escalate to | Reference |
| --- | --- | --- | --- | --- |
| S1 — data at risk | consistency checker defects; deletion job failed; backup verify fails | Stop writes: take the stack down if data integrity is in doubt; preserve evidence | Operator (owner) — restore path if needed | `restore.md`, `deletion-failure.md`, `data-inconsistency.md` |
| S2 — service degraded | 5xx spikes (A7), stuck jobs (A1), dead letters (A2), rate-limit pressure (A8) | Run the matching runbook's triage; restart the affected service only if the runbook says so | Operator (owner) | `alerts.md` row → linked runbook |
| S3 — single-user issue | upload rejected, reader glitch, login confusion | Reproduce with the user's steps; check known limits first — several are documented and accepted | Operator (owner) | `known-limits.md` |
| S4 — question/feedback | UX, localization, a11y feedback | Record it in the pilot log (this repo) for triage after the pilot | — | pilot log |

Escalation contact: the operator is the repository owner (single-operator pilot); "escalate"
means: stop, capture evidence (logs, `metricsz`, steps), apply the referenced runbook, and record
the incident note before resuming. Anything that would widen the feature set or touch data
destructively is a **stop and decide** — it exits this runbook's authority.

## Exit

The pilot closes with a dated note in this file: reader count, documents uploaded, incidents (with
severity), and any limit that turned out wrong in either direction. Those numbers feed the next
gate decision — widening the feature set re-runs the relevant package's gates, never assumes them.
