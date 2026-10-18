"""Migration 0014: record the question version on attempts (cleanup P1 item 5).

ADR 0029 D2 promises reproducible scoring: an attempt says which rules produced it. The rules
include the question's bank version, so a later edit of the same question cannot silently change
what old attempts mean. Nullable: attempts written before this column exist carry no claim.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014_assessment_question_version"
down_revision: str | None = "0013_exports"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("assessment_attempts", sa.Column("question_version", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("assessment_attempts", "question_version")
