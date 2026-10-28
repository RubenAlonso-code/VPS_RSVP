"""In-memory repositories for identity.

Not a production store: nothing here is durable, and every dictionary is unbounded. They exist so the
identity use cases can be tested against a real implementation of their ports.

Duplicate identifiers and duplicate emails raise `ValueError` rather than being silently overwritten. In
an in-memory store that would be a test bug, and a silent overwrite is the kind of test bug that makes a
suite pass while the code is wrong.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from app.domain.identity import PasswordCredential, Session, Tenant, User


class InMemoryTenantRepository:
    """Tenants by identifier and by slug."""

    def __init__(self) -> None:
        self._by_id: dict[str, Tenant] = {}
        self._by_slug: dict[str, str] = {}

    def add(self, tenant: Tenant) -> None:
        if tenant.id in self._by_id:
            raise ValueError(f"tenant {tenant.id} already exists")
        if tenant.slug in self._by_slug:
            raise ValueError(f"tenant slug {tenant.slug} already exists")
        self._by_id[tenant.id] = tenant
        self._by_slug[tenant.slug] = tenant.id

    def get(self, tenant_id: str) -> Tenant | None:
        return self._by_id.get(tenant_id)

    def find_by_slug(self, slug: str) -> Tenant | None:
        tenant_id = self._by_slug.get(slug)
        return self._by_id.get(tenant_id) if tenant_id is not None else None


class InMemoryUserRepository:
    """Users by identifier and by globally unique email."""

    def __init__(self) -> None:
        self._by_id: dict[str, User] = {}
        self._by_email: dict[str, str] = {}

    def add(self, user: User) -> None:
        if user.id in self._by_id:
            raise ValueError(f"user {user.id} already exists")
        if user.email in self._by_email:
            raise ValueError(f"email {user.email} already exists")
        self._by_id[user.id] = user
        self._by_email[user.email] = user.id

    def get(self, user_id: str) -> User | None:
        return self._by_id.get(user_id)

    def find_by_email(self, email: str) -> User | None:
        user_id = self._by_email.get(email)
        return self._by_id.get(user_id) if user_id is not None else None

    def list_for_tenant(self, tenant_id: str) -> list[User]:
        return [user for user in self._by_id.values() if user.tenant_id == tenant_id]


class InMemoryCredentialRepository:
    """Password verifiers by user identifier."""

    def __init__(self) -> None:
        self._by_user: dict[str, PasswordCredential] = {}

    def add(self, credential: PasswordCredential) -> None:
        if credential.user_id in self._by_user:
            raise ValueError(f"credential for {credential.user_id} already exists")
        self._by_user[credential.user_id] = credential

    def get_for_user(self, user_id: str) -> PasswordCredential | None:
        return self._by_user.get(user_id)

    def save(self, credential: PasswordCredential) -> None:
        self._by_user[credential.user_id] = credential


class InMemorySessionRepository:
    """Sessions by identifier and by token hash; the plaintext token is never stored."""

    def __init__(self) -> None:
        self._by_id: dict[str, Session] = {}
        self._by_token_hash: dict[str, Session] = {}

    def add(self, session: Session) -> None:
        if session.id in self._by_id:
            raise ValueError(f"session {session.id} already exists")
        self._by_id[session.id] = session
        self._by_token_hash[session.token_hash] = session

    def get_by_token_hash(self, token_hash: str) -> Session | None:
        return self._by_token_hash.get(token_hash)

    def save(self, session: Session) -> None:
        self._by_id[session.id] = session
        self._by_token_hash[session.token_hash] = session

    def revoke_all_for_user(self, user_id: str, revoked_at: datetime) -> int:
        revoked = 0
        for session_id, session in list(self._by_id.items()):
            if session.user_id == user_id and session.revoked_at is None:
                revoked_session = Session(
                    id=session.id,
                    user_id=session.user_id,
                    tenant_id=session.tenant_id,
                    created_at=session.created_at,
                    expires_at=session.expires_at,
                    revoked_at=revoked_at,
                    consent_version=session.consent_version,
                    token_hash=session.token_hash,
                )
                self._by_id[session_id] = revoked_session
                self._by_token_hash[session.token_hash] = revoked_session
                revoked += 1
        return revoked


class FixedClock:
    """A clock the test moves.

    Session expiry, revocation windows, and token lifetimes are all questions about time passing, so a
    test that cannot move the clock either does not test them or sleeps through them. This one is moved
    explicitly and does nothing else.
    """

    def __init__(self, start: datetime) -> None:
        if start.tzinfo is None:
            raise ValueError("the fixed clock requires a timezone-aware start")
        self._now = start

    def now(self) -> datetime:
        return self._now

    def advance(self, delta: timedelta) -> None:
        """Move the clock forward."""
        self._now += delta

    def set(self, moment: datetime) -> None:
        """Set the clock to an absolute moment."""
        if moment.tzinfo is None:
            raise ValueError("the fixed clock requires a timezone-aware moment")
        self._now = moment


class CountingIdGenerator:
    """A predictable identifier generator for tests.

    Predictable on purpose: an assertion about "the session that was just created" is clearer when the
    identifier is knowable, and these values never leave a test process.
    """

    def __init__(self, prefix: str = "id") -> None:
        self._prefix = prefix
        self._count = 0

    def new_id(self) -> str:
        self._count += 1
        return f"{self._prefix}-{self._count:04d}"
