# F9-05 — Load, reliability, rollback, and pilot-readiness validation

The plan's final gate before a controlled pilot. Scope: "Esencial verificable" (twelfth
consecutive choice). Product decisions recorded: **pilot feature set = core reading only**
(upload/traditional+RSVP reading/progress/offline; `MODEL_MODE=disabled`), RPO/limits only from
executed tests. Operator pendings: ≥24h unattended soak, accessibility recorded evaluation,
dashboards/alert routing.

## Specs

- **S1** — Zero-dependency load generator (`infra/loadgen/`) against the live stack: three
  scenarios (E2E upload→ingest→fetch→delete; mixed reader API; large document) reporting
  p50/p95/max, errors, queue age (D1–D2).
- **S2** — Bounded soak via duration parameter; longer unattended soak is an operator pending (D3).
- **S3** — Scripted failure drills (Redis, Garage, worker) with expected vs observed recorded and
  the F9-02 alert each should raise; provider failure covered by F7-01 + disabled models (D4).
- **S4** — Release rollback re-executed per the F9-03 checklist drill (D4).
- **S5** — `docs/pilot/known-limits.md`: only measured, evidence-linked numbers (D5).
- **S6** — Pilot runbook + support/escalation matrix (D6).
- **S7** — Go/no-go record walking the plan's exit criteria with per-line evidence, unmet items
  named (accessibility recorded evaluation among them) (D6).

## Tasks

- **T1** [S1-S7] — ADR 0051 + this feature doc.
- **T2** [S1] — Load generator: scenarios + report (RED→GREEN on pure parts), live smoke.
- **T3** [S3] — Failure drill runbook + helper script with expected outcomes per drill.
- **T4** [S4] — Rollback drill re-execution recorded from the F9-03 checklist.
- **T5** [S5,S6,S7] — Known limits, pilot runbook, escalation matrix, go/no-go record.
- **T6** [S1-S7] — Live execution (load scenarios, soak, drills, rollback), fill records with
  measured numbers, gates, marks, merge FF, push, memory.

## Log

- **L1** (2026-10-22) — User: "F9-05" — the plan's F9-05. Scope chosen: "Esencial verificable
  (recomendado)" (twelfth consecutive time); pilot feature set chosen in the same ask: "Solo
  lectura esencial (recomendado)" — core reading with MODEL_MODE=disabled.
- **L2** (2026-10-22, T6 evidence) — Live execution on the production overlay. Load: reader
  5,585 req / 0 errors / p95 47.7 ms / 93 rps; E2E 0 errors with ingest wait p95 2.29 s; 300 KB
  E2E ingest wait 12.5 s. **Defect found and fixed in-package:** ingestion marked `ready` before
  persisting the canonical version (commit `0f7f012`, order contract pinned by test). **Defect
  found, filed as follow-up (own package):** provenance normalizer is ~14 s/MB extraction
  (24.9 M buffer appends for a 2 MB doc); 2 MB ingestion exceeds 8 minutes — pilot cap ~300 KB
  recorded in known-limits. The resulting stuck-worker incident was recovered exactly through the
  stuck-jobs runbook (drill acceptance for A1's mechanism). Drills D1-D3: all matched expectations,
  one drift note (compose health checks do not probe the broker). Rollback rehearsal re-run both
  directions. Login rate limiter engaged against the operator's own repeated logins during drills
  (A8 mechanism confirmed). Soak re-run recorded below when it completed.
