# ADR 0046: Security and privacy hardening (F9-01, essential verifiable scope)

**Status:** Accepted
**Date:** 2026-10-19
**Related:** ADR 0021 (render safety/CSP), ADR 0022 (archive safety), ADR 0027 (malware scanning), ADR 0034 (PWA), ADR 0038 (model gateway policy boundary), ADR 0040 (prompt-injection fixtures), F1-01 (authorization boundary), F1-05 (audit events), F4-04 (parser isolation), F5-06 (deletion), F9-01 of `docs/architecture/PLAN_RSVP.md`.

## Context

Phase 7 opens with closing the platform threat model. Much of the surface already has implemented, tested defenses from earlier phases; the user chose the **essential verifiable scope** (seventh consecutive): implement the one genuinely missing control (rate limiting), add the missing security headers, and produce the documentary deliverables — threat model with a control matrix naming prevention/detection/response ownership, and privacy/retention documentation. Infrastructure items that need an operator environment (secret manager, SAST/SBOM tooling, WAF, incident drills) are documented as explicit operator pendings, not hand-waved as done.

**This plan cannot substitute for legal/privacy review** (plan risk note): the privacy doc states what the system does; audience/regions review stays a human obligation before pilot.

## Decisions

**D1 — Rate limiting is a first-class control, implemented in-process.** A deterministic `RateLimiter` (fixed sliding window keyed by `key`, injected clock for tests) backs two surfaces: the login endpoint (brute-force containment, strict per-key window) and the API surface (generous per-identity window). Exceeding a limit answers `429` with the existing `RATE_LIMITED` error shape — no new failure vocabulary. Limits live in settings; the limiter is in-memory (single-process scope) and the horizontal-scale story (shared store) is an operator pending, documented.

**D2 — Login limiting keys on both client and credential.** `login:{client}` and `login-email:{email}` windows both apply: an attacker rotating IPs still exhausts the per-email window, and a victim's email cannot be flooded from one IP without cost. The API limiter keys on the authenticated identity when present, else the client key.

**D3 — Headers close the remaining browser surface.** CSP already ships (ADR 0021). Added: `X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`, and a minimal `Permissions-Policy`. Pinned by a web test asserting the configured header set.

**D4 — The threat model names an owner for every threat.** `docs/security/threat-model.md` enumerates the threats per surface (uploads, rendering, tenants, providers, costs, exports, deletion, auth) and maps each to prevention (implemented, with ADR/test references), detection (logs/alerts, honest gaps), and response (runbook step or operator pending). No threat is listed without all three columns filled — "operator pending" is a valid response entry, silence is not.

**D5 — Privacy/retention documentation states behavior, not promises.** `docs/security/privacy-retention.md` records what personal data exists (identity, content, positions, assessments, AI artifacts, audit events), where it lives, what deletes it (F2-05/F5-06 flows), what is retained and why (audit events), and the explicit caveat that legal/privacy review for the actual audience and regions is a human obligation outside this repository.

**D6 — Structural defenses stay the primary XSS story.** React escaping plus CSP remain the prevention; no new sanitizer dependency is introduced. The stored-XSS entry in the threat model references the render-safety decision and the CSP test, with response = regression fix procedure.

**D7 — No high-severity finding may enter the pilot unresolved.** The control matrix carries a status column; anything not `implemented` is `operator-pending` with an owner role. The matrix is the pre-pilot gate artifact.

## Scope boundary

In scope: rate limiter (login + API) with tests, security headers with a pinning test, threat model + control matrix, privacy/retention documentation. Out of scope (honest operator pendings, listed in the matrix): secret-manager integration and rotation drills, SAST/SBOM pipeline tooling, WAF/DDoS edge protection, shared-store rate limiting for horizontal scale, storage quotas, container hardening (non-root/read-only), incident-response exercise, and legal/privacy review.

## Consequences

- Brute-force and API abuse get a concrete, tested control (D1/D2) answering the standard error shape.
- The browser surface is fully declared by headers, pinned by tests (D3/D6).
- Every identified threat has prevention/detection/response ownership on paper, with honest `operator-pending` status instead of silent gaps (D4/D7) — the pre-pilot review artifact.
- The privacy story is documented as behavior with the legal-review caveat prominent (D5).
