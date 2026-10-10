"""Jobs: the authoritative state of asynchronous work (package F1-04).

Migration-order step 3, the jobs half that migration 0002 deliberately deferred to this package. The
table is the source of truth for job state (package scope decision 1): Celery's result backend is a
transport detail, and every lifecycle decision — claim, complete, fail, retry, cancel, dead-letter —
is made against and recorded in this table.

Schema decisions (continuing migrations 0001/0002's conventions, ADR 0011):

- The primary key is a native UUID minted by the application (`IdGenerator` port), no `server_default`,
  no sequence: the opacity guarantee keeps exactly one implementation.
- `tenant_id` is nullable with a foreign key to `tenants` and an index, because system jobs (a
  lifecycle sweep with no acting user) belong to no tenant, while user-initiated jobs always carry
  theirs.
- `job_type` is CHECK-constrained to the `JobType` vocabulary ('diagnostic' today), and `status` to
  `JobStatus` ('queued', 'running', 'succeeded', 'failed', 'cancelled', 'dead'), so a value that cannot
  exist in the domain cannot exist in the database either. A new type or status is a domain change and
  produces a new migration, exactly as the upload vocabulary did.
- A composite unique index on `(job_type, idempotency_key)` is the storage half of enqueue idempotency
  (package scope decision 2): duplicate enqueues and duplicate broker deliveries collapse onto one row,
  and the index — not the service's lookup — is what makes that trustworthy when two callers race.
- `attempts` counts recorded failed attempts and `max_attempts` is the per-job ceiling after which the
  job lands in `dead`, the explicit dead-letter state (package scope decision 4): jobs stop in
  PostgreSQL, never in a broker-side retry queue.
- `correlation_id` carries the propagated request id (64 characters, matching the audit request column),
  so logs and audit records tie back to the caller across the process boundary.
- `started_at` and `finished_at` record the guarded transitions' timing; `last_error` keeps a bounded,
  single-line version of the most recent failure message (full text belongs to the worker's logs,
  correlated by id).
- `status` is indexed for the worker/operations scans that look for claimable and stuck jobs;
  `tenant_id` for tenant-scoped reads.

Downgrade is destructive: every `downgrade` drops what `upgrade` created, data included. Rationale
(package F1-02 design decision 5, unchanged): no production deployment exists yet, the destructive path
is dev-only, and the plan requires an honest written rationale over a pretended restore path. Once a
production deployment exists, this rationale must be revisited before any downgrade is run.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

# The domain vocabularies the CHECK constraints mirror. Literal SQL on purpose: the migration must not
# import application code, so a domain change that alters these values must produce a new migration.
_JOB_TYPE_VALUES = "'diagnostic'"
_JOB_STATUS_VALUES = "'queued', 'running', 'succeeded', 'failed', 'cancelled', 'dead'"


def upgrade() -> None:
    op.create_table(
        "jobs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("job_type", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("correlation_id", sa.String(length=64), nullable=True),
        sa.Column("idempotency_key", sa.String(length=200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_jobs"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], name="fk_jobs_tenant_id"),
        sa.CheckConstraint(f"job_type IN ({_JOB_TYPE_VALUES})", name="ck_jobs_job_type"),
        sa.CheckConstraint(f"status IN ({_JOB_STATUS_VALUES})", name="ck_jobs_status"),
    )
    # The storage half of enqueue idempotency: one (job_type, idempotency_key) pair is exactly one row,
    # enforced here so the service's collapse-on-duplicate is trustworthy under concurrency.
    op.create_index("uq_jobs_type_idempotency", "jobs", ["job_type", "idempotency_key"], unique=True)
    op.create_index("ix_jobs_tenant_id", "jobs", ["tenant_id"])
    op.create_index("ix_jobs_status", "jobs", ["status"])


def downgrade() -> None:
    # Destructive by design; see the module docstring for the written rationale.
    op.drop_index("ix_jobs_status", table_name="jobs")
    op.drop_index("ix_jobs_tenant_id", table_name="jobs")
    op.drop_index("uq_jobs_type_idempotency", table_name="jobs")
    op.drop_table("jobs")
