"""Runtime adapters: the clock, identifier generation, and identity composition the application uses.

The only dependencies of the identity layer that are not storage. All are ports rather than
module-level calls for the same reason: a use case that reads the wall clock or mints its own
identifiers cannot be tested deterministically, and a use case that knows which store it uses cannot
be composed differently without being rewritten.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import create_engine

from app.adapters.memory.audit import RecordingAuditLog
from app.adapters.memory.identity import (
    FixedClock,
    InMemoryCredentialRepository,
    InMemorySessionRepository,
    InMemoryTenantRepository,
    InMemoryUserRepository,
)
from app.adapters.observability.audit import DatabaseAuditLog, LoggingAuditLog
from app.adapters.security.passwords import Pbkdf2PasswordHasher
from app.adapters.sqlalchemy_repos import (
    SqlAlchemyCredentialRepository,
    SqlAlchemySessionRepository,
    SqlAlchemyTenantRepository,
    SqlAlchemyUserRepository,
)
from app.application.identity import IdentityService


class SystemClock:
    """The real clock, in UTC."""

    def now(self) -> datetime:
        return datetime.now(UTC)


class Uuid4IdGenerator:
    """Random identifiers.

    A version 4 UUID carries no time, no sequence, and no host, so an identifier in a URL reveals nothing
    about when the resource was created or how many exist. Sequential integers would leak both, and a
    version 1 or 7 UUID would leak the creation time. The durable repositories store these values in
    native UUID columns, so this generator is also what makes the storage type correct (package F1-02).
    """

    def new_id(self) -> str:
        return str(uuid4())


def build_identity_service(
    *,
    database_url: str = "",
    audit: LoggingAuditLog | DatabaseAuditLog | RecordingAuditLog | None = None,
    clock: FixedClock | SystemClock | None = None,
    hasher: Pbkdf2PasswordHasher | None = None,
) -> IdentityService:
    """Compose an identity service, durable when `database_url` is set, in-memory otherwise.

    **Durability switches on `database_url`** (package F1-02 design decision 3): when a PostgreSQL URL
    is provided, the SQLAlchemy repositories and the durable audit log are wired behind the same F1-01
    ports the in-memory adapters implement, and state survives a restart. When it is empty (unit
    tests, offline development), the in-memory adapters remain and **nothing survives a restart of the
    process**. The choice lives here and only here, so callers — including `app.main` — pass the
    setting through and do not know which half they got.

    The engine is synchronous with psycopg 3 per ADR 0011: the ports are synchronous, and FastAPI sync
    endpoints run in the threadpool. One engine is created per composition and shared by every
    repository and the audit log, because connection pools are process-level resources.

    Callers that need deterministic time or a recording audit log inject them; the process composition
    uses the system clock, the structured audit logger, and random identifiers.
    """
    identifiers = Uuid4IdGenerator()
    resolved_clock = clock or SystemClock()

    engine = create_engine(database_url) if database_url else None
    return IdentityService(
        tenants=SqlAlchemyTenantRepository(engine) if engine else InMemoryTenantRepository(),
        users=SqlAlchemyUserRepository(engine) if engine else InMemoryUserRepository(),
        credentials=(SqlAlchemyCredentialRepository(engine) if engine else InMemoryCredentialRepository()),
        sessions=SqlAlchemySessionRepository(engine) if engine else InMemorySessionRepository(),
        hasher=hasher or Pbkdf2PasswordHasher(),
        identifiers=identifiers,
        clock=resolved_clock,
        audit=(
            audit
            if audit is not None
            else (DatabaseAuditLog(engine, identifiers, resolved_clock) if engine else LoggingAuditLog())
        ),
    )
