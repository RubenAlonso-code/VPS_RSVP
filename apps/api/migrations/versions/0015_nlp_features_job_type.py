"""Migration 0015: the `nlp_features` job type (F7-02, ADR 0039).

Feature extraction rides the existing jobs infrastructure (D5): a new `JobType` member, a new
per-type queue, and the job-vocabulary CHECK widened by the same batch-recreate pattern the
`0013` migration used — literal SQL on purpose, because the migration must not import
application code. No new table: artifacts are keyed documents in the feature-artifact store.
"""

from alembic import op

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels = None
depends_on = None

_OLD_JOB_TYPE_VALUES = "'diagnostic', 'ingest_document', 'delete_document', 'correct_document', 'export_activity'"
_NEW_JOB_TYPE_VALUES = (
    "'diagnostic', 'ingest_document', 'delete_document', 'correct_document', 'export_activity', 'nlp_features'"
)


def upgrade() -> None:
    with op.batch_alter_table("jobs") as batch:
        batch.drop_constraint("ck_jobs_job_type", type_="check")
        batch.create_check_constraint("ck_jobs_job_type", f"job_type IN ({_NEW_JOB_TYPE_VALUES})")


def downgrade() -> None:
    with op.batch_alter_table("jobs") as batch:
        batch.drop_constraint("ck_jobs_job_type", type_="check")
        batch.create_check_constraint("ck_jobs_job_type", f"job_type IN ({_OLD_JOB_TYPE_VALUES})")
