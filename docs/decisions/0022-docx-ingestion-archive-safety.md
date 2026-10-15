# ADR 0022 — DOCX Ingestion with Archive Safety (SG-2)

Date: 2026-10-15
Status: Accepted
Scope: F4-02 (Phase 2 / VS2), prerequisite for F4-03 (EPUB reuses the archive controls).
Supersedes: nothing. Extends ADR 0021 (format routing) and ADR 0017 (safe ingestion).

## Context

F4-01 made ingestion format-routed for text media types. DOCX is the first **binary** format: the
upload bytes are a ZIP container, and the canonical model's spans are UTF-8 byte offsets into the
"immutable stored original". The current pipeline decodes every upload through the strict charset
ladder (`decode_original`) and hands text to `TextExtractor` — a ZIP passed through that ladder is
mojibake, not a document. SG-2 requires: entry, nesting, path, symlink, compression-ratio,
expanded-byte, CPU, and timeout limits; macros and external entities disabled.

## Decisions

### D1 — Original text layer for container formats

For container formats the canonical "original" is a **derived text layer**, deterministic from the
container bytes: the concatenation of the XML-unescaped character data of `word/document.xml`
`w:t` elements in document order, with newlines separating blocks. Every node span indexes this
layer and slicing the layer by a span reproduces `original_text` exactly — the canonical invariant
holds unchanged. The ZIP bytes remain in object storage as the source of truth for re-processing;
the layer is re-derivable deterministically, so any view stays auditable against the container.
(Equivalent discipline for EPUB/PDF in F4-03/F4-04.)

### D2 — Binary extractor path

New `BinaryExtractor` protocol: `extract(data: bytes, content_type: str) -> PipelineResult`.
`INGESTIBLE_CONTENT_TYPES` gains
`application/vnd.openxmlformats-officedocument.wordprocessingml.document` (`DOCX_CONTENT_TYPE`).
`IngestionService` branches before the decode ladder: declared binary types skip charset decoding
entirely and hand the **integrity-verified raw bytes** to the binary extractor. The declared
charset is accepted but unused for binary types (documented; dedup keys still carry it, so a
charset correction re-enqueues, which is harmless — same bytes, same layer, dedup at persist).
Text formats keep the existing path untouched.

### D3 — Archive safety library (shared, stdlib-only)

New module `apps/api/app/adapters/archive_safety.py`, reusable by F4-03 (EPUB). Pure stdlib
(`zipfile`) — no `python-docx`, no `lxml` — so every limit is ours. Rules, each raising a typed
archive error with the offending entry name:

- **Entry count** cap (default 512) and **total expanded bytes** cap (default 64 MiB) — zip bomb.
- **Per-entry expanded cap** (default 32 MiB) and **compression ratio** cap (default 200:1) —
  ratio measured against the declared compressed size before reading.
- **Nesting**: archives inside entries are never recursed into (one level, no `zipfile-in-zipfile`
  extraction).
- **Path traversal**: names with `..` segments, absolute paths, or backslash separators rejected.
- **Symlinks**: entries with symlink mode bits in `external_attr` rejected — never materialized.
- **Duplicates**: repeated entry names rejected (ambiguous container).
- **Encryption**: encrypted entries rejected (we cannot bound them).
- **Member selection**: only entries required by the format are read; everything else is verified
  by the caps above but never decompressed into memory.
- **CPU/timeout**: extraction runs under a wall-clock deadline (default 10s), checked between
  entries and inside member parsing.
- **XML hardening**: all XML parsing rejects a DOCTYPE declaration outright (billion-laughs and
  external-entity classes die at the front door; OOXML never uses DOCTYPE), enforces an element
  depth cap and per-member expanded size, and never resolves external references.

### D4 — Macros are an honest rejection

A DOCX whose package contains macro parts (`word/vbaProject.bin`, or a declared
`.docm`-style media type) is rejected with an `InvalidValue` naming the reason — macros are
never silently stripped, because silent stripping misrepresents what the user uploaded. External
entities are impossible by D3 (no DOCTYPE, no external resolution). There is no network access
during ingestion (ADR 0021 policy, unchanged).

### D5 — Content mapping (VS2 scope, mirrors ADR 0021 degradation rules)

- `w:p` → paragraph; `w:pStyle` `Heading1..6` → heading with level.
- Numbered/bulleted paragraphs (`w:numPr`) degrade to plain paragraph text (marker digits are not
  fabricated); recorded as a VS2 limitation.
- `w:tbl` → rows flattened, cells joined with `" · "` (same convention as Markdown tables).
- Hyperlinks → anchor text only (the canonical model carries no href — F4-01 limitation, unchanged).
- Headers, footers, footnotes, comments, and embedded objects are **unsupported blocks: counted in
  the report, never dropped silently, never ingested**.
- Tokens come from the block's text-layer slice via the shared `build_document_from_blocks`
  (D1); no alignment heuristics — the layer *is* the original.

## Consequences

- The ingestion service gains one branch and one new port; text behavior is byte-identical.
- F4-03 (EPUB) reuses `archive_safety.py` and D1's layer discipline.
- Content ranges and markdown export operate on the text layer for DOCX documents — the layer is
  the stored original for those views, which is the honest readable text.
- Rejection reasons (traversal, bomb, macro, encryption, timeout) are typed and surfaced as honest
  ingestion failures, visible in the processing gate.
