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

- **T1** [S1,S3] — ADR 0048 + this feature doc.
- **T2** [S2,S3] — `StructuredLogger` with allowlist + redaction tests (RED→GREEN).
- **T3** [S2] — Trace continuity: request→audit/error events and job lifecycle events share ids, proven by tests (RED→GREEN where new code exists).
- **T4** [S4] — `/api/metricsz` endpoint + counters + tests (RED→GREEN).
- **T5** [S5] — `docs/runbooks/`: six runbooks + `alerts.md`.
- **T6** [S1-S6] — Gates (`make ci`), marks, merge FF, push, memory.

## Log

- **L1** (2026-10-19) — User: "F9-02" — the plan's F9-02 (observability, dashboards, alerts, and runbooks). Scope chosen: "Esencial verificable (recomendado)" (ninth consecutive time): essential-verifiable only; OTel SDK, dashboards, alert routing, and automated failure injection stay operator pendings.
