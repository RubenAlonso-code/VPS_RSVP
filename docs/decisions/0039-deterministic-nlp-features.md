# ADR 0039: Deterministic NLP feature pipeline (essential, verifiable)

- **Status:** Accepted
- **Date:** 2026-10-19
- **Deciders:** RSVP Phase 3 (VS5)
- **Package:** F7-02 — Add deterministic NLP feature pipeline (scoped by the user to the
  "essential verifiable" option; the full plan spec remains the reference for later work)

## Context

The plan requires computing reproducible language, sentence, entity, lexical, dependency,
difficulty, and chunk features before generative work, with model registry/versioning, language
routing, a feature schema, batch jobs, confidence, and invalidation when content or model
versions change. The product already has: a versioned jobs queue (`JobType`, in-memory and
Celery adapters), honest absence conventions (`insights.py`: unknown difficulty stays `None` —
consistent with the plan's note that difficulty is an estimate, not a reader property), and no
NLP dependency at all (no spaCy/nltk/stanza). F7-01's gateway boundary does not apply here: the
pipeline is deterministic, pre-generative, and local by construction.

## Decisions

### D1 — Scope: a pure deterministic extractor; no NLP dependency, dependency parsing deferred

The extractor is pure Python with rule-based sentence segmentation, lexical statistics, chunk
features, a heuristic difficulty estimate, and rule-based entity mentions. **Real dependency
parsing and statistical NER stay out** — they need heavyweight pinned model binaries to be
reproducible and are recorded as pending in the plan. The deterministic pipeline's
reproducibility comes from pinning its own version, not from a third-party model.

### D2 — Model registry: the pipeline is the model, pinned by version

`NLP_MODEL_VERSION` names the exact extractor behavior; the registry maps a model version to its
implementation and refuses unknown versions. Reprocessing for a pinned model version is
byte-reproducible — golden fixtures pin the artifact for a representative document, and any
behavioral change is a version bump with regenerated fixtures, never a silent drift (the same
discipline as the engine's `PLAN_VERSION`/`POLICY_VERSION`).

### D3 — Language routing degrades safely and never raises

The primary subtag selects a feature profile: full features for profiled languages (Spanish,
English), a minimal profile (sentences + lexical counts only, low confidence, an explicit
`degraded` flag) for everything else. An unknown or absent language degrades the same way.
Reading readiness is unaffected by construction: features are asynchronous artifacts and no
reader path consumes them.

### D4 — Feature schema is versioned and artifacts are keyed for invalidation

`FeatureSchemaVersion` names the artifact shape. Artifacts are keyed by
`(document_id, content_version, model_version, schema_version)`; a changed content version or
model version invalidates by key change — nothing is mutated in place, so a stale artifact can
never be served as current.

### D5 — Batch work rides the existing jobs queue

A new `NLP_FEATURES` job type reuses the `JobType`/`JobStatus` queue and its in-memory and
Celery adapters; the worker extracts features for one document version and persists the
artifact. Backpressure is the queue's existing concern; the worker stays synchronous and pure.

### D6 — Difficulty is an estimate, kept distinct from the reader

The difficulty estimate is lexical (sentence length, word length, rare-word ratio) and is
labelled as an estimate with a confidence; it never feeds reader-facing pacing or insights'
calibrated measures — the plan's risk note becomes a structural separation.

## Consequences

- F7-03's enrichment consumes deterministic features with confidence instead of recomputing.
- Adding a language profile or a real dependency parser later is a registry entry plus a model
  version bump; artifacts invalidate by key and recompute.
- The reader and insights surfaces stay untouched: no synchronous dependency on NLP artifacts.
