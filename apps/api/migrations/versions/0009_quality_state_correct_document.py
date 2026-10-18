"""Package F4-06: derived quality state on canonical versions and the `correct_document` job type.

Two additive changes, one migration:

1. `document_versions` carries the derived per-version quality (ADR 0026 D2): `quality_state`
   CHECK-constrained to the `ok`/`partial`/`degraded` vocabulary and `quality_reasons` as a JSON
   array of the enumerated reason strings. Both nullable: versions stored before F4-06 read back
   as an honest unknown, never a synthesized state — SQL `NULL` passes the CHECK by definition.
2. `jobs.job_type` CHECK gains `correct_document` (language correction is an idempotent job per
   ADR 0026 D4). The migration owns its own literal vocabulary (no application imports, per the
   F1-02 rule); the constraint is dropped and recreated in a batch alter — the standard
   SQLite/Postgres-compatible path for a CHECK rewrite.

Downgrade is destructive: the downgrade drops the quality columns and removes `correct_document`
from the vocabulary, data included. Rationale (package F1-02 design decision 5, unchanged): no
production deployment exists yet, the destructive path is dev-only, and the plan requires an
honest written rationale over a pretended restore path.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

# The domain vocabulary the CHECK constraint mirrors. Literal SQL on purpose: the migration must not
# import application code, so a domain change that alters these values must produce a new migration.
_OLD_JOB_TYPE_VALUES = "'diagnostic', 'ingest_document', 'delete_document'"
_NEW_JOB_TYPE_VALUES = "'diagnostic', 'ingest_document', 'delete_document', 'correct_document'"

_QUALITY_STATE_VALUES = "'ok', 'partial', 'degraded'"


def upgrade() -> None:
    with op.batch_alter_table("jobs") as batch:
        batch.drop_constraint("ck_jobs_job_type", type_="check")
        batch.create_check_constraint("ck_jobs_job_type", f"job_type IN ({_NEW_JOB_TYPE_VALUES})")

    with op.batch_alter_table("document_versions") as batch:
        batch.add_column(sa.Column("quality_state", sa.String(length=16), nullable=True))
        batch.add_column(sa.Column("quality_reasons", sa.JSON(), nullable=True))
        batch.create_check_constraint(
            "ck_document_versions_quality_state", f"quality_state IN ({_QUALITY_STATE_VALUES})"
        )


def downgrade() -> None:
    with op.batch_alter_table("document_versions") as batch:
        batch.drop_constraint("ck_document_versions_quality_state", type_="check")
        batch.drop_column("quality_reasons")
        batch.drop_column("quality_state")

    with op.batch_alter_table("jobs") as batch:
        batch.drop_constraint("ck_jobs_job_type", type_="check")
        batch.create_check_constraint("ck_jobs_job_type", f"job_type IN ({_OLD_JOB_TYPE_VALUES})")
