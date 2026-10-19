# F7-02 — Deterministic NLP feature pipeline (essential, verifiable)

The NLP feature pipeline for F7-02, scoped by the user to the "essential verifiable" option
(ADR 0039): a pure deterministic extractor with a pinned model registry, safe language-routing
degradation, a versioned feature schema, artifact persistence keyed for invalidation, and an
`NLP_FEATURES` batch job on the existing queue. Real dependency parsing and statistical NER are
deferred (D1).

## Specs

- **S1:** "model registry/versioning" — `NLP_MODEL_VERSION` pins the extractor; the registry
  refuses unknown versions; reprocessing for a pinned version is byte-reproducible.
- **S2:** "language routing … unsupported languages degrade safely" — full profile for profiled
  languages (es, en); minimal profile + low confidence + `degraded` flag for everything else;
  nothing raises on unsupported or absent languages.
- **S3:** "feature schema, … confidence" — a versioned schema with per-group confidence; the
  artifact shape is pinned by decision tests.
- **S4:** "invalidation when content/model versions change" — artifacts keyed by
  `(document_id, content_version, model_version, schema_version)`; a key change invalidates by
  replacement, never in-place mutation.
- **S5:** "NLP worker queue and feature artifacts … batch jobs" — `NLP_FEATURES` rides the
  existing jobs queue and worker pattern; the worker persists one artifact per document version.
- **S6:** "Reprocessing is reproducible for a pinned model; … reading readiness is unaffected;
  golden feature fixtures" — golden fixtures pin the artifact bytes for a representative
  document; a test proves the readers never consume NLP artifacts.

## Tasks

- **T1** [S1-S6] — ADR 0039 + this feature doc. Route: docs. Commit: `feat(nlp): plan F7-02` (`13c84b8`).
- **T2** [S1,S2] — model registry (version pinning, unknown-version refusal) + language routing
  (full/minimal profiles, degradation flag). RED→GREEN. Route: inline. Commit `cfb2896`.
- **T3** [S1,S6] — deterministic extractor: sentences, lexical stats, chunks, difficulty
  estimate, rule-based entities + golden fixtures. RED→GREEN. Route: inline. Commit `8c5f987`.
- **T4** [S3,S4] — versioned feature schema + in-memory artifact repository keyed for
  invalidation. RED→GREEN. Route: inline. Commit `ba95296`.
- **T5** [S5,S6] — `NLP_FEATURES` job type + worker wiring + reading-readiness isolation test.
  Route: inline. Commit `78c601c`.
- **T6** [S1-S6] — full suites, `make ci`, plan marks, native assess, merge FF, push.
  Routing fix for the new shared `JobType` member: commit `9382453`.

## Log

- **L1** (2026-10-19) — "F7-02" (user launched the package after closing F7-01). Scope question
  asked; user picked "1. Esencial verificable (recomendado)": pure deterministic extractor +
  pinned registry + safe language degradation + versioned schema + keyed invalidation + job on
  the existing queue + golden fixtures; real dependency parsing and statistical NER documented as
  pending. Explored first: no NLP dependency exists, the jobs queue (`JobType`/`JobStatus`) is
  reusable, and `insights.py` already treats difficulty as an honest estimate (None default).
- **L2** (2026-10-19) — All tasks T1–T6 landed. Evidence: registry `cfb2896` (5 tests),
  extractor `8c5f987` (9 tests + golden fixture `golden-nlp-1.0.0-es.json`), artifacts
  `ba95296` (5 tests), job/worker `78c601c` (6 tests incl. two structural isolation pins),
  routing fix `9382453` (caught by the pre-existing `test_every_job_type_is_routable` gate).
  Full API suite: 838 passed, 44 skipped. Honest scope notes: the extractor is the deterministic
  rule-based pipeline only (dependency parsing and statistical NER remain documented as pending,
  per L1); the artifact repository is the in-memory half — durable storage follows when a
  consumer exists; difficulty is a lexical estimate with 0.5 confidence, never a reader property.
