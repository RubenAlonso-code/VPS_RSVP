"""Migration 0011: assessment questions and attempts (F5-02, ADR 0029).

Questions are document-scoped and owner-authored; attempts are server-scored rows that record the
question's quality and scoring rules at score time. Downgrade drops the tables — the bank is
rebuildable from the curated seed and re-answering, and this is the documented irreversibility.
"""

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels = None
depends_on = None

_QUESTION_KINDS = "'multiple_choice', 'ordering', 'matching', 'short_answer'"
_QUESTION_QUALITIES = "'draft', 'reviewed', 'retired'"
_ATTEMPT_STATUSES = "'scored', 'appealed'"


def upgrade() -> None:
    op.create_table(
        "assessment_questions",
        sa.Column("question_id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("document_id", sa.Uuid(), sa.ForeignKey("documents.id"), nullable=False),
        sa.Column("owner_user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column(
            "kind",
            sa.String(length=32),
            sa.CheckConstraint(f"kind IN ({_QUESTION_KINDS})", name="ck_assessment_questions_kind"),
            nullable=False,
        ),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("choices", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("answer", sa.JSON(), nullable=False),
        sa.Column("evidence_node_stable_id", sa.String(length=64), nullable=False),
        sa.Column("evidence_span_start", sa.Integer(), nullable=False),
        sa.Column("evidence_span_end", sa.Integer(), nullable=False),
        sa.Column(
            "quality",
            sa.String(length=16),
            sa.CheckConstraint(f"quality IN ({_QUESTION_QUALITIES})", name="ck_assessment_questions_quality"),
            nullable=False,
        ),
        sa.Column("scoring_version", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_assessment_questions_document", "assessment_questions", ["document_id"])

    op.create_table(
        "assessment_attempts",
        sa.Column("attempt_id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("document_id", sa.Uuid(), sa.ForeignKey("documents.id"), nullable=False),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("question_id", sa.Uuid(), nullable=False),
        sa.Column("answer", sa.JSON(), nullable=False),
        sa.Column("confidence", sa.Integer(), nullable=True),
        sa.Column("correct", sa.Boolean(), nullable=False),
        sa.Column("scoring_version", sa.String(length=32), nullable=False),
        sa.Column(
            "question_quality",
            sa.String(length=16),
            sa.CheckConstraint(
                f"question_quality IN ({_QUESTION_QUALITIES})",
                name="ck_assessment_attempts_quality",
            ),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.String(length=16),
            sa.CheckConstraint(f"status IN ({_ATTEMPT_STATUSES})", name="ck_assessment_attempts_status"),
            nullable=False,
            server_default="scored",
        ),
        sa.Column("appeal_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_assessment_attempts_document", "assessment_attempts", ["document_id"])


def downgrade() -> None:
    op.drop_table("assessment_attempts")
    op.drop_table("assessment_questions")
