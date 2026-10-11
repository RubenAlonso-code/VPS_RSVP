"""Canonical content storage: document_versions, canonical_nodes, canonical_tokens (package F2-01).

Migration-order step 3 (docs/architecture/PLAN_RSVP.md, cross-cutting data migration order): the
tables behind the versioned canonical content model defined in `app/domain/canonical.py`. No API
surface reads them yet — F2-03 wires the ingestion pipeline, F2-04 the range endpoints — but the
layout is the persistence half of the model and mirrors its bounds exactly.

Schema decisions (continuing migrations 0001-0004's conventions, ADR 0011):

- Every primary key is a native UUID minted by the application, no `server_default`, no sequence.
  For nodes this means the row identifier is storage-internal: the identity that survives round
  trips and appears in API payloads is `(version_id, stable_id)`, the content-and-position hash the
  domain derives. The adapter mints the row UUIDs at insert time; the externally meaningful identity
  never depends on them.
- `document_versions` is immutable and unique on `(document_id, version)`: one canonical
  representation per version of a document, never rewritten. `schema_version` is CHECK-constrained
  to 1 — the `CANONICAL_SCHEMA_VERSION` constant, mirrored literally because the migration must not
  import application code. A schema version 2 means a new migration and a deliberate read path, not
  a silent re-read.
- `original_length` (the byte length of the immutable original) is stored alongside the usual
  version metadata because the domain model validates every span against it; storing it lets the
  repository rebuild a fully validated document on read without touching object storage.
- `canonical_nodes` prefers explicit columns over JSONB for every known field (ADR 0011 reserves
  JSONB for versioned payloads): `level` (heading), `alt` (image), `marker` (footnote),
  `code_language` and `fenced` (code block), `reason` and `note` (unsupported). Each column is
  nullable exactly when only some node types carry the field, and CHECK-constrained when it is a
  domain vocabulary (`node_type`, `reason`). Unknown fields cannot occur — the model's
  `extra="forbid"` rejects them before storage ever sees them.
- Node text lives in `original_text`/`normalized_text` with `span_start`/`span_end` byte offsets into
  the stored original; a CHECK keeps each span ordered and non-negative (`span_start >= 0` and
  `span_end >= span_start`).
- `canonical_tokens` is keyed by `(version_id, node_stable_id, ordinal)` — the domain's token
  identity — through a composite primary key, and carries a **composite foreign key** to
  `canonical_nodes (version_id, stable_id)`: a token's node must exist in the same version, so a
  token can neither outlive its node nor point across versions. The primary key's leading
  `version_id` column also serves as the "index by version" for version-scanned reads; no separate
  index is needed.
- Indexes: `ix_document_versions_document_id` (per-document version listings),
  `ix_canonical_nodes_version_parent_ordinal` on `(version_id, parent_id, ordinal)` — the tree
  reconstruction walk — plus the `(version_id, stable_id)` uniqueness that the token foreign key
  requires and that makes re-ingestion idempotency enforceable in storage.
- **Version-number contiguity per document (1, 2, 3, ...) is enforced at the service level, not in
  SQL** (package F2-01 scope decision 5): the insertion path (F2-03) computes `latest + 1` per
  document and the `(document_id, version)` unique index makes duplicate detection exact, but no
  single-table constraint can express "no gaps" under concurrent inserts without serializing writers.
  The repository documents and enforces the parts storage can: uniqueness and node-token integrity.
- Language columns are `varchar(35)`, the BCP-47 upper bound the domain enforces; `node_type` is
  CHECK-constrained to the 14-value `NodeType` vocabulary and `reason` to the 4-value
  `UnsupportedReason` vocabulary, so a value that cannot exist in the domain cannot exist in the
  database either. A new vocabulary member is a domain change and produces a new migration.

Downgrade is destructive: every `downgrade` drops what `upgrade` created, data included. Rationale
(package F1-02 design decision 5, unchanged): no production deployment exists yet, the destructive
path is dev-only, and the plan requires an honest written rationale over a pretended restore path.
Once a production deployment exists, this rationale must be revisited before any downgrade is run.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

# The domain vocabularies the CHECK constraints mirror. Literal SQL on purpose: the migration must not
# import application code, so a domain change that alters these values must produce a new migration.
_NODE_TYPE_VALUES = (
    "'heading', 'paragraph', 'ordered_list', 'unordered_list', 'list_item', 'quote', "
    "'code_block', 'table', 'table_row', 'table_cell', 'image', 'footnote', 'page_break', 'unsupported'"
)
_UNSUPPORTED_REASON_VALUES = "'binary', 'empty', 'exceeds_limits', 'unknown_format'"


def upgrade() -> None:
    op.create_table(
        "document_versions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("schema_version", sa.Integer(), nullable=False),
        sa.Column("language", sa.String(length=35), nullable=False),
        sa.Column("original_length", sa.BigInteger(), nullable=False),
        sa.Column("node_count", sa.Integer(), nullable=False),
        sa.Column("token_count", sa.Integer(), nullable=False),
        sa.Column("original_sha256", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_document_versions"),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], name="fk_document_versions_document_id"),
        sa.CheckConstraint("version >= 1", name="ck_document_versions_version"),
        sa.CheckConstraint("schema_version = 1", name="ck_document_versions_schema_version"),
        sa.CheckConstraint("node_count >= 0", name="ck_document_versions_node_count"),
        sa.CheckConstraint("token_count >= 0", name="ck_document_versions_token_count"),
        # One canonical representation per version of a document; also the integrity anchor the
        # service-level contiguity rule (latest + 1) collapses duplicates against.
        sa.UniqueConstraint("document_id", "version", name="uq_document_versions_document_version"),
    )
    op.create_index("ix_document_versions_document_id", "document_versions", ["document_id"])

    op.create_table(
        "canonical_nodes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("stable_id", sa.String(length=64), nullable=False),
        sa.Column("node_type", sa.String(length=32), nullable=False),
        sa.Column("parent_id", sa.Uuid(), nullable=True),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("level", sa.Integer(), nullable=True),
        sa.Column("alt", sa.String(length=1000), nullable=True),
        sa.Column("marker", sa.String(length=64), nullable=True),
        sa.Column("code_language", sa.String(length=32), nullable=True),
        sa.Column("fenced", sa.Boolean(), nullable=True),
        sa.Column("reason", sa.String(length=32), nullable=True),
        sa.Column("note", sa.String(length=200), nullable=True),
        sa.Column("language", sa.String(length=35), nullable=True),
        sa.Column("original_text", sa.Text(), nullable=False),
        sa.Column("normalized_text", sa.Text(), nullable=False),
        sa.Column("span_start", sa.Integer(), nullable=False),
        sa.Column("span_end", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_canonical_nodes"),
        sa.ForeignKeyConstraint(["version_id"], ["document_versions.id"], name="fk_canonical_nodes_version_id"),
        sa.ForeignKeyConstraint(["parent_id"], ["canonical_nodes.id"], name="fk_canonical_nodes_parent_id"),
        sa.CheckConstraint(f"node_type IN ({_NODE_TYPE_VALUES})", name="ck_canonical_nodes_node_type"),
        sa.CheckConstraint(f"reason IN ({_UNSUPPORTED_REASON_VALUES})", name="ck_canonical_nodes_unsupported_reason"),
        sa.CheckConstraint("ordinal >= 0", name="ck_canonical_nodes_ordinal"),
        sa.CheckConstraint("span_start >= 0 AND span_end >= span_start", name="ck_canonical_nodes_span"),
        # One row per (version, stable id): the identity token rows and API payloads point at, and the
        # anchor for re-ingestion idempotency.
        sa.UniqueConstraint("version_id", "stable_id", name="uq_canonical_nodes_version_stable_id"),
    )
    # The tree-walk index: children of a node, in document order.
    op.create_index(
        "ix_canonical_nodes_version_parent_ordinal",
        "canonical_nodes",
        ["version_id", "parent_id", "ordinal"],
    )

    op.create_table(
        "canonical_tokens",
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("node_stable_id", sa.String(length=64), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("span_start", sa.Integer(), nullable=False),
        sa.Column("span_end", sa.Integer(), nullable=False),
        sa.Column("normalized_text", sa.String(length=128), nullable=False),
        sa.PrimaryKeyConstraint("version_id", "node_stable_id", "ordinal", name="pk_canonical_tokens"),
        # Composite integrity: a token's node must exist in the same version, which transitively
        # anchors the token to an existing document version. The leading version_id column of the
        # composite primary key is the by-version index; no separate index is created.
        sa.ForeignKeyConstraint(
            ["version_id", "node_stable_id"],
            ["canonical_nodes.version_id", "canonical_nodes.stable_id"],
            name="fk_canonical_tokens_node",
        ),
        sa.CheckConstraint("ordinal >= 0", name="ck_canonical_tokens_ordinal"),
        sa.CheckConstraint("span_start >= 0 AND span_end >= span_start", name="ck_canonical_tokens_span"),
    )


def downgrade() -> None:
    # Destructive by design; see the module docstring for the written rationale.
    op.drop_table("canonical_tokens")
    op.drop_index("ix_canonical_nodes_version_parent_ordinal", table_name="canonical_nodes")
    op.drop_table("canonical_nodes")
    op.drop_index("ix_document_versions_document_id", table_name="document_versions")
    op.drop_table("document_versions")
