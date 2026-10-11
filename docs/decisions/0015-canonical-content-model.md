# 0015 — Canonical content model: versioned nodes, stable ids, and storage layout

- Status: accepted
- Date: 2026-10-08
- Deciders: RSVP maintainers
- Related: [ADR 0011](0011-postgresql-persistence.md), `docs/architecture/PLAN_RSVP.md` (F2-01, Phase 1B), `odd/tasks/f2-01-canonical-model.md`

## Context

F2-01 establishes the one parser-independent representation every later reading feature consumes:
content nodes, source spans, tokens, and original/normalized text. Three forces shaped it:

1. **Markdown must never become canonical** (plan risk note). The canonical model is a typed node
   tree; the enriched Markdown renderer (F2-04) is a derived view. A `markdown` field would make the
   lossy format the source of truth and defeat the purpose of the model.
2. **Clients need the same shape.** The web app consumes canonical ranges (F2-04) through typed
   TypeScript. The contract workflow generates `api.d.ts` from OpenAPI, but the canonical model is
   not an API payload yet — and the toolchain has no JSON-Schema-to-TypeScript generator wired in.
3. **Storage must reject what the domain rejects.** ADR 0011 reserves JSONB for versioned payloads
   with schemas; every canonical field is known ahead of time, so JSONB would trade CHECK-enforced
   integrity and indexability for flexibility nothing needs.

## Decision

1. **Pydantic is the single source of truth, in the domain.** `app/domain/canonical.py` defines
   `CANONICAL_SCHEMA_VERSION = 1` and the node taxonomy (heading, paragraph, ordered/unordered list +
   items, quote, code block, table + rows/cells, image, footnote, page break, unsupported
   placeholder). Every model is frozen with `extra="forbid"`, so an unknown node type or stray field
   is a validation error. The domain imports pydantic but no framework, ORM, or driver, keeping the
   dependency-boundary rule (scripts/check_dependency_boundaries.py) intact.
2. **A document proves its own consistency on every construction.** Validation covers: the schema
   version equals the module constant (a v1 payload cannot be silently re-read as v2); every source
   span satisfies `0 <= start <= end <= original_length` (spans are **UTF-8 byte offsets** into the
   immutable stored original, per the F2-01 scope decision 4 locator set — page/line fields are
   deliberately reserved, not present); child and token ordinals are dense from 0 in order; tokens
   reference existing nodes and stay inside their node's span; unsupported blocks carry a bounded
   reason enum (`binary`, `empty`, `exceeds_limits`, `unknown_format`) plus a ≤200-character note;
   free text is bounded (node text ≤100,000 characters). Round trips (model → JSON → model → JSON)
   are byte-identical and pinned by tests against the golden payloads.
3. **Stable ids are content-and-position hashes, derived by a total function.**

   ```text
   stable_id = SHA-256( join("\x1f",
       CANONICAL_SCHEMA_VERSION,        # schema version
       parent_path,                     # structural path: "type#ordinal" segments from the root
       node_type,                       # e.g. "heading"
       normalized_text,                 # the node's normalized text
       ordinal                          # the node's position among its siblings
   ) )
   ```

   `parent_path` is the parent's own structural path (`""` for root-level nodes), so derivation needs
   no id table, counter, or randomness. Consequences, pinned by tests: ingesting the same tree twice
   yields identical ids (retry-safe ingestion); moving a child changes the id of the child **and every
   descendant** (their parent path changed); editing a node's normalized text changes its id but not
   its descendants'. Token identity is `(node stable id, ordinal)`. `CanonicalDocument` re-derives
   every id on validation, so a forged or stale id cannot survive a round trip.
4. **Golden fixtures pin the shape; a signature file keeps the TypeScript mirror honest.**
   `scripts/generate_canonical_fixtures.py` writes `example-minimal.json` (smallest valid document),
   `example-rich.json` (every node type: nested list, table, code block, footnote, page break,
   unsupported block, tokens, per-node language override), the exported JSON Schema
   (`schema-v1.json`), and `ts-mirror-signature.txt`. The schema test asserts the export matches the
   golden file; the drift test renders the schema's structural signature (definition names + required
   fields per variant) and compares it to the checked-in expectation, so a schema change cannot
   desync `packages/contracts/generated/canonical.d.ts` without failing a test.
5. **The TypeScript mirror is hand-maintained, on purpose.** `canonical.d.ts` (unlike `api.d.ts`)
   carries a header saying it is hand-mirrored and pointing at the drift test. The plan for the
   repository states "never hand-edit `generated/`" for the OpenAPI-derived contract; this file is a
   documented, tested exception inside the same directory because it has no generator. If a
   JSON-Schema-to-TypeScript generator is ever adopted, the drift test and the header make the
   migration mechanical.
6. **Storage mirrors the model, column by column, without JSONB.** Migration 0005 creates
   `document_versions` (immutable, unique `(document_id, version)`, schema version, language,
   `original_length`, counts, integrity hash), `canonical_nodes` (version FK, `stable_id`, type,
   parent, ordinal, text + span offsets, language, and explicit typed columns for variant fields:
   `level`, `alt`, `marker`, `code_language`, `fenced`, `reason`, `note`), and `canonical_tokens`
   (composite PK `(version_id, node_stable_id, ordinal)`, offsets, bounded normalized text).
   Known fields are explicit columns — nullable exactly when only some node types carry them —
   because each one has a domain bound the column enforces (`varchar(35)` language, `varchar(64)`
   stable id, `varchar(128)` token text) and `node_type`/`reason` are CHECK-constrained
   vocabularies. JSONB for these would replace enforced bounds and CHECKs with a blob no query
   needs to be flexible. Integrity in storage: every token's node must exist **in the same version**
   (composite FK to `canonical_nodes (version_id, stable_id)`); `(version_id, stable_id)` is unique;
   the tree-walk index `(version_id, parent_id, ordinal)` serves reconstruction; the composite token
   PK's leading `version_id` serves by-version scans. **Version-number contiguity per document is
   enforced at the service level** (F2-03 computes `latest + 1`): no single-table constraint can
   express "no gaps" under concurrent inserts without serializing writers, and the
   `(document_id, version)` unique index makes duplicate detection exact — the repository raises
   `ValueError` on a duplicate save.
7. **Repositories follow the established adapter conventions.** `app/adapters/canonical_repos.py`
   defines the ORM models (sharing `Base` with `sqlalchemy_repos`, one metadata) and
   `SqlAlchemyCanonicalRepository`: session-per-call, one commit per `save_version`, duplicates as
   `ValueError`. Reading a version rebuilds a `CanonicalDocument`, so the domain's full validation
   runs on every read — corrupted storage fails loudly — and the rebuilt counts are checked against
   the version row's stored `node_count`/`token_count`. The port
   (`app/application/ports.py::CanonicalRepository`) includes a minimal `tokens_in_range` stub
   documented for F2-04's incremental-fetch endpoint. Nothing is wired into `main.py`; the model,
   storage, and validation only.

## Consequences

- A new node type or unsupported reason is a domain change that must, in order: update the domain
  enum and validators, regenerate the fixtures (`scripts/generate_canonical_fixtures.py`), extend the
  TS mirror, and add a migration for the CHECK vocabulary. Four tests fail until all four happen.
- Offsets are byte offsets; every consumer that slices the original must work in bytes
  (`original.encode("utf-8")[start:end].decode()`), not characters. The Unicode fixture matrix pins
  this for CRLF, BOM, combining marks, CJK, RTL, emoji ZWJ, and mixed scripts.
- The repository returns tokens grouped by node in ordinal order (the storage key order); pipelines
  that produce tokens grouped per node get byte-identical documents back.
- `original_length` is stored on the version row so a rebuilt document validates without object
  storage access; the original bytes themselves stay where F1-03 put them.
