# F4-03 — EPUB Ingestion with Spine and Navigation

Feature: uploading a valid EPUB produces the same canonical experience as DOCX — chapters in
spine order, headings, paragraphs, stable spans — while hostile containers (zip bombs, traversal,
encryption/DRM) are rejected safely and broken chapters become safe partial states, never silent
drops.

Plan source: `PLAN_RSVP.md` Fase 2 (VS2), package F4-03. Prerequisites: F4-02 (done). Design:
ADR 0023.

## Allowed edit surfaces

- `apps/api/app/adapters/epub_extractor.py` (new), `routing_extractor.py`
- `apps/api/app/domain/ingestion.py` (EPUB media type in the closed binary set)
- `apps/api/tests/**` (EPUB suite, fixtures)
- `docs/decisions/0023-epub-ingestion.md`, this task doc

## Tasks

- [x] T-1 ADR 0023 (SG-2/EPUB design) — done before this doc.
- [x] T-2 Suite RED: `test_epub_ingestion.py` written against the contract first, observed RED
      (collection error: `app.adapters.epub_extractor` absent; then 11 failures against the
      partial wiring, driven to 26 passed).
- [x] T-3 Domain: `EPUB_CONTENT_TYPE` joins the closed binary set; router route.
- [x] T-4 `EpubExtractor`: archive safety, container.xml/OPF/spine hardened XML walk, chapter
      text layer per ADR 0023 D4, partial states per D5, DRM rejection per D6.
- [x] T-5 Gates: full API suite green (576 passed / 43 skipped), mypy clean (80 files), ruff
      clean, `make ci` green.
- [x] T-6 Commit(s), native review, merge, push.

## Decisions

- ADR 0023 (this package): D1 media type joins the closed binary set (no new plumbing);
  D2 shared archive-safety library reused; D3 spine order authoritative, navigation never
  reorders; D4 single global text layer, per-chapter hardened XML walk, established VS2
  degradations; D5 broken items are counted partial states; D6 DRM is an honest rejection;
  D7 href resolution containment-safe by construction.

## Log

- L1 (2026-10-15): "Continua el proyecto de RSVP" — standing authorization covers the
  per-package ODD cycle; F4-03 is the next package after F4-02 closed (APPROVED review,
  main `6fd2287`). ADR 0023 and this doc written before the first source change.

## Evidence

- RED: `test_epub_ingestion.py` written first — collection failed (`app.adapters.epub_extractor`
  absent), then 11 failed against the partial implementation, driven to 26 passed.
- Gates: API suite 576 passed / 43 skipped (26 new EPUB tests); mypy clean (80 files); ruff clean
  (imports sorted, RUF043 raw-string pattern); `make ci` green.
- Contract pinned: spine order authoritative over manifest order; broken chapters, missing spine
  items, missing hrefs, non-XHTML chapters, remote hrefs, and traversal-shaped hrefs are counted
  partial states (`unsupported_parts`) while zip bombs, DRM (`META-INF/encryption.xml`), missing
  container.xml/rootfile/package document, and not-a-zip are whole rejections; named entities
  (`&nbsp;`, `&eacute;`) resolve instead of breaking chapters; script/style text never stored;
  spans tile the text layer with single-byte newline separators (verified by byte-slice equality);
  multibyte/RTL content preserved; binary service path dedup and declared-charset behavior match
  the DOCX path.
- Gates independently re-verified by the orchestrating session before review: API suite 576
  passed / 43 skipped; ruff clean; mypy clean (80 files); `make ci` green.
- Commit: `50ba4b6` (feature/f4-03-epub-ingestion, inherited complete from a prior session that
  had stopped before the review; orchestrating session verified gates and ran the review).
- Review: native lineage `review-6eaae2ea47cfe50a` (tier medium, 1044 lines, 6 paths, base
  6fd2287 → candidate `50ba4b6`, committed-only; lenses risk + reliability, correction budget
  200). Group capture of both materialize reviewers (2 model runs, host relay); outcome
  **APPROVED** with 3 informational findings, no blocking, no correction offered; authority
  burned (`consumed a02d4a04`).
- Informational findings (follow-up backlog, not re-review material):
  - `R3-001` (WARNING) `apps/api/app/adapters/epub_extractor.py:326-332`
  - `R3-002` (SUGGESTION) `apps/api/app/adapters/epub_extractor.py:236-242`
  - `R3-003` (SUGGESTION) `apps/api/tests/test_epub_ingestion.py:44-52`
- Merged fast-forward to main and pushed.

## Status

Complete: implemented, gated, reviewed (APPROVED, 3 informational findings recorded above),
acknowledged, merged to main, and pushed.
