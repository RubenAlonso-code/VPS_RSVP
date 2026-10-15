# F4-02 — DOCX Ingestion with Archive Safety

Feature: uploading a valid DOCX produces the same canonical experience as TXT/Markdown/HTML —
headings, paragraphs, tables, stable spans — while ZIP bombs, traversal, symlinks, macros, and
adversarial XML are rejected safely with bounded worker resources.

Plan source: `PLAN_RSVP.md` Fase 2 (VS2), package F4-02. Prerequisites: F4-01 (done); SG-2 design:
ADR 0022.

## Allowed edit surfaces

- `apps/api/app/adapters/archive_safety.py` (new), `docx_extractor.py` (new), `routing_extractor.py`, `runtime.py`
- `apps/api/app/application/{ports,ingestion}.py`, `apps/api/app/domain/ingestion.py` (binary path, DOCX content type)
- `apps/api/tests/**` (fixtures, archive-safety suite, binary-path ingestion tests)
- `docs/decisions/0022-docx-ingestion-archive-safety.md`, this task doc

## Tasks

- [x] T-1 ADR 0022 (SG-2 design) — done before this doc.
- [x] T-2 Archive safety library: entry count, total/per-entry expanded bytes, compression ratio,
      nesting (no recursion), path traversal, symlinks, duplicate names, encrypted entries,
      member selection, wall-clock deadline; typed errors naming the offending entry.
- [x] T-3 Binary extractor path: `BinaryExtractor` protocol; DOCX content type in the closed set;
      `IngestionService` branches before the decode ladder and passes integrity-verified bytes.
- [x] T-4 `DocxExtractor`: archive-safety scan + hardened XML read of `word/document.xml`
      (no DOCTYPE, depth cap); text-layer derivation (D1); mapping per ADR 0022 D5; unsupported
      parts counted.
- [x] T-5 Security suite: zip bomb (ratio + total bytes), traversal names, symlink entry,
      duplicate entries, encrypted entry, DOCTYPE/billion-laughs, macro package, oversized
      member, deadline overrun — each an honest typed rejection; plus happy-path mapping tests
      (headings, lists, tables, hyperlinks, footnotes counted unsupported).
- [x] T-6 Gates: RED observed for the suite; full API suite; mypy; `make ci`.
- [x] T-7 Commit(s), native review, merge, push.

## Decisions

- ADR 0022 (this package): D1 original text layer for containers; D2 binary extractor path;
  D3 stdlib-only archive safety library shared with EPUB; D4 macros honestly rejected;
  D5 VS2 mapping with recorded degradations (no href, list markers not fabricated, footnotes
  unsupported-but-counted).

## Log

- L1 (2026-10-15): "Podemos continuar con el proyecto de RSVP" — standing authorization covers the
  per-package ODD cycle; F4-02 is the next package after F4-01 closed (APPROVED review, main 858c918).

## Evidence

- RED: `test_docx_ingestion.py` written against the contract first — collection failed at first
  run (archive-safety and DOCX modules absent), 10 failed against the partial implementation
  (missing text-layer mapping, no binary branch in the service), driven to 25 passed.
- Gates: API suite 550 passed / 43 skipped (25 new DOCX/archive tests); mypy clean (79 files);
  ruff clean; `make ci` green.
- Binary-path behavior preserved: text formats keep the decode ladder (fallback_latin1 pinned by
  `test_text_path_still_decodes_through_the_ladder`); DOCX reruns dedup
  (`test_docx_rerun_of_persisted_bytes_never_duplicates`); a declared charset is accepted but
  unused on the binary path.
- Commit: `457becd` (feature/f4-02-docx-ingestion-archive-safety).
- Review: native lineage `review-a4a448fca7e01e95` (tier medium, 1136 lines, 13 paths,
  base 858c918 → candidate `457becd`, committed-only; lenses risk + reliability, correction
  budget 200). Group capture of both materialize reviewers (2 model runs, host relay); outcome
  **APPROVED** with 5 informational findings, no blocking, no correction offered; authority
  burned (`consumed 43e209d4`).
- Informational findings (follow-up backlog, not re-review material):
  - `R1-deadline-read-loop` (SUGGESTION) `apps/api/app/adapters/archive_safety.py:75-87`
  - `R1-encrypted-open-runtime-error` (SUGGESTION) `apps/api/app/adapters/archive_safety.py:75-79`
  - `R3-001` (WARNING) `apps/api/app/adapters/docx_extractor.py:139-146`
  - `R3-002` (WARNING) `apps/api/app/adapters/archive_safety.py:67-84`
  - `R3-003` (SUGGESTION) `apps/api/app/adapters/docx_extractor.py:80-84`
- Merged fast-forward to main and pushed.

## Status

Complete: implemented, gated, reviewed (APPROVED, 5 informational findings recorded above),
acknowledged, merged to main, and pushed.
