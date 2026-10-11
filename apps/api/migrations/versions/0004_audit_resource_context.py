"""Audit resource context: what each audit record is about (package F1-05).

Migration-order step 4, additive on the `audit_events` table created in migration 0001. Scope decision
1 of package F1-05: the audit trail gains `resource_type` (the resource vocabulary — `job`, `upload`,
`document` today, so a 32-character bound holds for any near-term member) and `resource_id` (the
opaque external identifier, 64 characters like the `request_id` column it joins).

Schema decisions:

- Both columns are nullable. Pre-0004 records keep their meaning unchanged, and records that are not
  about a single resource (a size-quota denial before an upload row exists, for example) simply leave
  them unset. There is no CHECK constraint on `resource_type` on purpose: it is an open vocabulary
  that grows with the domains, and the column is informational — the action/outcome pair is what the
  trail's queries filter on.
- No data is changed or backfilled: existing rows keep null resource context, which is truthful —
  they were recorded before the trail named resources.

Downgrade drops the two columns. It is destructive in the sense that the context recorded since the
upgrade is lost, but it changes no pre-existing data. Rationale (package F1-02 design decision 5,
unchanged): no production deployment exists yet, the destructive path is dev-only, and the plan
requires an honest written rationale over a pretended restore path.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("audit_events", sa.Column("resource_type", sa.String(length=32), nullable=True))
    op.add_column("audit_events", sa.Column("resource_id", sa.String(length=64), nullable=True))


def downgrade() -> None:
    # Drops the recorded resource context; see the module docstring for the written rationale.
    op.drop_column("audit_events", "resource_id")
    op.drop_column("audit_events", "resource_type")
