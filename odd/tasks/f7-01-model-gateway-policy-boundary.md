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

- [x] **T1** [S1-S6] — ADR 0038 + this feature doc. Route: docs. Commit: `feat(ai): plan F7-01`.
  Evidence: `3d1c8a6` — ADR 0038 (D1-D6) + this document.
- [x] **T2** [S1,S2,S4] — domain contract (`ModelGateway`, request/response/metadata types, policy
  errors) + pure policy matrix core + import-direction test. RED→GREEN. Route: inline.
  Evidence: `82df092` — domain contract + pure policy matrix (StrEnum modes, typed denials, reason per gate); 7 decision tests.
- [x] **T3** [S1,S5] — gateway adapters: disabled (typed denial), fake (canned response, contract
  tests), cloud/local (honest no-adapter error) + daily budget ledger. RED→GREEN. Route: inline.
  Evidence: `0db1426` — DisabledModelAdapter, FakeModelAdapter, honest NoAdapterConfigured, ModelGatewayService with short-circuit dispatch, per-process BudgetLedger; 9 tests.
- [x] **T4** [S3,S6] — prompt redaction before dispatch + no-log guarantee tests + observability
  metadata on the response. RED→GREEN. Route: inline.
  Evidence: `17b87b2` — redact_prompt (emails, digit runs ≥7) applied before dispatch, no-log tests on both paths; 21 tests across the gateway suites.
- [x] **T5** [S1] — runtime factory: `model_mode` selects the adapter; `disabled` stays the default.
  Route: inline.
  Evidence: `8bef52b` — build_model_gateway in runtime.py: disabled default, active modes honest, unknown mode a configuration error; 3 tests.
- [x] **T6** [S1-S6] — full suites, `make ci`, plan marks, native assess, merge FF, push.

  Evidence: `make ci` green after one ruff-format pass on the new test files; native assess below.
## Log

- **L1** (2026-10-19) — "F7-01" (user launched the package after closing F6-04; Phase 6 done).
  Scope question asked; user picked "1. Esencial verificable (recomendado)": gateway contract +
  policy matrix + disabled adapter + fake adapter + budget ceiling + redaction/no-log +
  observability; no real provider adapter — cloud/local answer honestly that none is configured.
  Explored first: no gateway/LLM infrastructure exists; `settings/config.py` already defines
  `model_mode = "disabled"` and `model_daily_budget_usd` anticipating this package.
- **L2** (2026-10-19) — All tasks landed on `feature/f7-01-model-gateway` with RED→GREEN
  for the four cores (policy matrix, gateway/budget, redaction/no-log, factory). Deferred per
  L1/D1: no real provider adapter — cloud/local/hybrid refuse honestly until a policy-approved
  adapter lands; the ledger's per-process approximation is recorded in D5.
- **L3** (2026-10-19) — `make ci` failed once at lint (3 test files needed `ruff format` after
  the batch); formatted, gate green.
