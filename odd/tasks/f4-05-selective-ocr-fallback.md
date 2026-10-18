# F4-05 — Selective OCR fallback (ADR 0025)

PDF ingestion gains an optional, opt-in OCR second pass: pages reported by F4-04 as
`ocr_candidate_pages` (no native text or cid-glyph degraded) are rasterized and recognized by a
local Tesseract adapter under page/time budgets; results merge into the canonical document with
honest per-page accounting, and every failure mode degrades visibly instead of failing ingestion.
OCR off (the default) leaves F4-04 behavior byte-identical.

Spec: `docs/decisions/0025-selective-ocr-fallback.md` (D1 opt-in/optional, D2 `OcrEngine` port +
typed failures, D3 pdftoppm+tesseract local adapter, D4 candidate-only selection under budgets,
D5 merge rules add/replace, D6 usable-core failure semantics, D7 queue isolation is deployment).

## Specs

- S1 "OCR is optional; readable native pages are not reprocessed" (plan F4-05): with
  `ocr_enabled=False` or no engine wired, extraction output is byte-identical to F4-04 and the
  engine is never invoked; only `ocr_candidate_pages` are ever sent to the engine.
- S2 "failures yield partial when core content remains usable" (plan F4-05): engine failures
  (unavailable binary, timeout, policy denial, non-zero exit) never fail ingestion; the page keeps
  its F4-04 state and is counted in `ocr_failed_pages`.
- S3 Merge (ADR 0025 D5): empty pages gain OCR blocks in reading order with page-level
  `source_bbox`; cid-degraded pages have their native blocks replaced by OCR blocks; OCR text
  participates in the per-page text layer tiling (byte spans exact).
- S4 Budgets (ADR 0025 D4): candidates beyond `ocr_page_budget` or the OCR deadline are counted in
  `ocr_skipped_pages`, never silently dropped.
- S5 Report (ADR 0025 D5): `ocr_used_pages`, `ocr_failed_pages`, `ocr_skipped_pages`,
  `ocr_min_confidence` are additive report fields; confidence in `[0.0, 1.0]` is preserved.
- S6 Adapter honesty (ADR 0025 D3): with tesseract absent, `TesseractCliOcrEngine` raises
  `OcrEngineUnavailable` at call time; page images are ephemeral temp files, never persisted.

## Tasks

- [x] T-1 ADR 0025 (design) — done before this doc.
- [x] T-2 `adapters/ocr_engine.py`: `OcrPageResult`, `OcrEngine` protocol, typed failures
      (`OcrEngineUnavailable`, `OcrTimeout`, `OcrPolicyDenied`, `OcrFailed`).
- [x] T-3 `adapters/tesseract_ocr_engine.py`: `PdfRasterizer` (pdftoppm subprocess, budgeted) +
      `TesseractCliOcrEngine` (tesseract TSV → text + mean confidence, ephemeral temp files).
- [x] T-4 Orchestrator in `pdf_extractor.py`: candidate-only selection, budget/deadline, add/replace
      merge, report threading; settings additions (`ocr_language`, `ocr_page_budget`,
      `ocr_deadline_seconds`).
- [x] T-5 Suite `tests/test_ocr_ingestion.py`: off-by-default identity, unavailable/timeout/policy
      failures → counted not fatal, budget skip, add/replace merge, tiling + determinism,
      tesseract-absent honesty. RED observed first.
- [x] T-6 Gates: full API suite; mypy; ruff; `make ci`. Commit, native review, merge, push.

## Decisions

- ADR 0025 (this package): opt-in via `settings.ocr_enabled`; port + typed failures; local
  pdftoppm+tesseract adapter; candidate-only under budget; add/replace merge; failures count, never
  fail; managed OCR out of scope with `OcrPolicyDenied` reserved as the seam.

## Log

- L1 (2026-10-17): "Haz los tres paquetes de la Fase 2: f4-04, f4-05 y f4-06" — standing
  authorization reaffirmed; F4-05 follows F4-04 (closed APPROVED at main c19a27a).
- L2 (2026-10-17): RED observed (collection error: app.adapters.ocr_engine missing). During the
  cid-fixture work a calibration defect in F4-04's floor surfaced: a marker-over-length ratio caps
  near 1/9, so a pure-garbage page could never exceed the 0.15 floor. Recalibrated in this package
  to the garbage fraction (cid markers over markers + usable chars, floor 0.5) — pure garbage ~1.0,
  one stray glyph ~0.08. Documented in ADR 0025 and pinned by the cid replace-merge test.
- L3 (2026-10-17): Gates green — 604 passed / 43 skipped, ruff clean, mypy 83 files clean,
  `make ci` passed. The pdftoppm rasterizer is exercised for real (the host has it); the tesseract
  path is pinned by the missing-binary honesty test because the host has no tesseract binary.
- L4 (2026-10-17): Native review `review-b341410726b8029a` (HIGH tier — process_boundary: the
  adapter starts subprocesses; resilience + reliability lenses): APPROVED with no blocking finding
  and 10 informational ones (tesseract TSV parsing limits, soft deadline overrun between pages,
  untyped engine errors outside the OcrUnavailable family, confidence not gating merge, cid-floor
  calibration notes) — recorded as backlog, no re-review. Authority burned via the exact
  acknowledge-approved CLI envelope.
