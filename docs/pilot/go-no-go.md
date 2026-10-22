# Pilot go/no-go record (F9-05, ADR 0051 D6)

The plan's pilot exit criteria, walked with evidence. A criterion is **met** with a link to its
evidence, **conditional** with the named condition, or **not met**. This record may say "not yet" —
that is its job. Decision at the bottom.

| # | Criterion (plan) | Status | Evidence |
| --- | --- | --- | --- |
| 1 | Adversarial fixtures per format | **Met** | F4 packages (docx archive safety 0022, text/PDF 0024, selective OCR 0025, markdown/html F4-01, epub F4-03); format matrix suite |
| 2 | Core reading with model providers disabled | **Met** | F7-01 gateway policy boundary (ADR 0038); MODEL_MODE=disabled is the pilot setting (ADR 0051) |
| 3 | Cross-tenant isolation tests | **Met** | Tenancy tests across API suites (F1 packages); threat model T-scenarios |
| 4 | Backup / restore / deletion / rollback end-to-end | **Met** | F9-04 restore drill 12/12 byte-identical (`docs/deploy/backup-exercises/`); deletion with retry-under-load behaviour recorded (`known-limits.md`); rollback rehearsal both directions (`release-checklist.md`, 2026-10-22) |
| 5 | Accessibility with recorded manual evaluation | **Conditional** | Automated a11y foundation shipped (F6-03); the **recorded manual evaluation** (keyboard/screen-reader passes on the reader paths) is not yet done — named condition below |
| 6 | Load, backpressure, failure recovery on representative workloads | **Met** | F9-05 load runs + soak (`known-limits.md` measured sections); failure drills with observed outcomes (`failure-drills.md`); rate-limiter backpressure measured |
| 7 | Dashboards / observability and runbooks | **Met, with honest gap** | F9-02 metricsz + 8 alert definitions + 7 runbooks; queue-age/storage-latency alerting is a documented operator pending (manual daily check until a shared metrics store exists) |
| 8 | Product metrics kept distinct from operational metrics | **Met** | ADR 0048 allowlist separates product (reading progress/events) from operational counters |

## Named conditions

1. **Accessibility recorded evaluation** must be performed and filed (manual keyboard +
   screen-reader pass on upload → read → progress → offline, using `docs/a11y/manual-scripts.md`)
   before the pilot opens. This is the plan's own criterion; automation does not discharge it.
2. The pilot runs the **core-reading feature set with `MODEL_MODE=disabled`** (ADR 0051) — the
   record is a go for that scope only. Widening the scope re-runs gates, it does not inherit them.

## Decision

_Conditional go_ — pending condition 1 (accessibility recorded evaluation). All engineering exit
criteria are met with evidence; the pilot runbook and escalation matrix are in place
(`pilot-runbook.md`). The pilot opens when condition 1 is recorded, or the operator explicitly
accepts opening without it (that acceptance belongs to the human, not to this record).

_Signed (decision owner): — pending — (2026-10-22, F9-05 T5 skeleton; filled at F9-05 close)_
