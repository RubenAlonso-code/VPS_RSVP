# F9-01 — Security and privacy hardening (essential verifiable)

Close the platform threat model across uploads, rendering, tenants, providers, costs, exports, and deletion (plan Phase 7). Scope per user choice: essential verifiable — rate limiting + security headers implemented with tests, threat model/control matrix and privacy/retention documented; operator infrastructure items listed as honest pendings. ADR 0046.

## Specs

- **S1** — "Rate/concurrency/storage/model-cost limits": deterministic `RateLimiter` (sliding window, injected clock) backing the login endpoint (strict window) and the API surface (generous window); exceeding answers `429` with the `RATE_LIMITED` error shape; limits configurable in settings.
- **S2** — Login limiting keys on both client and credential: rotating IPs exhaust the per-email window; one IP cannot flood a victim's email without cost.
- **S3** — "Add CSP": CSP already ships (ADR 0021); this package pins it and adds `X-Content-Type-Options`, `Referrer-Policy`, `Permissions-Policy`, pinned by a web test.
- **S4** — "Threat model, control matrix": every threat per surface (uploads, rendering, tenants, providers, costs, exports, deletion, auth) has prevention/detection/response with owner role and status (`implemented` with ADR/test refs, or `operator-pending` with owner role); no silent gaps.
- **S5** — "Privacy/retention documentation": what personal data exists, where it lives, what deletes it, what is retained and why; legal/privacy review caveat prominent.
- **S6** — "Authorization matrix, malicious archives, stored XSS, SSRF, parser isolation, prompt injection, cost abuse": each verification item maps to existing tests/ADRs in the matrix; genuine gaps become operator pendings, never fake coverage.
- **S7** — "No high-severity unresolved finding enters pilot": the matrix status column is the pre-pilot gate artifact.

## Tasks

- **T1** [S1-S7] — ADR 0046 + this document.
- **T2** [S1,S2] — `RateLimiter` core (sliding window, injected clock) + login/API wiring as FastAPI dependencies + `429` API tests. RED→GREEN. ✅ `562e5a7`
- **T3** [S3] — Security headers in `next.config.mjs` + pinning web test. RED→GREEN. ✅ `f7b9e2e`
- **T4** [S4,S6,S7] — `docs/security/threat-model.md` with the 20-threat control matrix. ✅ `e406cc4`
- **T5** [S5] — `docs/security/privacy-retention.md`. ✅ `cebe45f`
- **T6** [S1-S7] — Gates (`make ci`), merge FF, push, memory.

## Log

- **L1** (2026-10-19) — User: "f9-01" — the plan's F9-01 (security and privacy hardening), first package of Phase 7. Scope chosen: "Esencial verificable (recomendado)" — rate limiting (login + API), security headers, threat model + control matrix, privacy/retention docs; secret manager, SAST/SBOM, WAF, storage quotas, container hardening and legal review documented as operator pendings.
- **L2** (2026-10-19) — T2–T5 closed with 12 new rate-limit tests (sliding-window core, login client+credential windows, API window, health exclusion) plus the header pin; full API suite 1059 passed with zero 429 leaks into existing tests. Honest notes: the matrix distinguishes `implemented` from `operator-pending` per row — T13/T15/T19/T20 are the operator-blocking set before pilot; the plan's SSRF verification item is satisfied by absence (no server-side fetch of user URLs) and stays in the matrix so a future fetch feature re-opens it. The rate limiter is in-process: horizontal scale needs a shared store (documented, T8).
