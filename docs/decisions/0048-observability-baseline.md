# ADR 0048: Observability baseline — allowlisted structured logs, correlation trace, and minimal metrics

**Date:** 2026-10-19 · **Status:** Accepted · **Scope:** F9-02, "Esencial verificable" — structured logging, request/job trace continuity, minimal metrics endpoint, runbooks and alert definitions. Operator pendings: OpenTelemetry SDK, dashboards, alert routing, automated failure injection.

## Context

F9-02 asks for diagnosability without logging sensitive content. The platform already has request correlation (`X-Request-ID`, bounded and untrusted-input-safe), an audit trail (F1-05) with entry-point redaction (`redact_audit_text`), job outcomes with attempts and dead-letter semantics (F1-04), and error logging with request ids. What is missing: a single structured event vocabulary with an allowlist, proof that traces cross components, a metrics surface, and the operator documents (runbooks, alerts).

## Decisions

- **D1 — Allowlist, not blocklist.** `StructuredLogger` emits only fields from a fixed allowlist (event, request_id, job_id, job_type, attempt, status, duration_ms, outcome, actor_user_id, tenant_id, resource_type, resource_id, detail code). Unknown fields are refused loudly (`ValueError`) — a silent drop would hide exactly the drift the allowlist exists to prevent. Free-text is only ever carried by `detail`, which is redacted at the entry point.
- **D2 — One redaction path.** The same `redact_audit_text` from F1-05 redacts every free-text value (presigned URLs, credentials, tokens). A dedicated redaction test pins the acceptance criterion: document text, prompts, model answers, credentials, bearer tokens, and signed URLs never reach a sink.
- **D3 — Trace continuity by shared identifiers, not a tracing vendor.** A request/job trace is the set of structured events sharing `request_id` and/or `job_id`. Tests prove the chain: API request → audit/error events share the request id; job lifecycle events carry `job_id` + `job_type` + `attempt` + `status`. OpenTelemetry stays an operator pending until pilot evidence demands it (the plan's own SLO note: do not invent targets).
- **D4 — Metrics are in-process counters behind a liveness-style endpoint.** `/api/metricsz` (sibling of `/api/healthz`, outside `/api/v1`, never rate-limited) exposes process-local counters: requests by status class, rate-limited rejections, and authentication outcomes. Honest scope note: counters reset on restart and are per-process; a shared metrics store is an operator pending.
- **D5 — Runbooks are behavior documents with owner, symptoms, diagnosis, remediation, and escalation.** Six runbooks matching the plan's failure classes (stuck jobs, dead letters, data inconsistency, provider failure, cost spikes, deletion failure) plus the alert definitions they reference. Like the threat model, "operator-pending" is a valid, honest status.
- **D6 — Alerts are defined before they are routed.** Alert definitions name condition, threshold, severity, user impact, and the runbook they open. No routing (email/PagerDuty) is wired; definitions live next to the metrics they will read.

## Consequences

Log volume gains a fixed shape the pilot can rely on; the redaction acceptance criterion is test-enforced rather than promised; trace continuity is proven at the identifier level without new dependencies. Dashboards, alert routing, OTel spans, and failure-injection drills remain operator pendings for F9-03/F9-05.
