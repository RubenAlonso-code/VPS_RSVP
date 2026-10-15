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
- [ ] T-6 Commit(s), native review, merge, push.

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
