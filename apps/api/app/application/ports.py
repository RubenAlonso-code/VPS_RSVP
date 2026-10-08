"""Ports the application layer needs, as protocols.

Protocols rather than abstract base classes: an adapter satisfies a port by having the right methods, so
it does not have to import anything from here to be usable. Conformance is checked by the type checker
at the point where an adapter is handed to a use case, which is the only place it matters.

Every datetime crossing these boundaries is timezone-aware UTC. `Clock.now` is the only source of "now"
in the system: a use case that reads the wall clock itself cannot be tested for expiry without waiting.
"""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from app.domain.identity import PasswordCredential, Session, Tenant, User


class Clock(Protocol):
    """The single source of current time."""

    def now(self) -> datetime:
        """Return the current moment, timezone-aware, in UTC."""
        ...


class IdGenerator(Protocol):
    """Source of opaque external identifiers.

    Opaque means not sequential and not derived from anything: a caller must never be able to infer
    creation order, count, or a neighbour's identifier from one they hold.
    """

    def new_id(self) -> str:
        """Return a new identifier."""
        ...


class PasswordHasher(Protocol):
    """Hashing and verification of account passwords."""

    def hash(self, password: str) -> str:
        """Return an encoded hash for `password`."""
        ...

    def verify(self, password: str, encoded: str) -> bool:
        """Return whether `password` matches `encoded`. Never raises on a malformed hash."""
        ...


class TenantRepository(Protocol):
    """Storage for tenants."""

    def add(self, tenant: Tenant) -> None: ...

    def get(self, tenant_id: str) -> Tenant | None: ...

    def find_by_slug(self, slug: str) -> Tenant | None: ...


class UserRepository(Protocol):
    """Storage for users.

    `find_by_email` is deliberately global rather than tenant-scoped. At this stage an email address
    identifies exactly one account, which keeps login unambiguous without asking the user to choose a
    tenant first. A person belonging to several tenants would need a different model, and is recorded as
    deferred in the package's task document rather than half-implemented here.
    """

    def add(self, user: User) -> None: ...

    def get(self, user_id: str) -> User | None: ...

    def find_by_email(self, email: str) -> User | None: ...

    def list_for_tenant(self, tenant_id: str) -> list[User]: ...


class CredentialRepository(Protocol):
    """Storage for password verifiers.

    Separate from `UserRepository` so that a code path reading users cannot accidentally read a secret,
    and so that listing users never loads one.
    """

    def add(self, credential: PasswordCredential) -> None: ...

    def get_for_user(self, user_id: str) -> PasswordCredential | None: ...

    def save(self, credential: PasswordCredential) -> None: ...


class SessionRepository(Protocol):
    """Storage for sessions."""

    def add(self, session: Session) -> None: ...

    def get(self, session_id: str) -> Session | None: ...

    def save(self, session: Session) -> None:
        """Persist a change to an existing session, used for revocation."""
        ...

    def revoke_all_for_user(self, user_id: str, revoked_at: datetime) -> int:
        """Revoke every active session of a user and return how many were revoked."""
        ...


class AuditLog(Protocol):
    """The only place a denial reason is written.

    Security-relevant refusals are recorded here with their real reason, because a silent denial is
    impossible to investigate. The same reason must never reach a response: `AuditLog` has no method that
    returns anything, which is the structural half of that guarantee.
    """

    def record(
        self,
        *,
        action: str,
        outcome: str,
        reason: str,
        actor_user_id: str | None = None,
        tenant_id: str | None = None,
        request_id: str | None = None,
    ) -> None: ...
