# Privacy and retention (F9-01, ADR 0046 D5)

**Status:** Behavior documentation, not a legal document.
**Audience caveat:** this page states what the system *does*. A legal/privacy review must match the actual audience and regions before any pilot — **this repository cannot substitute for that review** (plan risk note).

## What personal data exists

| Category | Content | Where | Primary decisions |
|---|---|---|---|
| Identity | Email, password hash, tenant membership, consent version | PostgreSQL (`identity` schema, F1-01) | ADR 0028-adjacent; accounts are per tenant |
| Sessions | Session id, CSRF token, expiry | HttpOnly cookie + PostgreSQL (F1-01) | Idempotent logout; `session_cookie_secure` required in deployment |
| Documents | Uploaded files (originals) | Object storage (private bucket, F1-03) | Tenant-scoped access only |
| Canonical content | Extracted/normalized text, token spans, versions | PostgreSQL (F2-01/F2-02) | Versioned; content never silently rewritten |
| Reading activity | Positions, sessions, playback events | PostgreSQL (F3-04) | Powers progress + insights; exportable |
| Learning records | Calibration attempts, assessment answers, training plans, statistics | PostgreSQL (F5-01..F5-04) | Transparent aggregates (ADR 0031); effectiveness score deferred (ADR 0032) |
| AI artifacts | Enrichment items with citations, quality states | PostgreSQL via artifact repository (ADR 0040) | Citations are canonical node ids; no chain-of-thought is ever stored (ADR 0040 D7) |
| AI requests | Model/prompt/schema versions, usage, latency, safety metadata | Gateway logs (F7-01, ADR 0038) | Consent and document policy checked *before* dispatch; redaction applied to dispatched text |
| Audit events | Append-only security/lifecycle events | PostgreSQL (F1-05) | Retained deliberately — see retention below |
| Rate limiting | Client key (IP or forwarded hop), credential keys | In-process memory only | Ephemeral; never persisted, never logged with request payloads |

## What deletes data

- **Document deletion** (F2-05): removes the document's originals, canonical content, tokens, and derived artifacts, with audit events.
- **Analytics deletion** (F5-06): clears statistics/insights aggregates on request, exportable before deletion.
- **Session logout** (F1-01): revokes the session server-side; unknown/revoked sessions get the same response.
- **Supersession, not overwrite** (ADR 0040 D4): regenerating AI artifacts supersedes — prior runs stay queryable until document deletion removes them. This is a retention decision, documented here and in the ADR.

## What is retained, and why

- **Audit events (F1-05)** are append-only by design: they are the evidence base for the threat model's detection and response columns (see `threat-model.md`). A retention window for them is an **operator decision pending** — the default is indefinite until an operator policy exists.
- **Superseded AI artifacts** are retained for provenance until their document is deleted.
- **Backups** (F9-04, ADR 0050): daily encrypted backups with a **30-day retention window**. A
  completed deletion erases the live copy immediately; the data ages out of backups as the
  containing daily backup cycles out of retention. Threat model T18's response says exactly this —
  say so plainly if a user asks.

## What leaves the system

- **AI providers** receive document text only when the model gateway policy allows it: consent recorded, document policy permitting, mode not `disabled`, and within budget (ADR 0038). Redaction runs before dispatch; prompt/schema versions and usage are logged locally, never sent onward.
- **Nothing else** ships data off-platform: no third-party scripts (CSP is same-origin), no analytics beacons, no remote fonts (next/font self-hosts, ADR 0041 D10).

## Honest gaps (also tracked in the threat model)

- **Account deletion flow**: document and analytics deletion exist; a complete self-service account-erasure journey is a pending surface.
- **Audit-event retention window**: operator decision pending.
- **Backup erase cycles**: 30-day retention (F9-04, ADR 0050 D6); offsite replicas and key rotation remain operator pendings.
- **Legal/privacy review**: required before pilot; must match audience and regions. This document is an input to that review, not its conclusion.
