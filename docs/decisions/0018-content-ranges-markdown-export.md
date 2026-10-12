# 0018 — Content ranges, cursor/ETag semantics, and Markdown export

- Status: accepted
- Date: 2026-10-11
- Deciders: RSVP maintainers
- Related: [ADR 0015](0015-canonical-content-model.md), [ADR 0017](0017-safe-txt-ingestion.md), `docs/architecture/PLAN_RSVP.md` (F2-04, Phase 1B), `odd/tasks/f2-04-content-ranges-markdown.md`

## Context

F2-01 gave every canonical node and token a stable id and an immutable original-byte span; F2-03
filled the first canonical versions. F2-04 is the read side: clients must fetch large documents
incrementally and inspect a human-readable derived representation, with the plan's acceptance
criteria — range boundaries preserve node/token identity, a stale mutable request fails
predictably, exports contain no active content, and no internal object key is ever exposed.

Three forces shaped the design:

1. **Incremental reads must not load whole documents.** `get_version` reconstructs the entire tree;
   a reader that pages node by node through a thousand-paragraph document cannot pay that on every
   page.
2. **Immutability is the cache contract.** Versions are never rewritten, only superseded, so cache
   semantics should fall out of identity rather than from timestamps or digests bolted on later.
3. **The export is derived, untrusted-at-render content.** The source model has no markup channel —
   the pipeline's normalization guarantees it — so active content can only enter through careless
   rendering of text that *looks* like markup.

## Decision

1. **Ranges paginate top-level nodes; subtrees travel embedded.** Document order is
   `(span_start, stable_id)`: parents strictly contain their children (ADR 0015), so top-level
   nodes never overlap and the pair is a stable total order over an immutable version. A page is a
   batch of consecutive top-level nodes with their full descendant trees expanded by parent sets —
   one query per depth, not the whole version. Tokens are fetched separately per node through
   `tokens_in_range` (the F2-01 stub is now the production RSVP read path), because token identity
   is `(node, ordinal)` and the engine consumes tokens node by node.
2. **The cursor pins the version.** The opaque cursor (`cur1.` + base64url JSON) carries the
   document id and version it was minted for; reuse against another document or version is a 422,
   never a silent restart. A traversal that started against "latest" keeps reading that version
   even when a new one lands mid-read — pagination cannot straddle versions.
3. **The ETag is the immutable `version_id` row identity — no migration.** `document_versions.id`
   is stable, unique, and pins exactly one immutable content state: a valid strong validator by
   construction. `If-None-Match` hits are 304; `If-Match` misses are 412. "A stale mutable request
   fails predictably" is exactly this: pin latest, receive the ETag, and a later request carrying
   the old validator is a deterministic 412 once a new version supersedes it.
4. **Markdown export is a pure domain function with a no-active-content guarantee.** Every markup
   or HTML-significant character in text (`<`, `>`, `&`, `*`, `_`, backtick, brackets, `!`) is
   escaped — including code-block content, where verbatim fidelity yields to the guarantee. Image
   nodes render their alt text (no URL channel exists in the model); unsupported nodes render as
   visible placeholders; page breaks as marked rules. Treat the result as untrusted at render time
   anyway — this module only guarantees a compliant renderer finds nothing active to sanitize.
5. **Content-Disposition is structural-safety-checked.** The filename derives from the document
   title with control characters, quotes, and path separators removed, bounded in length, with a
   UTF-8 `filename*` twin (RFC 5987); the extension is always appended by the function.
6. **The content API is read-only and owner-scoped.** `GET /documents/{id}/content` (page),
   `GET /documents/{id}/content/tokens`, `GET /documents/{id}/export`; reads go through `ActorDep`,
   ownership denials are the fixed 403, and no response ever carries an object key.

## Consequences

- A reader loads a large document in bounded pages without ever materializing the whole tree
  server-side; the per-page cost is the page's subtree expansion.
- Cache correctness needs no digests, no timestamps, no revision counters: identity is the
  validator, immutability is the freshness model.
- Escaping is total by default, so an exported document of plain prose renders faithfully while
  adversarial text renders as text. Fidelity-focused export (e.g. serving raw fences unescaped)
  would need an explicit, separately-reviewed policy change.
- New canonical node types must extend the renderer's match; the closed union makes the compiler
  find the gap (the match falls through to an explicit error).

## Verification

- Hermetic: 16 service/domain tests (cursor codec, renderer goldens, escaping, filename policy,
  pagination semantics, version pinning, token-range honesty, audited denials) plus 7 API tests
  (ETag on every response, 304/412, cursor traversal stability across a new version, malformed
  cursor 422, token endpoint honesty, export headers, fixed 403) —
  `apps/api/tests/test_content.py`, `apps/api/tests/test_content_api.py`.
- Container: 4 tests against real PostgreSQL with migrations 0001-0006 — version row summaries,
  span-ordered pagination over real rows, `has_node` discrimination, and the full service flow —
  `apps/api/tests/test_content_container.py` (`make test-content`).
