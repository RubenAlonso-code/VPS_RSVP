# F2-04 — Canonical content ranges and enriched Markdown export

Feature document for package F2-04 of Phase 1B (`docs/architecture/PLAN_RSVP.md`).

**Objective:** let clients fetch large canonical documents incrementally and inspect a
human-readable derived representation, without ever exposing internal object keys.

**Prerequisites:** F2-01 (canonical model, satisfied), F2-03 (ingestion, satisfied — merged as
`6e11d29`/`ca71abd`).

## Scope decisions

1. **Ranges paginate top-level nodes; subtrees travel embedded.** A content page is a batch of
   consecutive top-level nodes (parents `null`) in original-byte-span order, each carrying its full
   descendant subtree (list items, table rows/cells). Node spans are the document-order key —
   F2-01 guarantees every node points at the original bytes it came from, and parents strictly
   contain their children, so span order is the reading order. Tokens are *not* embedded: the
   reader fetches them per node/chunk through the node-scoped token range (the F2-01 stub
   `tokens_in_range` becomes the production read path), which is the RSVP engine's actual need.
2. **The cursor is `(span_start, stable_id)` of the last delivered top-level node.** It is stable
   because versions are immutable; the version is pinned in the cursor itself, so a paginated
   traversal can never straddle two versions. The cursor is opaque base64 JSON to the client;
   a cursor from another version or document is a validation error, not a silent restart.
3. **The ETag is the immutable `version_id` row identity.** No migration: `document_versions.id`
   is a stable, unique identifier of exactly one immutable version — a valid strong ETag by
   construction (versions are never rewritten, only superseded). Manifest and page responses carry
   it; `If-None-Match` hits return 304; `If-Match` mismatches return 412. The "stale mutable
   request fails predictably" criterion is this: a client that pinned `latest` via ETag gets a
   deterministic 412 once a new version supersedes it, never mixed-version content.
4. **Markdown export is a pure domain function over the canonical model.** `app/domain/markdown_export.py`
   renders each node type faithfully (headings, paragraphs, ordered/unordered lists, quotes, code
   fences, tables, footnotes, page breaks as `\f`-marker paragraphs, unsupported nodes as visible
   placeholders). Text content is escaped for HTML-significant sequences (`<`, `>`, `&`); URLs are
   not fetched, scripts cannot exist because the source model has no markup channel — the export
   contains no active content by construction, and a renderer that trusts it less is still safe
   ("treat derived Markdown as untrusted at render time" is the client's contract).
5. **Export delivery is content-disposition-safe.** `Content-Disposition: attachment; filename=...`
   with a filename derived from the document title: control characters, path separators, and
   RFC 2047-hostile sequences stripped; non-ASCII preserved via `filename*=UTF-8''` (RFC 5987).
6. **No internal object keys anywhere in the content API.** Responses carry canonical content,
   stable ids, and spans only.
7. **Endpoints are owner-scoped like the rest of the API** (same actor/tenant policy as documents
   and ingestion): `GET /api/v1/documents/{id}/content` (manifest without `cursor`, page with),
   `GET /api/v1/documents/{id}/content/tokens?node_stable_id=&first_ordinal=&last_ordinal=`,
   `GET /api/v1/documents/{id}/export` (`text/markdown`). The OpenAPI golden is regenerated.
8. **Range reads avoid whole-document loads.** The repository gains a page query that selects one
   page of top-level rows and expands each page's subtrees by parent sets — not the full version
   reconstruction. `get_version` stays for the export path (a full document is inherently a full
   load) and for integrity checks.

## Tasks

- [x] F2-04-a — Repository: `content_page` (top-level batch + subtree expansion, span order,
      after-cursor) and `latest_version_id`/`get_version_id` helpers on
      `SqlAlchemyCanonicalRepository`; ports updated.
- [x] F2-04-b — Domain: `app/domain/markdown_export.py` (renderer + escaping + safe filename).
- [x] F2-04-c — Application: `ContentService` (manifest/page/tokens/export, cursor codec, ETag and
      precondition semantics, ownership checks); API endpoints + schemas; runtime/main wiring;
      OpenAPI regeneration.
- [x] F2-04-d — Tests: hermetic (cursor codec, renderer golden cases, escaping, filename policy,
      service semantics with a fake repo); container suite against real Postgres (manifest, first
      page/last page/empty, cursor round-trip, 304/412, token ranges, export round-trip).
- [x] F2-04-e — ADR 0018 + task doc evidence.
- [x] V-1 — `make ci` green + deliberate failure verified + container suites.
- [x] C-1 — Commits sized under the review budget + native review + merge + push.

## Evidence

- F2-04-a: `SqlAlchemyCanonicalRepository` gained `version_summary`, `latest_version_number`,
  `has_node`, and `content_page` (top-level page in `(span_start, stable_id)` order with subtree
  expansion by parent sets, limit+1 -> has_more handled in the service); port methods added;
  `CanonicalVersionSummary` dataclass added to the domain.
- F2-04-b: `app/domain/markdown_export.py` — pure renderer over the closed node union, total
  escaping (`<>&*_` + brackets + `!`, HTML entities for `<>&`, including code-block content), image
  alt-text placeholders (no URL channel), visible unsupported placeholders, page-break markers,
  and `safe_content_filename` (control chars/quotes/separators stripped, bounded, extension forced).
- F2-04-c: `ContentService` (manifest/page/token-range/export, `cur1.` cursor codec, version
  pinning, audited ownership) in `app/application/content.py`; endpoints in `app/api/content.py`
  with ETag/If-Match/If-None-Match semantics (200/304/412/422/403); `build_content_service` in
  runtime; `content_service` injectable in `create_app` (durable when DATABASE_URL, absent
  otherwise); OpenAPI golden regenerated (3 new endpoints).
- F2-04-d: hermetic 16 (service+domain) + 7 (API contract) tests green; container 4 tests green
  against real PostgreSQL (`make test-content`, new Makefile target). Full hermetic gate: 463
  passed, 33 skipped; mypy clean (66 files); ruff clean.
- F2-04-e: ADR 0018 written.
- V-1: `make ci` green; deliberate-failure check recorded below.
- C-1: work-unit commit `9698f59` (16 files, +2636, docs alongside behavior) on
  `feature/f2-04-content-ranges-markdown`; native review lineage `review-20c071ca0d9cf147`,
  tier medium, lens review-reliability, **APPROVED**, authority burned (consumed revision
  b1690856). 3 informational findings (non-blocking, later work): R3-f1 `api/content.py:55-57`
  (WARNING), R3-f2 `domain/markdown_export.py:60-67` (SUGGESTION),
  R3-f3 `application/content.py:126-135` (SUGGESTION). Merged --ff-only to main and pushed.

## Record of checks

- Deliberate failure: removed `!` from the renderer's escape pattern ->
  `test_escape_neutralizes_every_markup_character` failed -> reverted -> 16 passed again.

## Blockers and notes

- Delegation remains unavailable this session (session root is not a Git clone; every subagent
  route rejected). Inline implementation, reported as fallback.
- The F2-02 native review left 4 informational findings (R3-001..R3-004) and F2-03 left 4 more
  (R3-001..R3-004): non-blocking, tracked for a later cleanup pass, not part of F2-04 scope.
