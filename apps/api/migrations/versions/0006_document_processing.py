"""Package F2-03: the `ingest_document` job type and the document processing state table.

Two additive changes, one migration:

1. `jobs.job_type` CHECK gains `ingest_document`. The migration owns its own literal vocabulary
   (no application imports, per the F1-02 rule): a domain change that alters the vocabulary must
   produce a new migration, and this is that migration. The constraint is dropped and recreated in
   a batch alter — the standard SQLite/Postgres-compatible path for a CHECK rewrite.
2. `document_processing` carries the ingestion pipeline's state machine: one row per document,
   status CHECK-constrained to the F2-03 vocabulary, with the user's `declared_charset` correction
   path, a bounded operator-facing `last_error`, the `last_job_id` that produced the state (plain
   column, not a foreign key, so job rows can be pruned), and `updated_at`.

Downgrade is destructive: every `downgrade` drops what `upgrade` created, data included. Rationale
(package F1-02 design decision 5, unchanged): no production deployment exists yet, the destructive
path is dev-only, and the plan requires an honest written rationale over a pretended restore path.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

# The domain vocabulary the CHECK constraint mirrors. Literal SQL on purpose: the migration must not
# import application code, so a domain change that alters these values must produce a new migration.
_OLD_JOB_TYPE_VALUES = "'diagnostic'"
_NEW_JOB_TYPE_VALUES = "'diagnostic', 'ingest_document'"

_PROCESSING_STATUS_VALUES = "'pending', 'processing', 'ready', 'failed'"


def upgrade() -> None:
    with op.batch_alter_table("jobs") as batch:
        batch.drop_constraint("ck_jobs_job_type", type_="check")
        batch.create_check_constraint("ck_jobs_job_type", f"job_type IN ({_NEW_JOB_TYPE_VALUES})")

    op.create_table(
        "document_processing",
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=16),
            sa.CheckConstraint(f"status IN ({_PROCESSING_STATUS_VALUES})", name="ck_document_processing_status"),
            nullable=False,
        ),
        sa.Column("declared_charset", sa.String(length=32), nullable=True),
        sa.Column("last_error", sa.String(length=500), nullable=True),
        sa.Column("last_job_id", sa.Uuid(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("document_id", name="pk_document_processing"),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], name="fk_document_processing_document_id"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], name="fk_document_processing_tenant_id"),
    )
    op.create_index("ix_document_processing_tenant_id", "document_processing", ["tenant_id"])


def downgrade() -> None:
    op.drop_index("ix_document_processing_tenant_id", table_name="document_processing")
    op.drop_table("document_processing")
    with op.batch_alter_table("jobs") as batch:
        batch.drop_constraint("ck_jobs_job_type", type_="check")
        batch.create_check_constraint("ck_jobs_job_type", f"job_type IN ({_OLD_JOB_TYPE_VALUES})")
