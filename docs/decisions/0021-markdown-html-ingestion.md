# ADR 0021 — Markdown and sanitized-HTML ingestion (package F4-01)

Date: 2026-10-14. Status: accepted. Phase 2 (VS2), package F4-01.

## Context

VS1 ingests exactly one format: `text/plain`, through `TxtExtractor` and the
`assert_txt_content_type` gate (ADR 0017). Phase 2 opens ingestion to Markdown and sanitized HTML
while keeping the F2-01 contract intact: byte spans into the immutable original, a closed node
vocabulary, deterministic normalization/tokenization, and dedup that treats the canonical JSON as
content.

## Decisions

1. **The extractor port carries the declared media type.** `TextExtractor.extract(text,
   content_type="text/plain")` — the default keeps every existing implementor valid. A new
   `RoutingExtractor` composes the format adapters and refuses an unsupported type with
   `InvalidValue`, in one place. The ingestion service passes the upload's declared content type
   through; the TXT gate becomes `assert_ingestible_content_type` over the closed set
   `{text/plain, text/markdown, text/html}` (parameters such as `; charset=` stripped first).

2. **Markdown: `markdown-it-py` (CommonMark), spans from line maps.** The parser is configured with
   `html: false` — raw HTML inside Markdown never becomes a node (its bytes stay reachable through
   spans, but its markup is not stored). Block tokens carry line maps; a line→byte-offset table over
   the original text turns them into byte spans. Tables, strikethrough and friends come from the
   GFM-like preset extensions. Inline markup degrades to its text (the canonical model has no
   inline-node vocabulary); a link contributes its anchor text, and the dropped `href` is a recorded
   VS2 limitation, not silent corruption.

3. **HTML: sanitize with `nh3`, parse the original for spans.** Two independent passes: `nh3`
   (Rust `ammonia` bindings) sanitizes with a strict allowlist — headings, `p`, lists, `blockquote`,
   `pre`/`code`, `table`/`tr`/`td`/`th`, `a` (http(s)/mailto/relative only), `em`/`strong`/`br`,
   `hr` — so `script`, `style`, event handlers, and `javascript:` URLs cannot survive into any text
   the pipeline stores. Separately, the stdlib `HTMLParser` walks the *original* document tracking
   (line, column) positions to build byte spans; `script`/`style` subtrees are skipped entirely
   (their text is never stored). We store extracted text, never markup: the render half of SG-4 is
   React's escaping plus the new CSP header (below), and the stored-XSS suite proves both halves.

4. **Front matter is content, not metadata.** A leading `---` YAML block is not special-cased in
   VS2; it flows through the markdown parser as ordinary markup the user sees. Metadata extraction
   is a future decision with a real schema, not a regex smuggled in now.

5. **No network, ever, during ingestion.** Neither parser fetches remote resources; images and
   remote references become honest `unsupported` notes where the node vocabulary cannot represent
   them. SG-4's "no uncontrolled remote fetch" holds by construction.

6. **Web render half: a CSP header.** Next.js emits
   `Content-Security-Policy: default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'`
   (Next.js requires inline scripts/styles for hydration; the policy still blocks external origins
   and framing). React's escaping plus no stored markup means stored XSS has no sink.

## Consequences

- Two pinned dependencies enter the API image: `markdown-it-py==4.2.0`, `nh3==0.3.7` (wheels, no
  compiler toolchain; `nh3` is Rust-built, audit-friendly).
- The content-type gate moves from "TXT only" to a closed set; an unknown type is a 422, never a
  guess.
- Link URLs and image sources are not in the canonical model yet — recorded limitation, revisited
  when a consumer needs them.
- The golden-fixture and adversarial suites (stored XSS, no-fetch, malformed fuzz) are the
  regression contract for every later format adapter (DOCX, EPUB, PDF).
