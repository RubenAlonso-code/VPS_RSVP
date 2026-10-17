# ADR 0024 — Text-PDF Extraction with Source Bounding Boxes (SG-2 + SG-3)

Date: 2026-10-17
Status: Accepted
Scope: F4-04 (Phase 2 / VS2), prerequisite for F4-05 (OCR consumes this package's quality flags).
Extends ADR 0021 (format routing) and ADR 0022 (binary path, archive safety discipline).

## Context

PDF is the third binary format and the first **lossy** one: extraction is probabilistic (fonts,
encodings, layout), so the plan requires page/bounding-box evidence per span, visible uncertainty,
and quality scoring that feeds F4-05's OCR selection. The canonical model deliberately reserved
page locators "for later packages without a schema break" (`canonical.py`, F2-01).

## Decisions

### D1 — PDF joins the closed binary set

`application/pdf` joins `BINARY_INGESTIBLE_CONTENT_TYPES`; the ADR 0022 D2 binary path is reused
unchanged (integrity-verified bytes to a routed binary extractor, no decode ladder).

### D2 — pdfminer.six, fixed layout parameters

`pdfminer.six==20260107`: pure Python, no external binaries for text extraction, and its layout
analysis (LAParams, fixed values for determinism) yields text boxes in reading order with
per-character coordinates. No network, ever.

### D3 — Bounding-box evidence is additive, optional, node-level

New `SourceBbox` value model (`page` 1-based, `x0..y1` in PDF user space with y-up, `page_width`/
`page_height` for normalization) attached to nodes as an **optional** field defaulting to `None`.
Non-PDF formats leave it unset; stored older documents load unchanged; the JSON schema grows
additively with no version bump. Tokens keep byte spans into the text layer — playback needs no
coordinates. A paragraph never spans pages: each page yields its own nodes.

### D4 — Text layer per ADR 0022 D1, page by page

The PDF's canonical original is the deterministic text layer: per page, text boxes in layout
reading order, block texts joined with single newline separators (the tiling discipline the DOCX
and EPUB adapters already pin). Spans index the layer exactly.

### D5 — Headings are a visible heuristic, not a claim

A line renders as a heading when its dominant font size is ≥ 1.15× the document's median body
size and the line is short. PDF semantics are probabilistic; the heuristic is recorded in the
docstring and the quality report exists precisely because this can be wrong. Smaller-font lines
(likely footnotes) merge into their paragraphs — recorded VS2 limitation.

### D6 — Furniture is detected, never guessed away

A short line whose text repeats verbatim at the top or bottom text position on ≥ 2 pages is
furniture (headers/footers): skipped and counted in the report. Everything else is kept — the
cost of a false positive (dropping real content) outweighs keeping a header.

### D7 — Quality report feeds OCR selection

`PipelineReport` gains additive fields `page_count` and `ocr_candidate_pages`: pages with no
extractable text, or above the unmapped-glyph (`(cid:…)`) threshold, are named there — visible,
never silently accepted, and exactly the input F4-05 consumes. Encrypted PDFs are an honest
rejection. Resource bounds match the archive-safety discipline: page cap, extracted-character
cap, wall-clock deadline.

## Consequences

- The binary path and text-layer discipline hold across all four VS2 formats.
- F4-05 receives its page-selection input without new plumbing.
- The web/content API needs no changes: nodes carry the extra evidence, consumers that ignore it
  are unaffected.
