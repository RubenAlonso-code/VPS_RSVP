# F5-02 — Deterministic comprehension question bank and attempts

Phase 3 (VS3) package 2: measure comprehension without generative AI. ADR:
`docs/decisions/0029-deterministic-assessment.md`.

## Specs

- **S1** — "Every question links to evidence": each question carries `node_stable_id` + `SourceSpan`
  + the canonical `version` its evidence was computed against; questions without a span are invalid.
- **S2** — "Scoring is reproducible": `score_attempt` is a pure function pinned by unit tests for
  all four kinds (`multiple_choice`, `ordering`, `matching`, `short_answer` with an accepted-answer
  rubric after casefold + whitespace collapse); the result records `scoring_version`.
- **S3** — "Low-quality questions do not silently count as reliable evidence": only `reviewed`
  questions with a matching `version` are served by the listing API; drafts/retired/stale stay out;
  attempts record the question's quality and scoring rules at score time.
- **S4** — "Never score unsupported open answers with false precision": a `short_answer` question
  without accepted answers refuses to score (`UnsupportedScoring`), both in the domain and via 422.
- **S5** — "Scoring unit tests; authorization; source reveal; version mismatch; appeal workflow":
  the API suite pins the journey — create, list servable (version mismatch excluded), attempt with
  span-backed evidence reveal, stranger 403, appeal marking with exclusion semantics.

## Tasks

- **T1** (S1, S2, S4) — Domain: `domain/assessment.py` (vocabulary, question/attempt models,
  `score_attempt`), `domain/assessment_seed.py` (curated reviewed seed set).
- **T2** (S3, S5) — Application: `application/assessment.py` (ownership + audit, create/list/attempt/
  appeal), repository port + fakes.
- **T3** (S1, S3) — Persistence: migration `0011_assessment.py` + SQL repo.
- **T4** (S5) — API: `/api/v1/documents/{id}/questions` routes + schemas + runtime wiring.
- **T5** — Gates: suite, ruff, mypy, `make ci`; commit; native review; merge; task doc closure.

## Log

- **L1** (2026-10-18) — "Siguiente fase" (Phase 3 continuation). ADR 0029 written (D1 bounded
  domain, D2 question schema, D3 deterministic scoring, D4 attempts + appeals, D5 honest serving,
  D6 persistence + API, D7 seed bank).
- **L2** (2026-10-18) — F5-02 closed end-to-end: commit `f094d3f` (16 files, +1867 lines), native
  review `review-e2f0395309b8cec6` (tier medium, readability + reliability, 2 reviewer slots)
  **APPROVED sin bloqueantes**; 2 hallazgos informativos (R2-test-helper-annotation,
  R3-attempt-lacks-question-version), authority burned (`consumed_revision sha256:236c5e45...`),
  merge FF → main `f094d3f` + push. Gates: 684 passed / 44 skipped, ruff, mypy 97 files, `make ci`
  verde. Backlog: 35 informativos.
