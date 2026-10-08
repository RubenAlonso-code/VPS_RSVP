"""Runtime adapters: the clock and identifier generation the application actually uses.

The only two dependencies of the identity layer that are not storage. Both are trivial, and both are
ports rather than module-level calls for the same reason: a use case that reads the wall clock or mints
its own identifiers cannot be tested deterministically.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from app.adapters.memory.audit import RecordingAuditLog
from app.adapters.memory.identity import (
    FixedClock,
    InMemoryCredentialRepository,
    InMemorySessionRepository,
    InMemoryTenantRepository,
    InMemoryUserRepository,
)
from app.adapters.observability.audit import LoggingAuditLog
from app.adapters.security.passwords import Pbkdf2PasswordHasher
from app.application.identity import IdentityService


class SystemClock:
    """The real clock, in UTC."""

    def now(self) -> datetime:
        return datetime.now(UTC)


class Uuid4IdGenerator:
    """Random identifiers.

    A version 4 UUID carries no time, no sequence, and no host, so an identifier in a URL reveals nothing
    about when the resource was created or how many exist. Sequential integers would leak both, and a
    version 1 or 7 UUID would leak the creation time.
    """

    def new_id(self) -> str:
        return str(uuid4())


def build_identity_service(
    *,
    audit: LoggingAuditLog | RecordingAuditLog | None = None,
    clock: FixedClock | SystemClock | None = None,
    hasher: Pbkdf2PasswordHasher | None = None,
) -> IdentityService:
    """Compose an identity service from in-memory adapters and the real runtime ones.

    **Sessions created here do not survive a restart of the process.** Durability arrives with the
    PostgreSQL repositories of F1-02; this composition exists so that the security boundary is real,
    exercisable, and testable before persistence, which is the order the plan's dependency graph
    dictates. Callers that need deterministic time or a recording audit log inject them; the process
    composition uses the system clock and the structured audit logger.
    """
    return IdentityService(
        tenants=InMemoryTenantRepository(),
        users=InMemoryUserRepository(),
        credentials=InMemoryCredentialRepository(),
        sessions=InMemorySessionRepository(),
        hasher=hasher or Pbkdf2PasswordHasher(),
        identifiers=Uuid4IdGenerator(),
        clock=clock or SystemClock(),
        audit=audit or LoggingAuditLog(),
    )
