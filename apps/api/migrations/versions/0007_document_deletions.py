"""Package F2-05: the `delete_document` job type and the document deletions tombstone table.

Three additive changes, one migration, following the 0006 pattern exactly:

1. `jobs.job_type` CHECK gains `delete_document`. The migration owns its own literal vocabulary
   (no application imports, per the F1-02 rule). The constraint is dropped and recreated in a
   batch alter — the standard SQLite/Postgres-compatible path for a CHECK rewrite.
2. `document_deletions` is the tombstone: one row per document deletion, PK `document_id`, status
   CHECK-constrained to the F2-05 vocabulary, with a typed report of what the sweep removed, a
   bounded operator-facing `last_error`, the `last_job_id` that produced the state (plain column,
   not a foreign key, so job rows can be pruned), who requested it, and timestamps. The row
   outlives the document it names on purpose: the document row is really deleted; this is what a
   client polls afterwards.
3. `object_references` loses its `(bucket, key)` uniqueness. F2-05's dedup points several
   references at one stored object (reference counting over `(tenant, bucket, key)`), so one key
   is now exactly one *stored object*, not exactly one *reference*. The unique constraint becomes
   a plain index that keeps the lookup fast; the refcount rule — delete an object only when its
   last reference in the tenant disappears — is enforced by the deletion service, not by SQL.

Downgrade is destructive: every `downgrade` drops what `upgrade` created, data included. Rationale
(package F1-02 design decision 5, unchanged): no production deployment exists yet, the destructive
path is dev-only, and the plan requires an honest written rationale over a pretended restore path.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

# The domain vocabulary the CHECK constraint mirrors. Literal SQL on purpose: the migration must not
# import application code, so a domain change that alters these values must produce a new migration.
_OLD_JOB_TYPE_VALUES = "'diagnostic', 'ingest_document'"
_NEW_JOB_TYPE_VALUES = "'diagnostic', 'ingest_document', 'delete_document'"

_DELETION_STATUS_VALUES = "'pending', 'running', 'completed', 'failed'"


def upgrade() -> None:
    with op.batch_alter_table("jobs") as batch:
        batch.drop_constraint("ck_jobs_job_type", type_="check")
        batch.create_check_constraint("ck_jobs_job_type", f"job_type IN ({_NEW_JOB_TYPE_VALUES})")

    # Dedup shares stored objects across references: one (bucket, key) is one object, not one
    # reference. The unique constraint becomes a plain index (same lookup, no uniqueness).
    with op.batch_alter_table("object_references") as batch:
        batch.drop_constraint("uq_object_references_bucket_key", type_="unique")
    op.create_index("ix_object_references_bucket_key", "object_references", ["bucket", "key"])

    op.create_table(
        "document_deletions",
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("requested_by_user_id", sa.Uuid(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=16),
            sa.CheckConstraint(f"status IN ({_DELETION_STATUS_VALUES})", name="ck_document_deletions_status"),
            nullable=False,
        ),
        sa.Column("canonical_versions_deleted", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("tokens_deleted", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("references_deleted", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("uploads_deleted", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("objects_deleted", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("objects_deferred", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("backups_pending", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("last_error", sa.String(length=500), nullable=True),
        sa.Column("last_job_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("document_id", name="pk_document_deletions"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], name="fk_document_deletions_tenant_id"),
        # The requester is a historical attribution, not a live dependency: the deletion row survives
        # the document it names, so it must survive nothing else about that document either. The
        # user FK stays (users are never deleted in this schema generation); the document FK is
        # deliberately absent because the sweep deletes the document row under this tombstone.
    )
    op.create_index("ix_document_deletions_tenant_id", "document_deletions", ["tenant_id"])


def downgrade() -> None:
    op.drop_index("ix_object_references_bucket_key", table_name="object_references")
    with op.batch_alter_table("object_references") as batch:
        batch.create_unique_constraint("uq_object_references_bucket_key", ["bucket", "key"])
    op.drop_index("ix_document_deletions_tenant_id", table_name="document_deletions")
    op.drop_table("document_deletions")
    with op.batch_alter_table("jobs") as batch:
        batch.drop_constraint("ck_jobs_job_type", type_="check")
        batch.create_check_constraint("ck_jobs_job_type", f"job_type IN ({_OLD_JOB_TYPE_VALUES})")
