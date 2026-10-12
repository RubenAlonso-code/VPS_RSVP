# F2-02 — Deterministic normalization and tokenization

Plan reference: `docs/architecture/PLAN_RSVP.md` (F2-02, Phase 1B). Branch:
`feature/f2-02-normalization-tokenization`, stacked on `main` at `13d8f35`.

**Objective:** Produce consistent normalized text, sentences, chunks, RSVP tokens, and source
mappings — a pure, versioned pipeline with no I/O.

**Status:** complete

## Scope correction (recorded 2026-10-11)

Decision 7 as originally written said token spans point into the node's *normalized* text. That
contradicts the F2-01 model already merged to `main` (ADR 0015, `CanonicalDocument` validators:
token spans are UTF-8 byte offsets into the immutable original, inside their node's span). The
model wins. The round-trip bar actually implemented and tested:

- slicing the original bytes by a node span reproduces that node's `original_text` (verbatim,
  including stripped leading whitespace — the block span covers it);
- token spans are original byte offsets inside their node's span; slicing the original by a token
  span yields the exact source bytes the token stands for (display text may differ only by stripped
  edge punctuation);
- tokens are dense from 0 per node, in document order, so `CanonicalDocument` validation passes.

The token→normalized-text correspondence holds by construction (tokens are cut from the normalized
text with a per-character provenance buffer), but the *offsets* are original byte space, and that
is what the tests pin. Documented in ADR 0016.

## Scope decisions

1. **Pure domain pipeline.** Two new domain modules (`app/domain/normalization.py`,
   `app/domain/tokenization.py`) plus one assembly entry point that returns a validated
   `CanonicalDocument` built from plain text. No imports from adapters, settings, or API layers;
   no clock, no storage, no randomness. The exact same input bytes always produce the exact same
   document (pinned by a determinism test).
2. **Versioned configuration.** `NORMALIZATION_CONFIG_VERSION` and `TOKENIZER_POLICY_VERSION`
   constants (both start at 1); the pipeline stamps a config fingerprint into its result report.
   Never silently apply an incompatible tokenizer: a document built by pipeline version N is only
   rebuilt by the same version (F2-03's retry path checks this; the functions carry the constant).
3. **Lossy transforms keep the original.** Normalized text replaces original text in nodes, but
   every node still carries `original_text` + byte `SourceSpan` into the immutable original, so
   nothing lossy is unprovenance-able. The result report lists the edit kinds applied (line-break
   repair, dehyphenation, whitespace collapse) with counts — provenance without schema changes.
4. **Conservative dehyphenation.** Join `word-\ncontinuation` only when the fragment pair forms a
   dictionary-independent plausible join: lowercase-lowercase fragment pair with no digits/symbols
   at the seam AND the joined form's both halves are non-empty. When unsure, keep the hyphen and
   the line break as-is (lossy-risk beats prettiness).
5. **Language detection is dependency-free and deterministic.** Script-coverage analysis (Latin/
   Cyrillic/CJK/Arabic/Hebrew/Greek ranges) + small stopword profiles for {en, es, fr, de, pt, it}
   → BCP-47 tag plus a three-tier confidence (`high`/`medium`/`low`); unknown scripts or mixed
   scripts under threshold → `und` with `low`. Never guesses beyond the profiles. F2-03 exposes a
   user-correction path; detection here only fills the default.
6. **Word-equivalent policy (TOKENIZER_POLICY_VERSION 1).** One token = one whitespace-delimited
   word after normalization; URLs/emails stay single tokens (no splitting on internal punctuation);
   numbers with separators (`1.000,50`, `3.5M`, `17:30`) stay single tokens; hyphenated compounds
   keep the hyphen inside one token; RSVP chunking groups tokens into fixed-size chunks (default 3,
   configurable in the versioned config) with sentence-boundary preference. Long-token policy:
   tokens over the RSVP display bound get a hard split record in the report (the client, not the
   pipeline, decides how to show fragments).
7. **Round-trip contract is the acceptance bar.** Every token maps to (node stable id, ordinal,
   span); slicing the original by any node span reproduces that node's `original_text`; slicing the
   normalized text by token spans reproduces token text; tokens' spans stay within their node's
   normalized-text bounds. The assembly function fills `CanonicalDocument.tokens` so every token
   passes the F2-01 validators.

## Tasks

- [x] F2-02-a — Normalization module (Unicode NFC, line-break repair, whitespace collapse,
      conservative dehyphenation, paragraph inference) with versioned config + edit report.
- [x] F2-02-b — Tokenization module (language detection, sentence segmentation, word-equivalent
      tokenizer, RSVP chunking) with versioned policy.
- [x] F2-02-c — Assembly entry point producing validated `CanonicalDocument` from text + tokens
      wired to F2-01's model (every token maps to a node).
- [x] F2-02-d — Tests: Unicode matrix (CRLF/CR/LF, BOM, combining marks, CJK, RTL, emoji ZWJ,
      mixed scripts), punctuation/numbers/URLs/emails/code blocks, determinism (byte-identical
      output on repeat), dehyphenation accept/reject matrix, round-trip integrity, language
      detection matrix incl. `und` low-confidence paths, config-version pinning.
- [x] F2-02-e — Docs: ADR 0016 (normalization/tokenization policy, what is lossy and why, language
      policy) + pipeline section in docs if warranted.
- [x] V-1 — `make ci` green + deliberate failure verified.
- [x] C-1 — Commits sized under the review budget + native review + merge.

## Evidence

- Full suite: 418 passed, 25 skipped (`make test`, hermetic). New suites: `test_normalization.py`
  (56), `test_tokenization.py` (36), `test_pipeline.py` (16).
- `ruff check` clean, `ruff format --check` clean, `mypy` clean (63 files).
- Delegation attempt to `gentle-ai-worker` failed again with "Writer bootstrap requires the original
  safe project root" (same as F1-xx work units); implemented inline as documented fallback.
- V-1: `make ci` fully green. Deliberate failure: blank-line paragraph threshold 2→3 → 5 tests
  failed; reverted, suite green again.
- C-1: core commit `b0f12f0` (6 files, single review candidate). Native review
  lineage `review-a5720c209be57863`, medium tier, lens `review-reliability`, **APPROVED**, authority
  burned. 5 informational findings (follow-ups, non-blocking):
  1. `R3-allpunct-token-uncovered` — tokenization test matrix does not cover every punctuation
     edge (SUGGESTION, tests).
  2. `R3-nfc-leading-mark-segments` — leading combining mark forms its own segment; confirm the
     intended NFC semantics (WARNING, normalization.py).
  3. `R3-sentence-lookup-quadratic` — token→sentence lookup is linear per token (quadratic worst
     case); fine at current bounds, consider bisect later (WARNING, tokenization.py).
  4. `R3-space-before-page-break` — a space directly before a form feed is kept by collapse
     (SUGGESTION, normalization.py).
  5. `R3-tautological-chunk-assert` — one chunk assertion is tautological (SUGGESTION,
     test_pipeline.py).
- Integration: `main` fast-forwarded `13d8f35` → `b0f12f0`; docs commit adds ADR 0016, the checked
  plan checkbox, and this record; both branches pushed to origin.

## Design notes (what was built)

1. `app/domain/normalization.py` — provenance buffer (per-output-codepoint original byte range)
   rewritten by each transform: BOM strip, per-composition-segment NFC (equals whole-string NFC;
   handles Hangul jamo runs and width-changing singletons like U+212B→U+00C5 without cursor drift),
   CRLF/CR repair, whitespace collapse (space/tab/NBSP; dropped before line breaks, counted),
   conservative lowercase-seam dehyphenation, blank-line paragraph inference, form-feed page breaks.
   Config version 1; every edit kind counted in the report.
2. `app/domain/tokenization.py` — policy version 1; one token = one whitespace-delimited word; edge
   punctuation stripped from display text (spans keep covering source bytes); URLs/emails/grouped
   numbers single; long tokens hard-split at 24 and counted; sentence segmentation conservative
   (digit after dot never splits); language detection = script families + stopword profiles
   {en,es,fr,de,pt,it}, kana+ideographs one family (ja/zh/ko), profile ties → `und`/low,
   unknown scripts → `und`/medium; chunking as a pure function over sentence keys.
3. `app/domain/pipeline.py` — `build_document_from_text` → validated `CanonicalDocument` +
   `PipelineReport` (both versions, edit counts, language, block counts) + derived chunk indexes
   aligned with the token list; language override wins; oversized blocks refused with a domain
   error; determinism pinned byte-for-byte.

## Blockers and notes

- No API endpoints, no DB writes: F2-03 wires the pipeline into the ingestion task and persists the
  canonical document the pipeline produces.
