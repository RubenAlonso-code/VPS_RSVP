# F4-04 — Text-PDF Extraction with Source Bounding Boxes

Feature: uploading a text PDF produces canonical nodes with page/bounding-box evidence, visible
quality (OCR-candidate pages flagged), and the same span discipline as every other format — while
encrypted, oversized, and adversarial PDFs are rejected honestly.

Plan source: `PLAN_RSVP.md` Fase 2 (VS2), package F4-04. Prerequisites: F4-01..F4-03 (done);
design: ADR 0024.

## Allowed edit surfaces

- `apps/api/app/adapters/pdf_extractor.py` (new), `routing_extractor.py`
- `apps/api/app/domain/{ingestion,canonical,pipeline}.py` (media type, SourceBbox, report fields)
- `apps/api/requirements.txt` (pdfminer.six pin)
- `apps/api/tests/**` (PDF suite, hand-built fixtures)
- `docs/decisions/0024-text-pdf-extraction-bounding-boxes.md`, this task doc

## Tasks

- [x] T-1 ADR 0024 (design) — done before this doc.
- [x] T-2 Domain: `PDF_CONTENT_TYPE` in the binary set; `SourceBbox` value model (optional on
      nodes); `PipelineReport.page_count` / `ocr_candidate_pages` additive fields threaded through
      the shared block path.
- [x] T-3 `PdfExtractor`: pdfminer layout walk (fixed LAParams), per-page text layer, furniture
      detection, heading heuristic, bbox evidence per node, encrypted/oversized rejection,
      deadline + page/char caps.
- [x] T-4 Suite: hand-built deterministic PDF fixtures (single/multi page, heading sizes,
      furniture, empty page, encrypted, not-a-pdf, page cap), bbox plausibility, layer tiling,
      determinism, binary-path dedup.
- [x] T-5 Gates: RED observed; full API suite; mypy; ruff; `make ci`.
- [x] T-6 Commit(s), native review, merge, push.

## Decisions

- ADR 0024 (this package): additive `SourceBbox` (no schema break); pdfminer.six fixed LAParams;
  heading heuristic ≥ 1.15× median size; furniture skipped and counted; quality flags
  (`ocr_candidate_pages`) as the F4-05 input; encrypted PDFs rejected; page/char/deadline caps.

## Log

- L1 (2026-10-17): "Haz los tres paquetes de la Fase 2: f4-04, f4-05 y f4-06" — standing
  authorization reaffirmed; F4-04 is the next package after F4-03 closed (APPROVED review,
  main 60f5466).
- L2 (2026-10-17): RED observed (ModuleNotFoundError: app.adapters.pdf_extractor). Implementation
  completed: textbox-grouped layout walk, per-page layer, furniture, heading heuristic, bbox
  evidence, caps. One implementation bug found by the suite and fixed: a single-line page counted
  its only line twice in furniture detection (top == bottom), dropping monoline pages entirely.
- L3 (2026-10-17): Gates green — 590 passed / 43 skipped, ruff clean, mypy 81 files clean,
  `make ci` passed. Canonical fixtures regenerated via scripts/generate_canonical_fixtures.py;
  TS mirror `canonical.d.ts` updated by hand (SourceBbox + optional source_bbox on
  CanonicalNodeCommon); the three refusal tests moved from application/pdf to application/zip.
- L4 (2026-10-17): Native review `review-7c97fce10d5eafdb` (medium tier, readability + reliability
  lenses): two CRITICAL findings (R2/R3 routing-limits-dropped) — the PDF route dropped the
  configured PdfLimits. Bounded correction committed (`97bbc07`): BinaryRoutingExtractor gains its
  own `pdf_limits` argument, RED test first. Correction plan (12 lines) captured, targeted
  validator passed both checks (original criteria + no regression), APPROVED, authority burned.
  Requires the 4.1.1 native binary: the 4.0.0 binary cannot parse rctx2 contexts that carry the
  `lens_selection_reason` field (upgrade via install-gentle-ai.mjs + PATH symlink + sync).
