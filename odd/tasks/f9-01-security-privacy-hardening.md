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
- **T2** [S1,S2] — `RateLimiter` core (RED→GREEN, injected clock) + login/API wiring + `429` API tests.
- **T3** [S3] — Security headers in `next.config.mjs` + pinning web test; live curl check against the stack.
- **T4** [S4,S6,S7] — `docs/security/threat-model.md` with the control matrix (prevention/detection/response × owner × status).
- **T5** [S5] — `docs/security/privacy-retention.md`.
- **T6** [S1-S7] — Gates (`make ci`), marks, merge FF, push, memory.

## Log

- **L1** (2026-10-19) — User: "f9-01" — the plan's F9-01 (security and privacy hardening), first package of Phase 7. Scope chosen: "Esencial verificable (recomendado)" — rate limiting (login + API), security headers, threat model + control matrix, privacy/retention docs; secret manager, SAST/SBOM, WAF, storage quotas, container hardening and legal review documented as operator pendings.
