# 0016 — Deterministic normalization and tokenization policy

- Status: accepted
- Date: 2026-10-11
- Deciders: RSVP maintainers
- Related: [ADR 0015](0015-canonical-content-model.md), `docs/architecture/PLAN_RSVP.md` (F2-02, Phase 1B), `odd/tasks/f2-02-normalization-tokenization.md`

## Context

F2-01 fixed the canonical model: every node and token points at the immutable original through
UTF-8 byte spans, tokens hang off nodes by stable id and dense ordinal, and a document must prove
its own consistency on every construction. F2-02 is the shared stage that turns raw text into that
model. Three forces shaped it:

1. **The tokenizer runs on normalized text, but spans live in original byte space.** Whitespace
   collapses and line breaks are repaired, so offsets shift. Without a provenance map from every
   normalized character back to the original bytes, token spans could not satisfy F2-01's
   validation — and "every token maps to source" would quietly become "every token maps to a
   string we hope matches".
2. **Lossy transforms are unavoidable but must never be silent.** NFC composition merges code
   points, whitespace collapse destroys layout, dehyphenation deletes characters. The plan's
   acceptance criterion is "original text is retained when transformation is lossy" — retention
   through spans plus a counted, reviewable edit report.
3. **The pipeline must be replayable.** A rebuild (F2-03's retry path) may only re-run the exact
   pipeline that produced a document. Unversioned transform behavior would make "same pipeline" a
   social convention instead of a checkable fact.

## Decision

1. **Provenance is a first-class data structure, not a debugging aid.** `app/domain/normalization.py`
   rewrites a provenance buffer — output codepoints, each mapped to the input byte range it was
   produced from — through every transform. Invariants are enforced in the constructor
   (equal lengths, monotone non-overlapping ranges, bounds against the original length), so no
   caller can hold a corrupt buffer. Tokenization maps token bounds through this buffer into
   original byte space; edge punctuation stripped from display text stays covered by the node span.
2. **NFC is applied per composition segment, never to the whole string.** Whole-string NFC would
   make per-character mapping impossible. A segment is a starter plus its combining marks, or a
   Hangul jamo run; composition never crosses segment boundaries, so per-segment NFC equals
   whole-string NFC (pinned by a test battery that includes width-changing singletons like
   U+212B → U+00C5, decomposed accents, jamo, CJK, RTL, and emoji ZWJ sequences).
3. **Dehyphenation is conservative to the point of shyness.** `word-\ncontinuation` joins only
   when both seam characters are lowercase letters. Capitals, digits, or symbols at the seam leave
   the hyphen and line break untouched. A wrong join corrupts a word; an unjoined line break costs
   nothing.
4. **The word-equivalent policy is one rule: one token is one whitespace-delimited word.** URLs,
   emails, and grouped numbers (`1.000,50`, `3.5M`, `17:30`) stay whole because they contain no
   whitespace; hyphenated compounds keep their interior hyphen because only *edge* punctuation is
   stripped from display text. Long tokens are hard-split at the display bound (default 24) and the
   split is counted — the client decides presentation; the pipeline never invents hyphenation.
5. **Language detection is honestly weak.** Script coverage plus stopword profiles for
   {en, es, fr, de, pt, it} — nothing more. Kana and CJK ideographs form one script *family* for
   dominance (naturally mixed Japanese is not "mixed scripts"); a stopword-share tie between
   profiles yields `und`/`low`, never an alphabetical coin flip; a single script without a profile
   yields `und`/`medium`; mixed scripts and letterless text yield `und`/`low`. Detection fills a
   default only — F2-03 exposes the user-correction path, and a caller override always wins.
6. **Chunking is derived, never stored.** The canonical model keeps tokens only; chunk indexes are
   a pure function over an ordered token sequence with sentence-boundary preference (default size
   3, configurable). The pacing policy can evolve without a schema change or migration.
7. **Both contracts are versioned and enforced in the constructors.** `NORMALIZATION_CONFIG_VERSION`
   and `TOKENIZER_POLICY_VERSION` start at 1; a config declaring another version is refused at
   construction, and the pipeline report stamps both versions so a rebuild can prove it re-runs the
   same pipeline. Any behavior change in the transforms, profiles, or splitting rules is a version
   bump plus a decision record — never a silent diff.
8. **Structure comes from the text, and every byte stays reachable.** `build_document_from_text`
   yields `paragraph` nodes from blank-line-separated blocks and `page_break` nodes from form
   feeds; a block's span covers its full original range including stripped leading whitespace, so
   `original_text` stays verbatim. An oversized block (> `MAX_NODE_TEXT_LENGTH`) is refused with a
   domain error; the extractor (F2-03) owns the oversized-input decision.

## Consequences

- Token spans satisfy F2-01's validators by construction; the round-trip properties (node spans
  slice to `original_text`, tokens dense per node, tokens inside node spans) are pinned by tests
  over a fixed Unicode matrix, and determinism is pinned byte-for-byte.
- The edit report gives reviewers and future operators a machine-checkable account of every lossy
  transform applied to a document — provenance without schema changes.
- Detection quality is deliberately bounded; documents in languages outside the profile set carry
  `und` until a user corrects them. That is a stated limitation, not an oversight.
- What this decision does *not* cover: sentence-level semantics beyond conservative punctuation
  rules, script-specific tokenization (CJK word segmentation — one character per word under the
  whitespace rule), and any Markdown interpretation. Each is a future decision behind a version
  bump.
