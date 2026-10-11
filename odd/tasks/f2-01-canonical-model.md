# F2-01 — Versioned canonical content model

Plan reference: `docs/architecture/PLAN_RSVP.md` (F2-01, Phase 1B). Branch:
`feature/f2-01-canonical-model`, stacked on `main` at `c680f1f`.

**Objective:** Establish one parser-independent representation for nodes, source spans, tokens,
confidence, and original/normalized text.

**Status:** in progress

## Scope decisions

1. **Canonical lives in the domain, versioned by a constant.** `app/domain/canonical.py` defines the
   model: `CANONICAL_SCHEMA_VERSION` (starts at `1`), the node taxonomy (heading, paragraph, list +
   items, quote, code block, table + rows/cells, image with alt text, footnote, page break,
   unsupported-block placeholder), ordered children, and per-node original/normalized text with
   offsets. Pydantic is the single source of truth; a golden JSON Schema export pins the shape and a
   mirrored TypeScript file (documented as hand-mirrored, with a drift test comparing against the
   exported schema's structural signature) keeps clients honest.
2. **Markdown is never canonical** (plan risk note): the model has no markdown field anywhere; the
   enriched Markdown renderer arrives in F2-04 as a derived view.
3. **Stable IDs are content-and-position hashes.** Node ids derive from a SHA-256 over (schema
   version, parent path, node type, normalized text, child ordinal) — deterministic across repeated
   ingestion and stable under reordering-insensitive re-runs. Token identity is (node id, ordinal).
4. **Source spans are first-class.** Every node and token carries offsets into the immutable
   original (the stored upload bytes), plus a locator variant set (byte offsets now; page/line
   fields reserved) so extraction can grow without a schema break.
5. **Migration 0005 adds the canonical tables** (data migration order step 3): `document_versions`
   (immutable, one row per (document, version), schema version, language, counts, integrity hash),
   `canonical_nodes` (version FK, stable id, type, ordering, parent, text offsets, language),
   `canonical_tokens` (version FK, node stable id, ordinal, offsets, normalized text). Integrity
   constraints: every token's node exists; version numbers are contiguous per document.
6. **Validation rejects invalid trees loudly.** Offsets must be ordered and in-bounds of the stated
   original length; children ordinals are dense; unsupported blocks carry a reason enum, never free
   text. Round trips (model → JSON → model) must be byte-identical.
7. **Property-style tests without new heavy deps**: `hypothesis` is NOT currently a dependency; use
   parametrized Unicode fixture matrices (CRLF, BOM, combining marks, CJK, RTL, emoji ZWJ, code
   blocks, nested lists) instead of adding a property-testing framework for one module.

## Tasks

- [ ] F2-01-a — Domain model `app/domain/canonical.py` (taxonomy, spans, tokens, stable ids,
      validators) + golden payloads + JSON Schema export.
- [ ] F2-01-b — Mirrored TS types (`packages/contracts/generated/canonical.d.ts`) + drift test.
- [ ] F2-01-c — Migration 0005 (versions/nodes/tokens) + SQLAlchemy mappings + repos + integrity
      constraints.
- [ ] F2-01-d — Tests: round trips, stable ids, invalid-tree rejection, Unicode fixture matrix,
      schema-version immutability.
- [ ] F2-01-e — Docs: ADR 0015 (canonical model, stable-id derivation, storage layout) + example
      payload in docs.
- [ ] V-1 — `make ci`, `make migrate`, container round-trip against Postgres; deliberate failure.
- [ ] C-1 — Chained commits sized under the review budget + native review + merge.

## Evidence

Pending.

## Blockers and notes

- No API endpoints in this unit — the model, storage, and validation only. F2-03 wires the pipeline;
  F2-04 exposes ranges.
