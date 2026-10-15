# F4-01 — Markdown and Sanitized-HTML Ingestion

Feature: the same VS1 experience works for Markdown and sanitized HTML — semantic blocks preserved,
active content impossible, spans stable.

Plan source: `PLAN_RSVP.md` Fase 2 (VS2), package F4-01. Prerequisites: F2-01..F2-04 (done); SG-4
design: ADR 0021.

## Allowed edit surfaces

- `apps/api/app/adapters/{markdown_extractor,html_extractor,routing_extractor}.py` (new), `txt_extractor.py`, `runtime.py`
- `apps/api/app/application/{ports,ingestion}.py`, `apps/api/app/domain/{ingestion,pipeline}.py` (content-type gate, shared block builder)
- `apps/api/requirements.txt` (markdown-it-py, nh3 pins)
- `apps/web/next.config.mjs` (CSP header), `apps/web/lib/csp.test.ts` (new)
- `apps/api/tests/**` (fixtures, golden, security suite)
- `docs/decisions/0021-markdown-html-ingestion.md`, task doc

## Tasks

- [x] T-1 ADR 0021 + pinned dependencies (`markdown-it-py==4.2.0`, `nh3==0.3.7`).
- [x] T-2 Port evolution: `extract(text, content_type)` (default keeps implementors);
      `assert_ingestible_content_type` over the closed set; `RoutingExtractor` refusing unknown
      types; the ingestion service passes the upload's declared type through.
- [x] T-3 `MarkdownExtractor`: markdown-it-py (`html: false`, GFM tables), line-map → byte spans;
      headings, paragraphs, lists, quotes, code blocks, tables; inline markup degrades to text;
      unsupported blocks counted, never dropped silently.
- [x] T-4 `HtmlExtractor`: nh3 allowlist sanitizer + stdlib HTMLParser over the original for spans;
      script/style subtrees never stored; per-character provenance to the original bytes; tables
      and links (as text) preserved.
- [x] T-5 Security suite: stored-XSS (script bodies, event handlers, `javascript:` URLs), malformed
      fuzz (seeded random + malformed-tag cases) yield valid documents or honest errors.
- [x] T-6 Web CSP header (SG-4 render half) + structural test pinning the policy.
- [x] T-7 Gates: golden determinism (same bytes → same canonical JSON); API suite 525 passed/43
      skipped; mypy clean (77 files); web suite 51 passed; `make ci` green; container
      test-reading/test-ingestion OK; E2E 2 passed on the rebuilt stack.
- [x] T-8 Commit(s), native review, merge, push.

## Decisions

- ADR 0021 (this package): routing by declared media type; markdown-it-py with `html: false`;
  nh3 allowlist; front matter stays content; no network during ingestion; CSP on the web half.
- Tokens for every format come from the block's original slice (markdown) or the walker's
  per-character provenance (HTML): format markers are punctuation the tokenizer strips, so spans
  land exactly on the words — no alignment heuristics. `build_document_from_blocks` accepts
  prebuilt `paragraph_sources` for the HTML case (tags/attributes are never content, so
  original-slice tokenization would read them).
- The HTML walker tracks its own byte cursor (exact source width per construct) instead of the
  parser's character-based positions: exact for well-formed input, clamped-monotonic for malformed.
- Content-type gate fires at request time (honest denial early); run-time routing refuses unknown
  types with `InvalidValue` in one place.

## Evidence

- RED: `test_format_extraction.py` written against the contract first — 11 failed at first run
  (extractors absent/partial), driven to 19 passed; plus 2 new ingestion-path tests (markdown
  routes through the service; `application/pdf` denied at request time) that failed against the
  TXT-only gate.
- Commits: `dac9b9b` (feature/f4-01-markdown-html-ingestion) + `9cf4e8d` (review lineage doc).
- Review: native lineage `review-3f4a5b203cf41fe7` (tier medium, correction budget 200,
  base 44db413 → candidate tree of `dac9b9b`, 16 paths). Frozen mid-lifecycle in the prior
  session (facade relay wedge); resumed in this session after reinstalling the package-local
  native binary (`node scripts/install-gentle-ai.mjs`) and `gentle-ai sync --agent pi`
  (`managed_assets_outdated` stop). Single reliability-lens materialize reviewer run captured;
  outcome **APPROVED** with 5 informational findings, no blocking, no correction offered.
  Acknowledgement burned the authority (`consumed d0cff244`, `authority: burned`) via the exact
  provider-issued CLI continuation (the facade re-derived a fresh target because the docs commit
  `9cf4e8d` had moved the candidate tree after approval).
- Informational findings (follow-up backlog, not re-review material):
  - `R3-assert-in-production-router` (SUGGESTION) `apps/api/app/adapters/routing_extractor.py:48-49`
  - `R3-endtag-width-drift` (WARNING) `apps/api/app/adapters/html_extractor.py:216-219`
  - `R3-html-token-provenance-unproved` (WARNING) `apps/api/tests/test_format_extraction.py:99-113`
  - `R3-walker-vs-sanitizer-divergence` (WARNING) `apps/api/app/adapters/html_extractor.py:42-45`
  - `R3-weak-html-structure-assertion` (SUGGESTION) `apps/api/tests/test_format_extraction.py:103-106`
- Merged fast-forward to main and pushed.

## Status

Complete: implemented, gated, reviewed (APPROVED, 5 informational findings recorded above),
acknowledged, merged to main, and pushed.
