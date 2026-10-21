# F9-02 — Observability, runbooks, and alerts

Structured allowlisted logging, request/job trace continuity, minimal metrics, runbooks, and alert definitions — per ADR 0048.

## Specs

- **S1** — User: "F9-02" — the plan's F9-02: observability, dashboards, alerts, runbooks. Scope chosen: "Esencial verificable (recomendado)" — structured allowlisted logs with redaction tests, trace continuity tests, minimal metrics endpoint, 6 runbooks, alert definitions. Operator pendings: OTel SDK, dashboards, alert routing, automated failure injection.
- **S2** — Acceptance (plan): "A request/job traces across components; logs exclude document text, prompts, answers, credentials, tokens, and signed URLs by default."
- **S3** — Logger: fixed field allowlist; unknown fields refused loudly; free text only via redacted `detail`.
- **S4** — Metrics: `/api/metricsz`, sibling of healthz, never rate-limited, in-process counters (requests by status class, rate-limited rejections, auth outcomes), per-process scope documented.
- **S5** — Runbooks: six failure classes from the plan (stuck jobs, dead letters, data inconsistency, provider failure, cost spikes, deletion failure), each with symptoms, diagnosis, remediation, escalation, owner; alert definitions name condition, threshold, severity, user impact, runbook.
- **S6** — Verification (plan): trace continuity; redaction test. Failure injection and tabletop stay operator pendings, documented honestly.

## Tasks

- **T1** [S1,S3] — ADR 0048 + this feature doc. ✅ `299d591`
- **T2** [S2,S3] — `StructuredLogger` with allowlist + redaction tests (RED→GREEN); `redact_audit_text` gains bearer-token and credential-assignment passes, one shared path. ✅ `dc33c1c`
- **T3** [S2] — Trace continuity: `request_completed` events in the correlation middleware and `ObservabilityProgressBus` mirroring every job transition, wired into all runtime compositions; tests pin the identifier chain (RED→GREEN). ✅ `9bab3ff`
- **T4** [S4] — `/api/metricsz` + `MetricsRegistry` (allowlisted counters, full-vocabulary snapshot), middleware/login wiring, rate-limiter exclusion (RED→GREEN). ✅ `a07b6b1`
- **T5** [S5] — `docs/runbooks/`: six runbooks + `alerts.md` (8 alerts, provisional thresholds marked for pilot calibration). ✅ `bf6f243`
- **T6** [S1-S6] — Gates (`make ci`), marks, merge FF, push, memory.

## Log

- **L1** (2026-10-19) — User: "F9-02" — the plan's F9-02 (observability, dashboards, alerts, and runbooks). Scope chosen: "Esencial verificable (recomendado)" (ninth consecutive time): essential-verifiable only; OTel SDK, dashboards, alert routing, and automated failure injection stay operator pendings.
- **L2** (2026-10-19) — T2–T5 closed with 27 new tests (structured logging allowlist/redaction, trace continuity, metrics registry/endpoint) and 2 strengthened domain redaction passes; full API suite 1080 passed, mypy 129 files clean. Honest notes: the acceptance criterion "logs exclude document text, prompts, answers" is enforced structurally — content has no allowlisted field, and prose in `detail` remains the caller's documented responsibility (no redactor can classify arbitrary text); failure injection and the runbook tabletop are operator pendings (S6), as is alert routing; metrics are per-process with reset-on-restart semantics documented at the endpoint.
