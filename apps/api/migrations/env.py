"""Alembic migration environment (package F1-02).

Reads the connection from the `DATABASE_URL` environment variable rather than from alembic.ini, so
secrets never live in a tracked file and Compose remains the single source of connection truth.

The engine is synchronous (psycopg 3) per ADR 0011: the F1-01 repository ports are synchronous, and
migrations run inside the API container where nothing needs an async loop.

Only migration-order step 1 is modelled here: tenants, users, password_credentials, sessions, and
audit_events. Tables for documents, versions, uploads, and jobs arrive with the packages that define
their domains (F1-03/F1-04) — a table without a domain is speculation (lesson of F0-03).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# Make the API package importable regardless of the working directory alembic was started from
# (the container runs from /app, so this is redundant there; it is not redundant elsewhere).
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from alembic import context
from app.adapters.sqlalchemy_repos import Base
from sqlalchemy import create_engine

REQUIRED_URL_PREFIX = "postgresql+psycopg://"


def _database_url() -> str:
    """Return the validated `DATABASE_URL`, failing loudly when it is absent or on the wrong driver."""
    url = os.environ.get("DATABASE_URL", "")
    if not url:
        raise RuntimeError(
            "DATABASE_URL is not set; migrations refuse to guess a database. Set it in .env"
            " (Compose populates it) before running alembic."
        )
    if not url.startswith(REQUIRED_URL_PREFIX):
        raise RuntimeError(
            f"DATABASE_URL must use the sync psycopg driver ({REQUIRED_URL_PREFIX}...), per ADR 0011;"
            f" got a URL starting with {url.split('://', 1)[0] + '://' if '://' in url else url!r}."
            " The legacy postgresql+asyncpg:// scheme was replaced when the durable repositories"
            " landed (package F1-02)."
        )
    return url


def run_migrations_online() -> None:
    """Run migrations against a live database over a synchronous engine."""
    engine = create_engine(_database_url())
    with engine.connect() as connection:
        # Column-type comparison is always on in Alembic >= 1.12, so no compare_type flag is passed.
        context.configure(connection=connection, target_metadata=Base.metadata)
        with context.begin_transaction():
            context.run_migrations()


def run_migrations_offline() -> None:
    """Emit SQL to stdout without a database connection (`alembic upgrade head --sql`)."""
    context.configure(
        url=_database_url(),
        target_metadata=Base.metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
