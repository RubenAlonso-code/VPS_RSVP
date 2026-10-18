"""Migration 0012: training plans and session slots (F5-03, ADR 0030).

One active plan per user (supersede happens in the service); slots are unique per
`(plan_id, day_index)` and carry the planned date computed in the plan's timezone. Downgrade drops
the tables — plans are rebuildable by creating a new one, and this is the documented
irreversibility.
"""

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels = None
depends_on = None

_MODES = "'study', 'speed', 'comprehension', 'learning'"
_PLAN_STATUSES = "'active', 'paused', 'archived'"
_SLOT_STATUSES = "'planned', 'completed', 'skipped'"


def upgrade() -> None:
    op.create_table(
        "training_plans",
        sa.Column("plan_id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column(
            "mode",
            sa.String(length=16),
            sa.CheckConstraint(f"mode IN ({_MODES})", name="ck_training_plans_mode"),
            nullable=False,
        ),
        sa.Column("weekly_sessions", sa.Integer(), nullable=False),
        sa.Column("session_minutes", sa.Integer(), nullable=False),
        sa.Column("target_wpm", sa.Integer(), nullable=True),
        sa.Column("language", sa.String(length=35), nullable=True),
        sa.Column("timezone", sa.String(length=64), nullable=False),
        sa.Column("reminder_enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("reminder_time", sa.String(length=5), nullable=True),
        sa.Column(
            "status",
            sa.String(length=16),
            sa.CheckConstraint(f"status IN ({_PLAN_STATUSES})", name="ck_training_plans_status"),
            nullable=False,
        ),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_training_plans_scope", "training_plans", ["tenant_id", "user_id"])

    op.create_table(
        "training_sessions",
        sa.Column("plan_id", sa.Uuid(), sa.ForeignKey("training_plans.plan_id"), primary_key=True),
        sa.Column("day_index", sa.Integer(), primary_key=True),
        sa.Column("planned_date", sa.Date(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=16),
            sa.CheckConstraint(f"status IN ({_SLOT_STATUSES})", name="ck_training_sessions_status"),
            nullable=False,
            server_default="planned",
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_date", sa.Date(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("training_sessions")
    op.drop_table("training_plans")
