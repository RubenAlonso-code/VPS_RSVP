# ADR 0023: EPUB ingestion with spine order and archive safety

Status: accepted (2026-10-15)

## Context

F4-02 added the binary extractor path (ADR 0022 D2) and the shared archive-safety library
(ADR 0022 D3), explicitly designed to be reused by EPUB. F4-03 adds EPUB as the third
ingestible container format. The plan (`PLAN_RSVP.md` F4-03) requires: publication order
preserved, chapters and semantic content mapped, embedded HTML sanitized, internal links
resolved without any external fetch, and missing or broken items becoming safe partial
states rather than whole-document failures.

## Decisions

1. **`application/epub+zip` joins the closed binary set.** No new plumbing: the service
   branch that bypasses the decode ladder for DOCX (ADR 0022 D2) serves EPUB unchanged;
   `BinaryRoutingExtractor` gains one route.
2. **The container is verified by the shared archive-safety library** (ADR 0022 D3, reused
   verbatim): entry count, expanded totals, compression ratio, traversal-shaped entry names,
   symlinks, duplicates, encryption, deadline. A hostile container is rejected before any
   chapter is read.
3. **Package/spine parsing is a hardened XML walk** of `META-INF/container.xml` (the one
   fixed entry point) and the OPF package document it names: no DOCTYPE, no entities, depth
   capped. **Spine order is authoritative**; manifest order, navigation documents (NCX or
   EPUB 3 `nav`) and metadata never reorder content. Navigation documents are ingested as
   the content they are (or counted when not XHTML) — the canonical model has no TOC
   concept in VS2.
4. **Chapter text layer follows the ADR 0022 D1 discipline.** Each spine XHTML chapter is
   read by a hardened XML walk (XHTML is well-formed XML by the EPUB spec) that derives a
   **single global text layer** — chapters concatenated with newline separators — where
   every block's `byte_span` slices the layer exactly to its `original_text`. Mapping
   follows the established degradation rules (ADR 0021/0022 D5): `h1..h6` → headings with
   level, `p` → paragraph, `li` → flattened paragraph (markers never fabricated), table rows
   → cells joined `" · "`, hyperlinks → anchor text (the canonical model carries no href),
   `script`/`style`/`head` subtrees skipped. Markup is never stored, so no active content
   can survive; remote references are never fetched (no network during ingestion, ever).
5. **Broken items are safe partial states, not failures.** A chapter that is missing from
   the container, not well-formed XML, declares a DOCTYPE, or is not XHTML
   (`application/xhtml+xml`) is skipped and named in the report's `unsupported_parts` —
   counted, never silently dropped. Container-level hostility (zip bombs, traversal entry
   names, encryption) remains an honest whole-document rejection.
6. **DRM is an honest rejection.** An `META-INF/encryption.xml` present means encrypted
   content; DRM-protected EPUBs are refused (`archive rejected: DRM-protected content`),
   not partially decrypted. Out of scope unless separately authorized (plan risk note).
7. **Href resolution is containment-safe by construction.** Container entry names were
   already verified traversal-free by the archive-safety library, so a resolved href that
   does not exactly name a verified entry is simply a missing item (partial state). An href
   can never reach outside the container because no entry outside exists.

## Consequences

- One more closed-set domain change in `app/domain/ingestion.py` plus one routed adapter;
  the service layer is untouched.
- **Hardening exception (2026-10-29, CHECK section 2):** a DOCTYPE with **no internal
  subset** — `<!DOCTYPE html>`, or the EPUB 2 XHTML 1.1 PUBLIC declaration — cannot declare
  entities or a DTD, so `_hardened_iterparse` strips it and accepts the chapter. Any DOCTYPE
  whose declaration contains `[` (an internal subset, where entity declarations live) keeps
  the whole part rejected. Decision 3 and decision 5's "no DOCTYPE" / "declares a DOCTYPE"
  now mean "no entity-declaring DOCTYPE". No DTD is ever fetched, resolved, or parsed either
  way — the subset-free declaration is removed before the parser sees it.
- EPUB 2 chapters declared `text/html` (non-XML HTML 4) are counted unsupported, not
  parsed: the hardened walk is an XML walk by decision 4. Recorded VS2 limitation.
- The archive-safety library now serves two formats, as ADR 0022 D3 intended; its limits
  remain pinned by both formats' suites.
