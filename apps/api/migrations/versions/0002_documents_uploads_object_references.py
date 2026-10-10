"""Documents, uploads, and object references (package F1-03).

Migration-order step 2, split across F1-03 and F1-04 (package F1-03 scope decision 3): this migration
creates the tables the upload flow needs — documents, uploads, object_references — and deliberately
leaves versions and jobs to the packages that define their domains (F2 canonical model, F1-04 jobs).

Schema decisions (continuing migration 0001's conventions, ADR 0011):

- Every primary key is a native UUID minted by the application (`IdGenerator` port), no `server_default`,
  no sequence: the opacity guarantee keeps exactly one implementation.
- Every row carries `tenant_id` with a foreign key to `tenants` and an index, because a document, an
  upload, and an object reference are all tenant-scoped resources.
- `uploads.status` is CHECK-constrained to the `UploadStatus` vocabulary
  ('pending', 'awaiting_parts', 'completed', 'aborted', 'expired'), so a value that cannot exist in the
  domain cannot exist in the database either.
- A partial unique index keeps **one active upload per document** (`status` in 'pending',
  'awaiting_parts'): a document may have many uploads over its life — retries after abort or expiry —
  but never two racing for its original bytes. Partial, because completed, aborted, and expired rows
  must not block a fresh upload.
- `uploads.part_numbers` records the committed part numbers as an ordered comma-separated list: a small
  bounded integer list kept for auditability, not a relationship, so it is a column rather than a JSON
  blob (ADR 0011 reserves JSONB for versioned payloads with schemas) or a speculative child table.
- `uploads.storage_upload_id` is the storage service's own multipart identifier, needed to resume,
  complete, or abort across processes. It is storage's vocabulary, not the API's, hence opaque text.
- `uploads.expires_at` is indexed: the lifecycle cleanup job's scan is `expires_at < now AND status IN
  (active statuses)`, and that query must not scan every upload ever created.
- `object_references` is unique on `(bucket, key)`: one stored object is exactly one reference. The
  sha256 is hex-encoded (64 characters), computed by streaming the assembled object in chunks — no
  whole file is ever buffered (package F1-03 scope decision 6).
- `object_references.upload_id` and `.document_id` are nullable: a reference is created at completion,
  and both links exist there, but the columns admit reference rows whose provenance differs (derived
  artifacts in later packages) without a schema change.

Downgrade is destructive: every `downgrade` drops what `upgrade` created, data included. Rationale
(package F1-02 design decision 5, unchanged): no production deployment exists yet, the destructive path
is dev-only, and the plan requires an honest written rationale over a pretended restore path. Once a
production deployment exists, this rationale must be revisited before any downgrade is run.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

# The domain vocabulary the CHECK constraint mirrors. Literal SQL on purpose: the migration must not
# import application code, so a domain change that alters these values must produce a new migration.
_UPLOAD_STATUS_VALUES = "'pending', 'awaiting_parts', 'completed', 'aborted', 'expired'"


def upgrade() -> None:
    op.create_table(
        "documents",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("owner_user_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_documents"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], name="fk_documents_tenant_id"),
        sa.ForeignKeyConstraint(["owner_user_id"], ["users.id"], name="fk_documents_owner_user_id"),
    )
    op.create_index("ix_documents_tenant_id", "documents", ["tenant_id"])
    op.create_table(
        "uploads",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("owner_user_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("content_type", sa.String(length=255), nullable=False),
        sa.Column("expected_size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("bytes_received", sa.BigInteger(), nullable=False),
        sa.Column("part_numbers", sa.Text(), nullable=True),
        sa.Column("storage_upload_id", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_uploads"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], name="fk_uploads_tenant_id"),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], name="fk_uploads_document_id"),
        sa.ForeignKeyConstraint(["owner_user_id"], ["users.id"], name="fk_uploads_owner_user_id"),
        sa.CheckConstraint(f"status IN ({_UPLOAD_STATUS_VALUES})", name="ck_uploads_status"),
    )
    op.create_index("ix_uploads_tenant_id", "uploads", ["tenant_id"])
    op.create_index("ix_uploads_document_id", "uploads", ["document_id"])
    op.create_index("ix_uploads_expires_at", "uploads", ["expires_at"])
    # One active upload per document: partial, so terminal statuses never block a fresh upload. A
    # unique index rather than a constraint because PostgreSQL expresses the predicate only there.
    op.create_index(
        "uq_uploads_active_document",
        "uploads",
        ["document_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('pending', 'awaiting_parts')"),
    )
    op.create_table(
        "object_references",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("bucket", sa.String(length=63), nullable=False),
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("content_type", sa.String(length=255), nullable=False),
        sa.Column("sha256_hex", sa.String(length=64), nullable=False),
        sa.Column("upload_id", sa.Uuid(), nullable=True),
        sa.Column("document_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_object_references"),
        sa.UniqueConstraint("bucket", "key", name="uq_object_references_bucket_key"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], name="fk_object_references_tenant_id"),
        sa.ForeignKeyConstraint(["upload_id"], ["uploads.id"], name="fk_object_references_upload_id"),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], name="fk_object_references_document_id"),
    )
    op.create_index("ix_object_references_tenant_id", "object_references", ["tenant_id"])
    op.create_index("ix_object_references_upload_id", "object_references", ["upload_id"])
    op.create_index("ix_object_references_document_id", "object_references", ["document_id"])


def downgrade() -> None:
    # Destructive by design; see the module docstring for the written rationale.
    op.drop_index("ix_object_references_document_id", table_name="object_references")
    op.drop_index("ix_object_references_upload_id", table_name="object_references")
    op.drop_index("ix_object_references_tenant_id", table_name="object_references")
    op.drop_table("object_references")
    op.drop_index("uq_uploads_active_document", table_name="uploads")
    op.drop_index("ix_uploads_expires_at", table_name="uploads")
    op.drop_index("ix_uploads_document_id", table_name="uploads")
    op.drop_index("ix_uploads_tenant_id", table_name="uploads")
    op.drop_table("uploads")
    op.drop_index("ix_documents_tenant_id", table_name="documents")
    op.drop_table("documents")
