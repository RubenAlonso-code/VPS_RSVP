# F5-04 — Transparent statistics and aggregates

Insights derived on read (ADR 0031): versioned raw measures, device-drift separation by
construction, sample honesty, and a served metric dictionary. No new persistence.

## Specs

- **S1** — The metric dictionary is served at `GET /api/v1/insights/dictionary`, carrying
  `AGGREGATE_COMPUTATION_VERSION` ("insights-aggregates-v1") and every metric's name, unit, source
  events, and caveats (tokens-per-minute not words; pause proxies exploratory).
- **S2** — Document insights at `GET /api/v1/documents/{id}/insights`: owner-scoped (403 for
  others, audited); raw measures only — `tokens_per_minute` samples from consecutive
  `position_report` events within one session with integer `token` payloads; comprehension ratio
  from scored non-appealed attempts; retention = negative-delta fraction; effort = sessions and
  active minutes; pauses/rewinds counts and rates.
- **S3** — Sample honesty: each metric reports `sample_count`; `insufficient_sample: true` below
  5 usable samples; `late_event_ratio` exposed; missing components listed by name; nothing
  imputed; sessions without usable samples contribute missing data, never zeros.
- **S4** — Device drift separated: time math never crosses sessions; only counts combine across
  devices; per-mode and per-device dimensions reported; language/difficulty from document
  metadata, absent when unknown.
- **S5** — User overview at `GET /api/v1/insights/overview`: roll-up across the user's documents
  by language and mode, same honesty rules; derivation is pure over append-only sources, so late
  and duplicate events are incorporated without a recompute job.

## Tasks

- **T1** (S1, S2, S3, S4, S5) — ADR 0031 + domain `app/domain/insights.py`: derivation function,
  metric dictionary, version constant. Commit: feat(insights).
- **T2** (S2, S5) — application `app/application/insights.py`: service with ownership and audit;
  port additions for reading/assessment source access. Commit: feat(insights).
- **T3** (S1, S2, S5) — API `app/api/insights.py` (3 routes) + wiring in `main.py`/`runtime.py`.
  Commit: feat(insights).
- **T4** (S1..S5) — RED first: `tests/test_insights.py` (domain) and `tests/test_insights_api.py`
  (contract). Commit: test(insights) — RED observed before implementation.
- **T5** (all) — Gates (suite, ruff, mypy, `make ci`), native review, merge FF, task doc closure.

## Log

- **L1** (2026-10-18) — "F5-04": user authorized the package. ADR 0031 written
  (D1 derived-on-read, D2 versioned dictionary, D3 bounded raw measures, D4 drift separation,
  D5 sample honesty, D6 dimensions/ownership, D7 three routes).
- **L2** (2026-10-18) — F5-04 closed end-to-end: commit `230bce4` (12 files, +1393 lines), native
  review `review-fb3e1039061e7878` (tier medium, readability + reliability, 2 reviewer slots)
  **APPROVED sin bloqueantes**; 2 hallazgos informativos (R2-redundant-comprehension-override,
  R3-language-pinned-to-version-1), authority burned (`consumed_revision sha256:69f03bde...`),
  merge FF → main `230bce4` + push. Gates: 735 passed / 44 skipped, ruff, mypy 104 files, `make ci`
  verde. Backlog: 39 informativos.
