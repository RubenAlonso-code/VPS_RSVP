# Threat model and control matrix (F9-01, ADR 0046 D4/D7)

**Status:** Living document, reviewed per package.
**Scope:** The RSVP platform: uploads, rendering, tenants, AI providers, costs, exports, deletion, and authentication.
**Reading guide:** every threat lists prevention (implemented control, with ADR/test references), detection (how we would notice), and response (what happens next). `operator-pending` is a valid, honest status — silence is not. The status column is the pre-pilot gate artifact: **no high-severity finding may enter the pilot unresolved** (S7).

## Trust boundaries

1. **Browser → Next.js server** (same-origin, session cookie + CSRF).
2. **Next.js → API** (container-side proxy rewrite, no CORS surface).
3. **API → object storage / database / Redis / ClamAV** (private networks in compose).
4. **Worker/API → AI providers** (only through the model gateway policy boundary).
5. **Upload → extraction pipeline** (malware scan, archive safety, parser isolation).

## Control matrix

| # | Surface | Threat | Prevention (status) | Detection | Response |
|---|---|---|---|---|---|
| T1 | Auth | Credential brute force | **Implemented** — sliding-window rate limits on login per client and per credential (ADR 0046 D1/D2; `test_rate_limit.py`), uniform 401 for every failure | Rate-limit 429s in access logs; repeated 401 bursts per email | Operator reviews logs; offending keys expire with the window; escalate to edge blocking (operator-pending, WAF) |
| T2 | Auth | Session theft / fixation | **Implemented** — HttpOnly session cookie, SameSite=Lax, CSRF token on writes (F1-01; `session_cookie_secure` for deployments), logout is idempotent | Audit events on session start/revoke (F1-05) | Revoke session server-side; user resets password (operator-pending: forced-reset flow) |
| T3 | Tenants | Cross-tenant read/write | **Implemented** — tenant-scoped repositories and the authorization boundary (F1-01; `test_authorization_boundary.py`, `test_auth_api.py`) | 403s in logs; audit events | Regression fix treated as sev-1; audit log answers what was touched |
| T4 | Uploads | Malware in uploaded files | **Implemented, opt-in** — ClamAV fail-closed with signature-freshness gate (ADR 0027; `test_malware_scan.py`) | Scan refusals logged; job outcomes | Refuse processing; document quarantined; operator reviews scanner health |
| T5 | Uploads | Malicious archives (zip bombs, path traversal) | **Implemented** — archive-safety limits and safe extraction (ADR 0022; `test_docx_ingestion.py`, format matrix) | Extraction failures/refusals in job outcomes | Refuse document; author feedback via quality workflow (F4-06) |
| T6 | Uploads | Parser exploitation (PDF/OCR) | **Implemented** — bounded, deadline-guarded extraction passes (ADR 0024/0025; format matrix tests) | Deadline refusals in job outcomes | Refuse; retry policy per job lifecycle (F1-04) |
| T7 | Rendering | Stored XSS from document text | **Implemented** — React escaping + CSP `frame-ancestors 'none'`, same-origin bases (ADR 0021; `next-config.test.mjs` pins the full header set) | CSP violation reports are not wired — **operator-pending** | Regression fix; header pin test fails CI first |
| T8 | API | API abuse / resource exhaustion | **Implemented (single-process)** — global API sliding window keyed on the client; the session cookie is attacker-controlled and never keys a limit (ADR 0046 D1; `test_rate_limit.py`) | 429 rates in logs | Shared-store limiting and edge protection are **operator-pending** (horizontal scale) |
| T9 | AI | Prompt injection via document text | **Implemented** — document framed as data with delimiter neutralization, output schema validation, reasoning never persisted (ADR 0040; `test_enrichment_prompts.py`, adversarial fixtures) | Gateway logs capture prompt/schema versions (F7-01) | Artifact stays unvalidated; reject/supersede (ADR 0040 D3/D4) |
| T10 | AI | Provider data exposure without consent | **Implemented** — policy boundary: consent + document policy checked before dispatch; disabled mode is the default (ADR 0038; `test_ai_policy.py`, redaction tests) | Gateway decision logs | Deny with typed refusal; no artifact |
| T11 | AI | Cost abuse | **Implemented** — daily budget ceiling and per-run budgets at the gateway (ADR 0038 D-budgets; `test_model_gateway.py`) | Budget denials in gateway logs | Refuse further generation for the period; operator reviews |
| T12 | Secrets | Credential leakage in repo/images | **Implemented (gate)** — secret-history scan and dependency audit gate high/critical (Makefile `secrets`, `audit`); pinned tool images | CI failure | Remove secret, rotate, document in audit |
| T13 | Secrets | Runtime secret management | **Operator-pending** — compose env-file today; secret-manager integration + rotation exercise before pilot (owner: operations) | Startup logs show which composition loaded | Rotate via secret manager; runbook TBD (incident procedure pending) |
| T14 | Supply chain | Vulnerable dependencies / images | **Implemented (gate)** — pip-audit + npm audit gates high/critical; pinned scanner images (`scan-images`) | CI failure; advisories report | Upgrade; re-run gate; document exception if unfixed |
| T15 | Supply chain | SAST / SBOM | **Operator-pending** — not wired into CI yet (owner: operations); bandit/sbom-tool candidates named in runbook | — (absence is the finding) | Wire gates; treat findings like T14 |
| T16 | Storage | Quota exhaustion by a tenant | **Operator-pending** — no per-tenant byte quotas yet (owner: API); upload size caps exist at the endpoint layer | Storage metrics — not dashboarded yet (F9-02 will) | Quota refusal response; F9-02 wires the alert |
| T17 | Exports | Data exfiltration via export surface | **Implemented** — exports are authenticated, tenant-scoped, and audited (F5-06; `test_export_api.py`) | Export audit events | Revoke sessions; review audit trail |
| T18 | Deletion | Incomplete erasure | **Implemented** — deletion and deduplication foundations with audit (F2-05/F5-06; `test_deletion.py`); backups retain deleted data for the 30-day retention window (F9-04, ADR 0050 D6) | Deletion audit events | Re-run deletion; state the retention window from the privacy doc |
| T19 | Availability | DDoS / edge abuse | **Operator-pending** — WAF/edge protection outside this repository (owner: operations) | Provider dashboards | Enable edge rules; rate limits (T8) buy time in-process |
| T20 | Process | Incident response | **Operator-pending** — incident procedure and drill not yet exercised (owner: operations); audit events (F1-05) are the evidence base | — | Write and drill the runbook before pilot |

## Verification coverage map (plan S6)

| Plan verification item | Where it lives |
|---|---|
| Authorization matrix | `test_authorization_boundary.py`, `test_auth_api.py` (F1-01) |
| Malicious archives | ADR 0022 tests + format matrix (F4-02) |
| Stored XSS | ADR 0021 CSP + `next-config.test.mjs` header pin |
| SSRF | No server-side fetch of user-supplied URLs exists (the API never fetches remote content); matrix entry stays so a future fetch feature re-opens it |
| Parser isolation | Deadline-guarded bounded passes (ADR 0024/0025, F4-04) |
| Prompt injection | ADR 0040 adversarial fixtures (F7-03) |
| Cost abuse | Gateway budgets (ADR 0038) |
| Secret rotation exercise | **Operator-pending** (T13) |

## Pre-pilot gate

Every row with an `operator-pending` prevention must be either resolved or explicitly accepted by the operator before pilot start (plan S7: no high-severity unresolved finding enters the pilot). T13, T15, T19, T20 are the blocking set for operations; T7 (CSP reporting) and T16 (quotas) are medium and tracked.
