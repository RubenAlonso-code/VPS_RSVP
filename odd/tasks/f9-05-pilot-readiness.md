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
