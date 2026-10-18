# ADR 0026: Ingestion quality states, source preview, and versioned correction

- **Status:** Accepted (package F4-06)
- **Date:** 2026-10-17
- **Deciders:** RSVP Phase 2 (VS2)
- **Prerequisites:** ADR 0022/0024/0025 (container formats, paged evidence, selective OCR); F2-03 (versioning), F2-04 (reading manifests)

## Context

The plan's F4-06 closes VS2: make extraction confidence, unsupported content, and safe
retry/correction understandable. The pipeline already produces every raw signal —
`unsupported_parts` (ADR 0022 D5), `page_count`/`ocr_candidate_pages` (ADR 0024 D7), and the OCR
accounting `ocr_used/failed/skipped_pages`/`ocr_min_confidence` (ADR 0025 D5) — but nothing turns
them into a user-visible state, nothing exposes the original text behind a span, and there is no
correction path. Canonical versions (F2-03) are immutable and contiguous per document; reading
sessions and events pin `version_id`s (F2-04), so a new version never disturbs an old session.

## Decisions

### D1 — One derived quality state per document version

`app/domain/quality.py` defines `DocumentQuality(state, reasons)` with states `ok`, `partial`,
`degraded`, and the pure function `derive_quality(report) -> DocumentQuality`:

- `degraded` when `ocr_failed_pages` is non-empty — pages the OCR pass could not read stay empty;
  the document has known content gaps.
- `partial` when (not degraded and) any of: `ocr_candidate_pages` non-empty (unresolved candidate
  pages — engine off or budget exhausted), `ocr_used_pages` non-empty (OCR-synthesized text is
  usable but not native), `unsupported_parts` non-empty (counted, un-ingested parts).
- `ok` otherwise.

Reasons are a stable enumerated tuple (`ocr_pages_failed`, `ocr_pages_unresolved`,
`ocr_pages_synthesized`, `ocr_pages_skipped`, `unsupported_parts_present`) so clients can render
specifics without parsing prose. Deterministic, total, pinned by tests.

### D2 — Quality persists on the canonical version row

Migration 0009 adds two nullable columns to `document_versions` (`quality_state`, `quality_reasons`
as a JSON array). `CanonicalVersionRecord` gains additive fields (`quality_state: str | None`,
`quality_reasons: tuple[str, ...] = ()`); legacy rows read back as `None`/empty — an honest
"unknown", never a synthesized state. The ingestion save path derives the quality from the
extraction report and persists it with the version. Version summaries expose the state so clients
can render uncertainty without fetching content.

### D3 — Source preview through the content service

`ContentService` gains an authorized preview: given a document, a `version_id`, and a node
`stable_id`, it loads the version, locates the node, fetches the immutable original from object
storage, and slices the node's span. The response carries the preview text, the span, and the
node's `source_bbox` when present. The preview is read-only, audit-logged like every other content
read, and never mutates anything.

### D4 — Language correction is an idempotent job that creates a new version

`JobType.CORRECT_DOCUMENT` arrives as a new member plus the 0009 CHECK-constraint migration, in the
documented open-vocabulary pattern. `CorrectionService.request_language_correction` creates an
idempotent job keyed by `(document, target language)`; its in-process executor reuses the ingestion
extraction machinery with `PipelineConfig.language_override` set, decodes the same stored original
bytes, and persists the result as the next contiguous version. The deterministic dedup check means
a correction that would produce byte-identical content confirms the existing version instead of
duplicating it.

- Correction **never mutates** an existing version; it only appends.
- "Remap positions where possible" is satisfied by design, not by remapping: reading positions are
  already scoped to `version_id` (F2-04), so old sessions keep reading the old version and new
  sessions read the new one. Unresolved mappings are therefore impossible, not silently healed.
- Worker-queue isolation for the correction executor is deployment-level (same posture as
  ADR 0025 D7); VS2 ships the in-process executor and the job record for audit and idempotency.

### D5 — The format matrix is a regression suite, not a fixture farm

`tests/test_format_matrix.py` runs the full extraction path for every supported format (plain
text, Markdown, HTML, DOCX, EPUB, text-PDF) and pins, per format: extraction determinism
(byte-identical reruns), the derived quality state, and — through the SQL canonical repository on
an in-memory engine — that the quality state persists with the version and that a language
correction appends a version without disturbing the old one. This is the golden matrix the plan
asks for: cheap, exhaustive over formats, and asserting behavior rather than snapshots.

## Consequences

- Users can see, per version, whether content is complete (`ok`), partly synthesized or counted
  around (`partial`), or known to have gaps (`degraded`) — and inspect the original text behind
  any node.
- Corrections are safe by construction: versioning makes every correction reversible and every
  old reference reproducible.
- The quality signal is derived at ingestion time; recomputing it for a legacy version requires
  re-ingestion (honest unknown until then).
