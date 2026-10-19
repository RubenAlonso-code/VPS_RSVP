"""Migration 0016: the `enrich_document` job type (F7-03, ADR 0040).

Grounded enrichment rides the existing jobs infrastructure (D6): a new `JobType` member, a new
per-type queue, and the job-vocabulary CHECK widened by the same batch-recreate pattern the
`0015` migration used — literal SQL on purpose, because the migration must not import application
code. No new table: enrichment artifacts are keyed documents in the artifact store.
"""

from alembic import op

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels = None
depends_on = None

_OLD_JOB_TYPE_VALUES = (
    "'diagnostic', 'ingest_document', 'delete_document', 'correct_document', 'export_activity', 'nlp_features'"
)
_NEW_JOB_TYPE_VALUES = (
    "'diagnostic', 'ingest_document', 'delete_document', 'correct_document', "
    "'export_activity', 'nlp_features', 'enrich_document'"
)


def upgrade() -> None:
    with op.batch_alter_table("jobs") as batch:
        batch.drop_constraint("ck_jobs_job_type", type_="check")
        batch.create_check_constraint("ck_jobs_job_type", f"job_type IN ({_NEW_JOB_TYPE_VALUES})")


def downgrade() -> None:
    with op.batch_alter_table("jobs") as batch:
        batch.drop_constraint("ck_jobs_job_type", type_="check")
        batch.create_check_constraint("ck_jobs_job_type", f"job_type IN ({_OLD_JOB_TYPE_VALUES})")
