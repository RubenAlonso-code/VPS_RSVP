"""Migration 0008: reading sessions, positions, and the append-only event store (F3-04).

`reading_events` is append-only by design: there is no UPDATE path in code, the PK is the
client-generated event id (so retried batches are idempotent), and `(device_id, seq)` is unique
(so per-device dedup is a database guarantee). The downgrade drops the tables — the event store is
not preserved through downgrade by design, and this is the documented irreversibility.
"""

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels = None
depends_on = None

_EVENT_TYPES = "'playback_started', 'playback_paused', 'playback_ended', 'seek', 'position_report', 'mode_switch'"
_MODES = "'traditional', 'rsvp'"


def upgrade() -> None:
    op.create_table(
        "reading_sessions",
        sa.Column("session_id", sa.Uuid(), primary_key=True),
        sa.Column("document_id", sa.Uuid(), sa.ForeignKey("documents.id"), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("device_id", sa.String(length=128), nullable=False),
        sa.Column(
            "mode",
            sa.String(length=16),
            sa.CheckConstraint(f"mode IN ({_MODES})", name="ck_reading_sessions_mode"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_reading_sessions_document", "reading_sessions", ["document_id"])
    op.create_index("ix_reading_sessions_tenant", "reading_sessions", ["tenant_id"])

    op.create_table(
        "reading_positions",
        sa.Column("document_id", sa.Uuid(), sa.ForeignKey("documents.id"), primary_key=True),
        sa.Column("device_id", sa.String(length=128), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("node_stable_id", sa.String(length=64), nullable=False),
        sa.Column("token_ordinal", sa.Integer(), nullable=False),
        sa.Column(
            "mode",
            sa.String(length=16),
            sa.CheckConstraint(f"mode IN ({_MODES})", name="ck_reading_positions_mode"),
            nullable=False,
        ),
        sa.Column("detail", sa.JSON(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_reading_positions_tenant", "reading_positions", ["tenant_id"])

    op.create_table(
        "reading_events",
        sa.Column("event_id", sa.Uuid(), primary_key=True),
        sa.Column("document_id", sa.Uuid(), sa.ForeignKey("documents.id"), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("device_id", sa.String(length=128), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column(
            "type",
            sa.String(length=32),
            sa.CheckConstraint(f"type IN ({_EVENT_TYPES})", name="ck_reading_events_type"),
            nullable=False,
        ),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("version", sa.Integer(), nullable=True),
        sa.Column("is_late", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.UniqueConstraint("device_id", "seq", name="uq_reading_events_device_seq"),
    )
    op.create_index("ix_reading_events_document", "reading_events", ["document_id"])
    op.create_index("ix_reading_events_session", "reading_events", ["session_id"])


def downgrade() -> None:
    op.drop_table("reading_events")
    op.drop_table("reading_positions")
    op.drop_table("reading_sessions")
