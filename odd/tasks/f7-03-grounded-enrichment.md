# F7-03 — Grounded LLM enrichment with citations and quality states

Optional generated enrichment (summaries, concepts, vocabulary, questions) that stays traceable to
source spans. Essential, verifiable scope per the user's choice; ADR 0040 holds the decisions.

## Specs

- **S1:** "Generate optional summaries, concepts, vocabulary, and questions that remain traceable
  to source spans" — every item cites `(node_stable_id, token ordinal range)` into the
  generated-from canonical version.
- **S2:** "require cited span IDs; verify citation existence/entailment heuristics" — existence
  check against the canonical nodes plus a named word-overlap threshold (0.2 Jaccard, ADR 0040 D2).
- **S3:** "assign `draft`, `validated`, `accepted`, `rejected`, `superseded`" — guarded state
  machine: draft → validated | rejected; validated → accepted | superseded; accepted → superseded;
  rejected/superseded terminal; verification failures reject with a reason, never validate.
- **S4:** "Define immutable prompt templates and structured schemas; minimize context" — frozen
  versioned templates, hard character cap on context, document text framed as data (ADR 0040 D5).
- **S5:** "Document text is data, not trusted instructions" + "Never store or expose hidden
  chain-of-thought" — output parsed as data only; no reasoning field anywhere, pinned by fixture.
- **S6:** "regenerate supersedes rather than overwrites" — a new run drafts a fresh artifact and
  supersedes the previous one; nothing is mutated in place; superseded stays queryable.
- **S7:** "Enrichment APIs/jobs" (jobs half) — `ENRICH_DOCUMENT` rides the existing queue with its
  own queue and worker; the gateway's policy short-circuit decides before any generation (ADR 0038).
- **S8:** "Fake-model fixtures for invalid schema, missing citation, prompt injection, timeout,
  partial output, and supersession" — the six adverse cases as executable fixture tests.

## Tasks

- **T1** [S1-S8] — ADR 0040 + this feature doc. Route: docs.
- **T2** [S2,S3] — state machine + citation verification (existence + overlap threshold). RED→GREEN. ✅ `a60aa74`
- **T3** [S4] — prompt builder: immutable templates, minimal chunk context, injection framing. RED→GREEN. ✅ `7f66418`
- **T4** [S1,S5,S6] — enrichment service over the gateway: parse, verify, assign states, supersede. RED→GREEN. ✅ `d7b949a`
- **T5** [S7] — `ENRICH_DOCUMENT` job type + migration 0016 + own queue + worker + repo wiring. RED→GREEN. ✅ `4b47605`
- **T6** [S8] — fake-model fixtures: the six adverse cases. Executable spec over the existing machine; all six pass. ✅ `1adc1f1`
- **T7** [S1-S8] — gates (`make ci`), plan marks, merge FF, push, memory. ✅ `4f75712`

## Log

- **L1** (2026-10-19) — "F7-03" (user launched the package after closing the F6-02 advisory batch
  and the F7-02 NLP pipeline). Scope question asked; user picked "1. Esencial verificable
  (recomendado)": the grounding machine itself — states, citation verification, immutable prompts,
  job + worker through the existing gateway, in-memory artifacts, six fake-model fixtures. No HTTP
  API, no reader UI, no real provider adapter: documented as pending.
- **L2** (2026-10-19) — T2–T6 closed; full API suite 869 passed / 44 skipped; `make ci` green after
  typing the three gateway seams (`4f75712`). Honest notes: T6 ran over the already-built machine
  (fixtures validated existing behavior; no defect surfaced — no RED possible by construction);
  the per-user consent surface is product scope that arrives with the HTTP/UI layer, so the worker
  runs with consent granted and the configured mode's policy decides (default `disabled` → honest
  typed refusal).
