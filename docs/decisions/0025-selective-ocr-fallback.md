# ADR 0025: Selective OCR fallback for PDF ingestion

- **Status:** Accepted (package F4-05)
- **Date:** 2026-10-17
- **Deciders:** RSVP Phase 2 (VS2)
- **Prerequisites:** ADR 0024 (text-PDF extraction, `ocr_candidate_pages`)

## Context

F4-04 gives every PDF a quality report: `page_count` plus `ocr_candidate_pages` — pages with no
extractable text or above the unmapped-glyph (`(cid:…)`) ratio floor. Those pages are honest gaps:
image-only scans and broken encodings must not be silently accepted, but they also must not fail
ingestion when the rest of the document is usable. The plan (F4-05) requires an OCR port, a local
Tesseract adapter, budgets, and a merge with native extraction. The host has `pdftoppm` but no
`tesseract` binary; `settings.ocr_enabled` already exists (default `False`) and the Celery worker
already names OCR as a routed resource class.

## Decisions

### D1 — OCR is strictly opt-in and optional by construction

`settings.ocr_enabled` (default `False`) is the only switch. The runtime wires an `OcrEngine` into
`PdfExtractor` only when the switch is on; with no engine the extractor behaves exactly as F4-04
shipped it (same report, same blocks). Nothing in the ingestion path requires OCR to succeed: OCR
is an additive second pass, never a gate.

### D2 — Port `OcrEngine`, one process per page, honest failures

`adapters/ocr_engine.py` defines the protocol:

- `OcrPageResult(text: str, confidence: float)` — recognized text plus the provider's mean
  confidence in `[0.0, 1.0]`.
- `OcrEngine.recognize_page(page_image: bytes, language: str) -> OcrPageResult`.

Typed failures, all counted per page, never raised past the orchestrator: `OcrEngineUnavailable`
(binary missing), `OcrTimeout`, `OcrPolicyDenied` (a managed adapter's consent/policy refusal),
`OcrFailed` (non-zero exit). The port is the future seam for a managed-adapter contract; VS2 ships
only the local adapter and the policy-denial behavior, no managed provider.

### D3 — Local adapter: `pdftoppm` rasterizer + `tesseract` CLI

`TesseractCliOcrEngine` composes a `PdfRasterizer` (`pdftoppm -r 200 -png -f/-l`, subprocess with
its own wall-clock budget) and the `tesseract` CLI (`stdout`, `-l <language>`, TSV output parsed
for mean confidence). Each page is one subprocess pair; page images are ephemeral temp files,
deleted after recognition, never persisted — "stored privately" reduces to *not stored at all*.
The engine checks binary availability at call time and raises `OcrEngineUnavailable` honestly when
`tesseract` is absent, so a deployment without the binary degrades visibly instead of pretending.

### D4 — Selection: candidates only, budgeted, native text never reprocessed

The orchestrator processes exactly `report.ocr_candidate_pages`, in page order, under:

- `settings.ocr_page_budget` (default 16 pages per document),
- `settings.ocr_deadline_seconds` (default 60 s wall clock for the whole OCR pass),
- `settings.ocr_language` (default `"eng"`).

A page with native text is never sent to the engine. Candidates beyond the budget or the deadline
are counted (`ocr_skipped_pages`), not silently dropped.

### D5 — Merge rules

- Page with **no native text**: OCR blocks are **added** — one `kind="paragraph"` block per page
  carrying the engine's text, with a page-level `source_bbox` (full page box), participating in
  the per-page text layer like any other block (ADR 0022 D1 / ADR 0024 D4 tiling holds).
- Page with **degraded native text** (cid ratio above the floor): OCR blocks **replace** the
  native blocks of that page — `(cid:…)` glyph soup is not content worth keeping alongside its
  corrected reading.
- **Floor calibration** (recorded with the constant, `_CID_RATIO_FLOOR = 0.5`): the fraction is
  cid markers over cid markers plus usable characters. A page of pure garbage scores ~1.0 and one
  stray glyph inside good text ~0.08, so 0.5 separates "page reads as garbage" from "one odd
  glyph"; a marker-over-length ratio is unreachable (all-garbage text stays near 1/9 per
  character).
- Report gains `ocr_used_pages`, `ocr_failed_pages`, `ocr_skipped_pages`,
  `ocr_min_confidence: float | None` (additive fields; F4-06 builds states on top).

### D6 — Failure semantics: usable core wins, gaps stay visible

Engine failures never fail ingestion. A page the engine could not read simply keeps its F4-04
state (absent blocks, still listed in `ocr_candidate_pages` and now also in `ocr_failed_pages`),
so the document remains readable with visible gaps — the plan's `partial`-when-core-usable
outcome. F4-06 turns these signals into user-visible quality states.

### D7 — Queue isolation is deployment-level

VS2 keeps OCR synchronous in the extraction path, isolated by process boundary (one subprocess
pair per page, each under its own timeout). The Celery OCR resource class named in `worker.py`
remains the deployment-level isolation point (compose worker split); wiring a dedicated queue is
an infrastructure task, not an adapter concern, and is recorded as follow-up.

## Consequences

- Image-only PDFs become readable when OCR is enabled and tesseract is installed; both switches
  off (or binary missing) leave F4-04 behavior byte-identical, pinned by tests.
- Confidence is preserved per document (`ocr_min_confidence`) and per page selection is auditable
  through the three report tuples.
- Managed OCR (cloud providers) stays out of scope; the port and `OcrPolicyDenied` are the only
  reserved seams, and transferring content across deployment boundaries still requires explicit
  policy/consent before any transfer happens (plan risk note).
- New settings: `ocr_language`, `ocr_page_budget`, `ocr_deadline_seconds` (additive).
