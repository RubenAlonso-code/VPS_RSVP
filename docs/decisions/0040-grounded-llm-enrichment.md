# ADR 0040: Grounded LLM enrichment with citations and quality states (F7-03)

Date: 2026-10-19 · Status: accepted · Packages: F7-03 (essential, verifiable scope)

## Context

F7-01 shipped the policy boundary (`ModelGatewayService`, `PolicyDenied`, redaction, budget); F7-02
shipped the deterministic feature pipeline (chunked text, versioned artifacts). F7-03 adds optional
generated enrichment — summaries, concepts, vocabulary, questions — that must remain traceable to
source spans and never present unverified output as trustworthy. No real provider adapter exists
(D1 of ADR 0038); the essential scope here is the grounding machine itself, exercised through
scripted fake models.

## Decisions

- **D1 — Every item cites canonical spans.** Each enrichment item carries one or more citations
  `(node_stable_id, token_ordinal_start, token_ordinal_end)` into the canonical version it was
  generated from. An item with zero citations, or citations that fail verification, can never be
  `validated`.
- **D2 — Citation verification is mechanical.** *Existence*: every cited node id must exist in the
  generated-from version. *Grounding*: the cited node's normalized text must overlap the item's
  claim above a fixed word-overlap threshold (0.2 Jaccard on normalized word sets) — an honest
  heuristic, not entailment. The threshold is a named constant; tightening it is a schema-version
  change, not a silent edit.
- **D3 — Quality states with a guarded machine.** `draft → validated | rejected`;
  `validated → accepted | superseded`; `accepted → superseded`; `rejected` and `superseded` are
  terminal. Verification failures land items in `rejected` with the reason, never in `validated`.
- **D4 — Regeneration supersedes.** A new enrichment run for the same
  `(document_id, content_version, model_version)` creates a fresh artifact in `draft` and marks the
  previous one `superseded` — nothing is overwritten; the old artifact stays queryable for
  provenance. Artifacts are keyed like F7-02's, plus a run ordinal.
- **D5 — Prompts are immutable, minimal, and injection-framed.** Templates are frozen constants
  with versions; context is built from the document's own chunks with a hard character cap;
  document text is framed as data between explicit delimiters with an instruction that its
  contents must never be followed as instructions. Nothing in the model's output can change the
  pipeline's decisions — output is parsed as data only.
- **D6 — Policy runs before generation.** The service calls `ModelGatewayService.generate` — mode,
  consent, and document policy short-circuit exactly as ADR 0038 defines; `disabled` mode yields an
  honest typed denial recorded on the job, never a silent empty artifact.
- **D7 — No hidden reasoning.** Stored artifacts keep the generated text, citations, states, and
  gateway usage metadata; no chain-of-thought field exists anywhere in the schema, and a fixture
  asserting its absence pins that.

## Consequences

Real dependency parsing of entailment, a provider adapter, HTTP endpoints, and reader UI remain
pending (they follow in the full F7-03 scope). The fake-model fixtures are the executable
specification of the six adverse cases the plan names: invalid schema, missing citation, prompt
injection, timeout, partial output, and supersession.
