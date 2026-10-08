"""Identity foundation: tenants, users, password_credentials, sessions, audit_events.

Migration-order step 1 (docs/architecture/PLAN_RSVP.md "Data migration order" item 1): tenant, user,
session/credential, consent, and audit foundations. Tables for documents, versions, uploads, object
references, and jobs are deliberately absent here — they arrive with the packages that define their
domains (F1-03/F1-04), in the documented order.

Schema decisions (package F1-02, ADR 0011):

- Every primary key is a native UUID whose value is minted by the application (`IdGenerator` port),
  never by the database. The opacity guarantee — an identifier reveals nothing about creation order,
  count, or neighbours — then has exactly one implementation. Columns therefore carry no
  server_default and no sequence.
- Every user-owned row carries `tenant_id`, the isolation boundary from F1-01, with a foreign key to
  `tenants` and an index so tenant-scoped queries cannot scan other tenants' rows by accident.
- `email` is globally unique, not tenant-scoped: at this stage an address identifies exactly one
  account, which keeps login unambiguous (see the `UserRepository` port for the recorded deferral).
- `password_credentials.user_id` is the primary key, making the user-to-credential relationship
  exactly 1:1 at the storage layer, not merely by convention.
- `role` and `status` are CHECK-constrained to the domain enumerations (`Role`, `UserStatus`), so a
  value that cannot exist in the domain cannot exist in the database either.
- Sessions keep expiry and revocation as separate columns, matching the domain: expiry is a property
  of age, revocation is a decision, and collapsing them would make "when did this end and why"
  unanswerable after the fact.
- `audit_events` is append-only in practice: no code path updates or deletes rows. It is the only
  place a security-relevant denial reason is stored.

Downgrade is destructive: every `downgrade` drops what `upgrade` created, data included. Rationale
(package F1-02 design decision 5): no production deployment exists yet, the destructive path is
dev-only, and the plan requires an honest written rationale over a pretended restore path. Once a
production deployment exists, this rationale must be revisited before any downgrade is run.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

# The domain enumerations these CHECK constraints mirror. Kept in literal SQL here on purpose: the
# migration must not import application code, so a domain change that alters these values must
# produce a new migration, which is exactly the discipline the plan asks for.
_ROLE_VALUES = "'owner', 'admin', 'member', 'reader'"
_STATUS_VALUES = "'active', 'suspended', 'deleted'"


def upgrade() -> None:
    op.create_table(
        "tenants",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("slug", sa.String(length=63), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_tenants"),
        sa.UniqueConstraint("slug", name="uq_tenants_slug"),
    )
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(length=254), nullable=False),
        sa.Column("display_name", sa.String(length=80), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_users"),
        sa.UniqueConstraint("email", name="uq_users_email"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], name="fk_users_tenant_id"),
        sa.CheckConstraint(f"role IN ({_ROLE_VALUES})", name="ck_users_role"),
        sa.CheckConstraint(f"status IN ({_STATUS_VALUES})", name="ck_users_status"),
    )
    op.create_index("ix_users_tenant_id", "users", ["tenant_id"])
    op.create_table(
        "password_credentials",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("encoded_hash", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("user_id", name="pk_password_credentials"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name="fk_password_credentials_user_id"),
    )
    op.create_table(
        "sessions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("consent_version", sa.String(length=63), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_sessions"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name="fk_sessions_user_id"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], name="fk_sessions_tenant_id"),
    )
    op.create_index("ix_sessions_user_id", "sessions", ["user_id"])
    op.create_index("ix_sessions_tenant_id", "sessions", ["tenant_id"])
    op.create_table(
        "audit_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("outcome", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("actor_user_id", sa.Uuid(), nullable=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("request_id", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_audit_events"),
        # Audit rows may describe an actor or tenant that is only being refused access, so both
        # references are nullable; users and tenants are never hard-deleted (status carries that),
        # so a plain foreign key cannot dangle under the domain's own rules.
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], name="fk_audit_events_actor_user_id"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], name="fk_audit_events_tenant_id"),
    )
    op.create_index("ix_audit_events_tenant_id", "audit_events", ["tenant_id"])
    op.create_index("ix_audit_events_actor_user_id", "audit_events", ["actor_user_id"])
    op.create_index("ix_audit_events_created_at", "audit_events", ["created_at"])


def downgrade() -> None:
    # Destructive by design; see the module docstring for the written rationale.
    op.drop_index("ix_audit_events_created_at", table_name="audit_events")
    op.drop_index("ix_audit_events_actor_user_id", table_name="audit_events")
    op.drop_index("ix_audit_events_tenant_id", table_name="audit_events")
    op.drop_table("audit_events")
    op.drop_index("ix_sessions_tenant_id", table_name="sessions")
    op.drop_index("ix_sessions_user_id", table_name="sessions")
    op.drop_table("sessions")
    op.drop_table("password_credentials")
    op.drop_index("ix_users_tenant_id", table_name="users")
    op.drop_table("users")
    op.drop_table("tenants")
