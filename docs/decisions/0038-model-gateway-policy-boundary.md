# ADR 0038: Model gateway and policy boundary (essential, verifiable)

- **Status:** Accepted
- **Date:** 2026-10-19
- **Deciders:** RSVP Phase 3 (VS5)
- **Package:** F7-01 — Implement model gateway and policy boundary (scoped by the user to the
  "essential verifiable" option; the full plan spec remains the reference for later work)

## Context

The plan requires centralizing provider routing, privacy policy, budgets, redaction, validation,
observability, and fallback eligibility behind one `ModelGateway.generate` boundary, with
disabled/local/cloud/hybrid modes, consent and document policy enforced before dispatch, and
model/prompt/schema versions, usage, latency, and safety metadata captured. The configuration
already anticipates this: `settings/config.py` defines `model_mode = "disabled"` ("the only
supported mode until Phase 5") and `model_daily_budget_usd`. No gateway, provider, or enrichment
infrastructure exists yet; later F7 packages (NLP pipeline, enrichment, flashcards) will consume
the boundary.

## Decisions

### D1 — Scope: essential and verifiable; no cloud adapter in this package

This package delivers the gateway contract, the pure policy matrix (mode × consent × document
policy), the fully-supported disabled adapter, a fake adapter for tests, the daily budget
ceiling, prompt redaction with no-log guarantees, and observability metadata. **No real provider
adapter ships**: `cloud` and `local` modes respond with an honest "no adapter configured" error
instead of reaching the network. A later package adds the policy-approved adapter (and, per the
plan's risk note, any fallback provider needs its own policy approval — a different data boundary
is a policy decision, not a technical fallback).

### D2 — The contract is a domain port; providers live only in adapters

`ModelGateway.generate` lives beside the other application ports; adapters implement it. Domain
and application modules never import a provider SDK — the acceptance criterion is enforced by an
import-direction test. Requests carry a purpose and an explicit policy payload (the caller's
consent decision and the document's AI policy); responses carry the generated text plus
structured metadata.

### D3 — The policy matrix is a pure core, decided before any adapter sees the request

One pure function decides allow/deny from (mode, consent, document policy, budget state) and
returns a reason. Denial short-circuits: denied content never reaches an adapter — pinned by
tests on every denied path. Modes: `disabled` denies all generation; `local`/`cloud`/`hybrid`
require both user consent and a document policy that permits AI; the budget ceiling denies when
the day's recorded spend would exceed `model_daily_budget_usd`.

### D4 — Disabled mode is fully supported, not an error path

In `disabled` mode the gateway returns a typed, honest policy denial for every generation request
— the product's default posture (F5-05 deferred generative features; SG-5 governs consent). A
disabled denial is a normal, expected outcome with a reason, not a crash or a silent drop.

### D5 — Budget is a per-process daily ceiling with an honest limitation

The ledger records estimated spend per UTC day in memory and denies when a request would push the
day past `model_daily_budget_usd` (a zero ceiling denies everything chargeable). The ledger is
per-process: multi-worker deployments each hold their own counter, so the ceiling is approximate
at the fleet level — recorded honestly here and revisited when a real provider adapter lands.

### D6 — Redaction before dispatch; prompts are never logged

A redaction pass strips obvious personal identifiers (email addresses, long digit runs) from the
prompt before any adapter call, and the gateway must never log or audit prompt or completion
content — only metadata (purpose, mode, latency, usage, model/prompt/schema versions, safety
verdict). No-log tests pin that neither the audit trail nor any log sink receives prompt bytes.

## Consequences

- F7-02+ consume `ModelGateway.generate` through the container; the policy matrix and metadata
  shape are designed to move to a real adapter without interface change.
- `cloud`/`local` modes are wired and honest about their missing adapter, so flipping a provider
  in is a configuration plus one adapter, not a boundary redesign.
- The budget ledger's per-process approximation is visible in the ADR, not hidden in code.
