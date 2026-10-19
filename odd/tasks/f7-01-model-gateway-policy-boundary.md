# F7-01 — Model gateway and policy boundary (essential, verifiable)

The model gateway for F7-01, scoped by the user to the "essential verifiable" option (ADR 0038):
the `ModelGateway.generate` contract, a pure policy matrix, a fully-supported disabled adapter, a
fake adapter for tests, the daily budget ceiling, redaction with no-log guarantees, and
observability metadata. No real provider adapter ships in this package (D1).

## Specs

- **S1:** "Define `ModelGateway.generate` … add disabled/local/cloud/hybrid modes" — the contract
  is a domain port beside the application ports; the four modes gate dispatch; `disabled` returns
  a typed honest denial for every request (fully supported, not an error path).
- **S2:** "enforce consent and document policy before dispatch" — one pure policy function
  decides allow/deny with a reason from (mode, consent, document policy, budget state); denial
  short-circuits before any adapter call.
- **S3:** "capture model/prompt/schema versions, usage, latency, and safety metadata" — every
  allowed call returns structured metadata; the audit trail and logs never receive prompt or
  completion content (no-log guarantee, tested).
- **S4:** "No direct provider SDK exists in domain modules" — an import-direction test pins that
  domain and application modules never import provider/adapters modules.
- **S5:** "budget ceiling" — the daily ledger denies a request that would push the UTC day past
  `model_daily_budget_usd`; a zero ceiling denies everything chargeable; the per-process
  approximation is documented (D5).
- **S6:** "redaction … Adapter contracts; policy matrix" — prompts are redacted before dispatch
  (emails, long digit runs); the fake adapter's contract and the policy matrix are pinned by
  decision tests; `cloud`/`local` modes answer with an honest "no adapter configured" error.

## Tasks

- **T1** [S1-S6] — ADR 0038 + this feature doc. Route: docs. Commit: `feat(ai): plan F7-01`.
- **T2** [S1,S2,S4] — domain contract (`ModelGateway`, request/response/metadata types, policy
  errors) + pure policy matrix core + import-direction test. RED→GREEN. Route: inline.
- **T3** [S1,S5] — gateway adapters: disabled (typed denial), fake (canned response, contract
  tests), cloud/local (honest no-adapter error) + daily budget ledger. RED→GREEN. Route: inline.
- **T4** [S3,S6] — prompt redaction before dispatch + no-log guarantee tests + observability
  metadata on the response. RED→GREEN. Route: inline.
- **T5** [S1] — runtime factory: `model_mode` selects the adapter; `disabled` stays the default.
  Route: inline.
- **T6** [S1-S6] — full suites, `make ci`, plan marks, native assess, merge FF, push.

## Log

- **L1** (2026-10-19) — "F7-01" (user launched the package after closing F6-04; Phase 6 done).
  Scope question asked; user picked "1. Esencial verificable (recomendado)": gateway contract +
  policy matrix + disabled adapter + fake adapter + budget ceiling + redaction/no-log +
  observability; no real provider adapter — cloud/local answer honestly that none is configured.
  Explored first: no gateway/LLM infrastructure exists; `settings/config.py` already defines
  `model_mode = "disabled"` and `model_daily_budget_usd` anticipating this package.
