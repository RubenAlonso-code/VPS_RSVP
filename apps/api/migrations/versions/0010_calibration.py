"""Migration 0010: calibration runs, trials, and profiles (F5-01, ADR 0028).

One run per (tenant, user, language, domain) is active at a time (single-active supersede happens
in the service); trials are unique per `(run_id, trial_index)` so a retried submission cannot
overwrite history; profiles are unique per scope and carry the protocol version that produced
them. Downgrade drops the tables — calibration evidence is rebuildable by recalibrating, and this
is the documented irreversibility.
"""

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels = None
depends_on = None

_RUN_STATUSES = "'in_progress', 'completed', 'abandoned'"
_PROFILE_STATUSES = "'active', 'insufficient', 'skipped'"


def upgrade() -> None:
    op.create_table(
        "calibration_runs",
        sa.Column("run_id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("language", sa.String(length=35), nullable=False),
        sa.Column("domain", sa.String(length=64), nullable=False),
        sa.Column("seed", sa.String(length=64), nullable=False),
        sa.Column("trial_wpm", sa.JSON(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=16),
            sa.CheckConstraint(f"status IN ({_RUN_STATUSES})", name="ck_calibration_runs_status"),
            nullable=False,
        ),
        sa.Column("policy_version", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_calibration_runs_scope", "calibration_runs", ["tenant_id", "user_id"])

    op.create_table(
        "calibration_trials",
        sa.Column("run_id", sa.Uuid(), sa.ForeignKey("calibration_runs.run_id"), primary_key=True),
        sa.Column("trial_index", sa.Integer(), primary_key=True),
        sa.Column("target_wpm", sa.Integer(), nullable=False),
        sa.Column("effective_wpm", sa.Integer(), nullable=False),
        sa.Column("comprehension", sa.Integer(), nullable=False),
        sa.Column("confidence", sa.Integer(), nullable=False),
        sa.Column("effort", sa.Integer(), nullable=False),
        sa.Column("fatigue", sa.Integer(), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "calibration_profiles",
        sa.Column("tenant_id", sa.Uuid(), sa.ForeignKey("tenants.id"), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), primary_key=True),
        sa.Column("language", sa.String(length=35), primary_key=True),
        sa.Column("domain", sa.String(length=64), primary_key=True),
        sa.Column(
            "status",
            sa.String(length=16),
            sa.CheckConstraint(f"status IN ({_PROFILE_STATUSES})", name="ck_calibration_profiles_status"),
            nullable=False,
        ),
        sa.Column("recommended_low", sa.Integer(), nullable=True),
        sa.Column("recommended_high", sa.Integer(), nullable=True),
        sa.Column("trials_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("usable_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("first_trial_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_trial_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("policy_version", sa.String(length=32), nullable=False),
        sa.Column("computed_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("calibration_profiles")
    op.drop_table("calibration_trials")
    op.drop_table("calibration_runs")
