"""Migration 0013: activity exports and the `export_activity` job type (F5-06, ADR 0033).

Exports are point-in-time snapshots of one user's own activity, stored in private object storage
with a short expiry; the row is the honest record that outlives the object. The job vocabulary
grows by the same batch-recreate pattern the `0009` migration used: literal SQL on purpose,
because the migration must not import application code. Downgrade drops the table — a completed
export's row is expendable once its object is gone.
"""

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels = None
depends_on = None

_OLD_JOB_TYPE_VALUES = "'diagnostic', 'ingest_document', 'delete_document', 'correct_document'"
_NEW_JOB_TYPE_VALUES = "'diagnostic', 'ingest_document', 'delete_document', 'correct_document', 'export_activity'"

_EXPORT_STATUS_VALUES = "'pending', 'ready', 'failed', 'purged'"


def upgrade() -> None:
    op.create_table(
        "exports",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("object_key", sa.String(length=512), nullable=True),
        sa.Column("sha256_hex", sa.String(length=64), nullable=True),
        sa.Column("size_bytes", sa.Integer(), nullable=True),
        sa.Column("schema_version", sa.String(length=32), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.String(length=500), nullable=True),
        sa.CheckConstraint(f"status IN ({_EXPORT_STATUS_VALUES})", name="ck_exports_status"),
    )
    op.create_index("ix_exports_tenant_user", "exports", ["tenant_id", "user_id"])
    op.create_index("ix_exports_expires_at", "exports", ["expires_at"])

    with op.batch_alter_table("jobs") as batch:
        batch.drop_constraint("ck_jobs_job_type", type_="check")
        batch.create_check_constraint("ck_jobs_job_type", f"job_type IN ({_NEW_JOB_TYPE_VALUES})")


def downgrade() -> None:
    with op.batch_alter_table("jobs") as batch:
        batch.drop_constraint("ck_jobs_job_type", type_="check")
        batch.create_check_constraint("ck_jobs_job_type", f"job_type IN ({_OLD_JOB_TYPE_VALUES})")
    op.drop_index("ix_exports_expires_at", table_name="exports")
    op.drop_index("ix_exports_tenant_user", table_name="exports")
    op.drop_table("exports")
