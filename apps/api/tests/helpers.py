"""Tenant-aware test helpers (package F1-01).

The plan asks for "tenant-aware test helpers" as a deliverable, and this is what that means in practice:
a way to build two isolated tenants in three lines, so that a cross-tenant test is cheaper to write than
to skip.

The hasher is constructed with a low iteration count and that is deliberate — a suite that spends a
minute hashing passwords is a suite people stop running. One test asserts that the production default was
not lowered to achieve it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.adapters.memory.audit import RecordingAuditLog
from app.adapters.memory.identity import (
    CountingIdGenerator,
    FixedClock,
    InMemoryCredentialRepository,
    InMemorySessionRepository,
    InMemoryTenantRepository,
    InMemoryUserRepository,
)
from app.adapters.security.passwords import Pbkdf2PasswordHasher
from app.application.identity import DEFAULT_SESSION_TTL, IdentityService, RegisteredAccount
from app.domain.authorization import Actor
from app.domain.identity import Session

BASE_TIME = datetime(2026, 10, 8, 12, 0, tzinfo=UTC)
TEST_ITERATIONS = 1_000

DEFAULT_PASSWORD = "correct horse battery staple"


@dataclass
class IdentityHarness:
    """An identity service wired to in-memory adapters and a movable clock."""

    service: IdentityService
    tenants: InMemoryTenantRepository
    users: InMemoryUserRepository
    credentials: InMemoryCredentialRepository
    sessions: InMemorySessionRepository
    clock: FixedClock
    audit: RecordingAuditLog
    hasher: Pbkdf2PasswordHasher

    def register(
        self,
        *,
        email: str = "owner@example.invalid",
        display_name: str = "Owner",
        password: str = DEFAULT_PASSWORD,
        tenant_slug: str = "acme",
        request_id: str | None = None,
    ) -> RegisteredAccount:
        """Register an account with sensible defaults."""
        return self.service.register(
            email=email,
            display_name=display_name,
            password=password,
            tenant_slug=tenant_slug,
            request_id=request_id,
        )

    def login(
        self,
        *,
        email: str = "owner@example.invalid",
        password: str = DEFAULT_PASSWORD,
        request_id: str | None = None,
    ) -> Session:
        """Authenticate with sensible defaults."""
        return self.service.authenticate(email=email, password=password, request_id=request_id)

    def actor_for(self, session: Session) -> Actor:
        """Resolve the actor behind a session."""
        return self.service.resolve_actor(session_id=session.token)


def build_harness(
    *,
    start: datetime = BASE_TIME,
    session_ttl: timedelta = DEFAULT_SESSION_TTL,
    iterations: int = TEST_ITERATIONS,
) -> IdentityHarness:
    """Build a harness with in-memory adapters."""
    tenants = InMemoryTenantRepository()
    users = InMemoryUserRepository()
    credentials = InMemoryCredentialRepository()
    sessions = InMemorySessionRepository()
    clock = FixedClock(start)
    audit = RecordingAuditLog()
    hasher = Pbkdf2PasswordHasher(iterations=iterations)

    service = IdentityService(
        tenants=tenants,
        users=users,
        credentials=credentials,
        sessions=sessions,
        hasher=hasher,
        identifiers=CountingIdGenerator(),
        clock=clock,
        audit=audit,
        session_ttl=session_ttl,
    )
    return IdentityHarness(
        service=service,
        tenants=tenants,
        users=users,
        credentials=credentials,
        sessions=sessions,
        clock=clock,
        audit=audit,
        hasher=hasher,
    )


@dataclass
class TwoTenantFixture:
    """Two isolated tenants, each with an account, a session, and a resolved actor."""

    harness: IdentityHarness
    first_account: RegisteredAccount
    first_session: Session
    first_actor: Actor
    second_account: RegisteredAccount
    second_session: Session
    second_actor: Actor


def build_two_tenants(
    *,
    session_ttl: timedelta = DEFAULT_SESSION_TTL,
) -> TwoTenantFixture:
    """Build a harness holding two isolated tenants, with a live session for each.

    This is what a cross-tenant test needs: two real accounts, in two real tenants, each with a real
    session, so a rule is tested against something other than a fabricated identifier.
    """
    harness = build_harness(session_ttl=session_ttl)
    first_account = harness.register(email="first@example.invalid", tenant_slug="first-tenant")
    second_account = harness.register(email="second@example.invalid", tenant_slug="second-tenant")

    first_session = harness.login(email="first@example.invalid")
    second_session = harness.login(email="second@example.invalid")

    fixture = TwoTenantFixture(
        harness=harness,
        first_account=first_account,
        first_session=first_session,
        first_actor=harness.actor_for(first_session),
        second_account=second_account,
        second_session=second_session,
        second_actor=harness.actor_for(second_session),
    )

    # Guard the helper itself: a test built on a mistaken premise is worse than no test, and every
    # cross-tenant assertion in the suite rests on these being genuinely different.
    assert fixture.first_actor.tenant_id != fixture.second_actor.tenant_id
    assert fixture.first_actor.user_id != fixture.second_actor.user_id
    return fixture
