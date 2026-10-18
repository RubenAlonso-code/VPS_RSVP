# ADR 0031: Transparent insights and aggregates (F5-04)

- Status: accepted
- Date: 2026-10-18
- Package: F5-04 — Build transparent statistics and aggregates
- Prerequisites honored: F3-04 (append-only events, versioned summaries), F5-01 (calibration
  profiles), F5-02 (scored attempts with quality and appeal semantics).

## Context

The plan (F5-04) requires raw measures before any composite score: speed, comprehension,
retention, effort, fatigue, pauses, rewinds, timing drift, and sample quality — each versioned,
with device drift separated from learner signals, sample-size warnings, dimensions by
document/language/mode/difficulty/device, honest missing data, and no cross-user comparison.

F3-04 deliberately stores events with **opaque payloads** and positions as last-write-per-device.
The server therefore cannot invent word-accurate WPM: token identity is canonical, not words.

## Decisions

- **D1 — Derived on read, never materialized in v1.** Insights are a pure function over
  append-only sources (reading sessions/events + scored attempts). There are no aggregate tables:
  late and duplicate events are incorporated by construction ("late events recompute summaries"
  holds without a recompute job), F3-04's existing `delete_for_document` already removes the
  analytics, and no new migration is needed. The derivation is deterministic and versioned; a
  materialized snapshot may be added later behind the same service interface.
- **D2 — Versioned derivation.** Every response carries
  `AGGREGATE_COMPUTATION_VERSION = "insights-aggregates-v1"`. Changing any formula changes the
  version. The metric dictionary is a code constant listing every metric: name, unit, source
  events, and caveats; it is served as an API route so clients can explain every number.
- **D3 — Raw measures, explicitly bounded.**
  - *Speed*: `tokens_per_minute` derived from consecutive `position_report` events inside one
    session (same device clock) when both payloads carry an integer `token`; sessions without
    usable samples contribute **missing data, not zeros**. Tokens, not words: a words estimate
    would be a second derived number (documented in the dictionary).
  - *Comprehension*: correct ratio over scored, non-appealed attempts on this document's questions
    (F5-02 semantics reused verbatim).
  - *Retention signal*: fraction of negative token deltas (returns to earlier tokens).
  - *Effort*: session count and active minutes (started→ended/paused spans, same-session clocks).
  - *Fatigue/effort proxies*: pause count and pause rate per 10 active minutes — labeled
    exploratory; correlations are out of scope (plan risk note).
  - No composite score exists in this package (RES is F5-05 and has its own product gate).
- **D4 — Device drift separated by construction.** All time math is **within one session** (one
  client clock): speed, active minutes, and pause rate never cross sessions, and counts are the
  only metric ever combined across devices. Cross-device comparisons of client timestamps are
  never computed. Per-device and per-mode dimensions are reported side by side.
- **D5 — Sample honesty.** Each metric reports `sample_count`; `insufficient_sample` flags when a
  metric has fewer than `MIN_METRIC_SAMPLES = 5` usable samples, and `late_event_ratio` is exposed
  so drift in data quality is visible. Missing components are listed by name; nothing is imputed.
- **D6 — Dimensions and ownership.** Insights are owner-scoped (same posture as reading and
  assessment); denials are audited. Dimensions: document, mode, device, and language when the
  document metadata carries one; difficulty is reported as absent when unknown. Cross-user
  comparison is absent by design.
- **D7 — Surface.** `GET /api/v1/insights/dictionary` (static, versioned), `GET
  /api/v1/documents/{id}/insights` (per-document aggregates), `GET /api/v1/insights/overview`
  (per-user roll-up across documents, by language and mode). No new persistence; wiring reuses the
  reading and assessment repositories.

## Consequences

- The insight layer can never disagree with history: it has no state of its own to drift.
- Cost grows with stored events per document; at this product stage that is acceptable, and the
  ADR names the escape hatch (materialize behind the same interface).
- The dictionary makes the token-vs-words and exploratory-proxy caveats contractual, not folklore.
