"""Migration 0017: sessions store only the SHA-256 of the presented token.

CHECK.md section-1 security finding (2026-10-28): the `rsvp_session` cookie value was literally
`sessions.id`, so anyone who read the database or a backup held live sessions. From now on the
session row keeps `id` as an internal identifier and a `token_hash` column; the cookie carries a
random token whose hash is the only thing stored.

Backfill: existing rows hash their own id (`sha256(id::text)`), which matches the application's
`hashlib.sha256(token.encode()).hexdigest()` — the id was the presented token before this change,
so cookies already in browsers keep working across the deploy. New sessions get a random token
distinct from the row id, and presenting the row id no longer authenticates.
"""

import sqlalchemy as sa
from alembic import op

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("sessions", sa.Column("token_hash", sa.String(length=64), nullable=True))
    # Literal SQL on purpose: the backfill must not import application code, matching the
    # batch-recreate pattern earlier migrations used for computed values.
    op.execute("UPDATE sessions SET token_hash = encode(sha256(id::text::bytea), 'hex')")
    op.alter_column("sessions", "token_hash", nullable=False)
    op.create_index("ix_sessions_token_hash", "sessions", ["token_hash"], unique=True)


def downgrade() -> None:
    # The plaintext tokens are gone by design: downgrade drops the hash column, and every session
    # issued before the downgrade becomes unresolvable (users re-login).
    op.drop_index("ix_sessions_token_hash", table_name="sessions")
    op.drop_column("sessions", "token_hash")
