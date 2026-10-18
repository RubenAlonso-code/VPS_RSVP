# F4-06 — Quality states, source preview, versioned correction (ADR 0026)

The pipeline's raw quality signals (unsupported parts, OCR candidates, OCR accounting) become a
user-visible per-version state; any node's original text becomes inspectable through a preview;
and a language correction appends a new canonical version through an idempotent job — never
mutating an existing one, never disturbing old sessions. A format-matrix regression suite pins the
whole surface across all six supported formats.

Spec: `docs/decisions/0026-quality-preview-versioned-correction.md` (D1 quality model + reasons,
D2 persistence per version with honest legacy unknown, D3 source preview, D4 correction as
idempotent job appending a version, D5 format matrix).

## Specs

- S1 Quality model (plan: "Define quality dimensions and states"): `derive_quality(report)` is a
  deterministic pure function — `degraded` iff `ocr_failed_pages` non-empty; else `partial` iff
  `ocr_candidate_pages`, `ocr_used_pages`, or `unsupported_parts` non-empty; else `ok`; reasons
  from the stable enumerated set.
- S2 Persistence (plan: "Users can identify partial/uncertain content"): the quality state is
  derived at ingestion and persisted with the version (migration 0009, nullable columns); legacy
  versions read back as unknown (`None`/empty), never a synthesized state; summaries expose it.
- S3 Source preview (plan: "expose source preview"): given document + `version_id` + node
  `stable_id`, the content service returns the original slice for the node's span, read-only and
  audit-logged; unknown stable_id is refused.
- S4 Correction (plan: "permit language/reading-order correction; regenerate derived tokens with
  versioning"): `JobType.CORRECT_DOCUMENT` (migration 0009 CHECK) + idempotent
  `(document, language)` request; the executor reuses the ingestion extraction with
  `language_override` and appends the next contiguous version; byte-identical results confirm the
  existing version instead of duplicating.
- S5 Reproducible references (plan: "correction never mutates an immutable version in place; old
  sessions retain reproducible references"): after a correction the old version is unchanged,
  still readable, and existing session events stay valid — positions are version-scoped by design.
- S6 Format matrix (plan: "format matrix regression suite"): for each of txt/md/html/docx/epub/
  pdf, extraction is deterministic, the derived quality state is pinned, and quality persists with
  the version through the SQL canonical repository.

## Tasks

- [x] T-1 ADR 0026 (design) — done before this doc.
- [x] T-2 Domain: `app/domain/quality.py` (`QualityState`, `DocumentQuality`, `derive_quality`);
      additive `quality_state`/`quality_reasons` on `CanonicalVersionRecord`,
      `CanonicalVersionSummary`, and `ContentManifest` (legacy rows read back unknown).
- [x] T-3 Persistence: migration 0009 (nullable quality columns + `correct_document` job type
      CHECK); SQL canonical repo save/read threading incl. `get_version_by_id`; in-memory fakes
      updated; container test pins quality round-trip + legacy unknown.
- [x] T-4 Ingestion threading: `derive_quality(result.report)` at both save sites; the reason set
      is exclusive by construction (`ocr_pages_unresolved` = candidates minus used/failed/skipped).
- [x] T-5 Content preview: `ContentService.preview_node` (version pinned by row id, span-sliced,
      audit-logged) + `GET /api/v1/documents/{id}/nodes/{stable_id}/preview`; runtime wiring passes
      references/storage to `build_content_service` (same S3/in-memory switch as ingestion).
- [x] T-6 Correction: `CorrectionService.request_language_correction` (idempotent
      `correct_document:{document}:{language}` job) + `IngestionService.run_language_correction`
      (re-extracts with `PipelineConfig.language_override`, appends N+1, byte-identical confirms)
      + worker dispatch + `POST /api/v1/documents/{id}/correction`.
- [x] T-7 Suites RED first (collection errors observed), then GREEN: 15 tests in
      `test_quality_workflow.py` + `test_format_matrix.py`; transport tests in
      `test_content_api.py` / `test_documents_api.py`; container quality test.
- [x] T-8 Gates: 623 passed/44 skipped; ruff clean; mypy 85 files clean; `make ci` green.
      Commit, native review, merge, push recorded in Log below.

## Decisions

- ADR 0026 (this package): derived per-version quality (D1), persisted additively with legacy
  unknown (D2), read-only preview (D3), correction as idempotent append-only job with
  version-scoped positions (D4), matrix-as-suite (D5).

## Log

- L1 (2026-10-17): "Haz los tres paquetes de la Fase 2: f4-04, f4-05 y f4-06" — standing
  authorization reaffirmed; F4-06 follows F4-05 (closed APPROVED at main a30b409).
- L2 (2026-10-17): RED observed as collection errors; first run of the implementation: 11/15
  green, 4 contract mismatches fixed against the RED spec (exclusive reason sets, `SourceSpan`
  spans, `job_id` field, fixture name `EMPTY_PAGE_PDF`).
- L3 (2026-10-17): `build_docx` did not exist — the matrix builds its partial DOCX from the
  F4-02 fixtures (`_docx` + `footnotes.xml` extra part). The preview fixture keeps the pipeline
  invariant `original_text == original[span]` (spans wrap the text exactly).
- L4 (2026-10-17): gates: 623 passed/44 skipped, ruff clean, mypy 85 files clean, `make ci` green.
- L5 (2026-10-17): native review `review-82a8cd58cf972039` (tier medium, 3 lenses
  risk/readability/reliability, 26 files, +1283 lines) **APPROVED** with zero blocking findings;
  4 informational follow-ups: R1-preview-memory (preview loads the whole original per request),
  R1-preview-digest (preview does not re-verify the stored digest), R2-correction-tail-duplication
  (persistence tail duplicated from run_ingestion), R3-language-registry-gap (shape-valid but
  unsupported language tags fail as a job attempt, not a 422). Authority burned
  (consumed_revision sha256:a6e93e3f...); merge --ff-only + push -> main = origin/main = 9235a34.
