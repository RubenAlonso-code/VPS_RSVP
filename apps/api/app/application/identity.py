"""Identity use cases.

Everything an account does before it can own a resource: register, authenticate, resolve an actor,
revoke. The security-relevant behaviour lives in two places: the domain policy decides what an actor may
do, and this module decides who the actor is. Neither asks the transport for help.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta

from app.application.ports import (
    AuditLog,
    Clock,
    CredentialRepository,
    IdGenerator,
    PasswordHasher,
    SessionRepository,
    TenantRepository,
    UserRepository,
)
from app.domain.authorization import Actor
from app.domain.errors import AccountAlreadyExists, AuthenticationFailed, InvalidValue
from app.domain.identity import (
    CONSENT_VERSION,
    PasswordCredential,
    Role,
    Session,
    Tenant,
    User,
    UserStatus,
    normalize_display_name,
    normalize_email,
    normalize_slug,
    session_token_hash,
)

logger = logging.getLogger(__name__)

DEFAULT_SESSION_TTL = timedelta(hours=12)

# A password longer than this is not a password. The bound exists so that a request carrying a megabyte
# of "password" is refused before it reaches the hasher, not to protect the hasher's cost, which does not
# depend on input length.
MIN_PASSWORD_LENGTH = 10
MAX_PASSWORD_LENGTH = 1024

# The password the timing-equalisation hash is built from. It never matches a real credential: its only
# purpose is to give the unknown-account path something to verify against.
_TIMING_EQUALISATION_PASSWORD = "not-a-real-password-timing-equalisation-only"


@dataclass(frozen=True, slots=True)
class RegisteredAccount:
    """What registration produced."""

    tenant: Tenant
    user: User


class IdentityService:
    """Account, session, and actor resolution."""

    def __init__(
        self,
        *,
        tenants: TenantRepository,
        users: UserRepository,
        credentials: CredentialRepository,
        sessions: SessionRepository,
        hasher: PasswordHasher,
        identifiers: IdGenerator,
        clock: Clock,
        audit: AuditLog,
        session_ttl: timedelta = DEFAULT_SESSION_TTL,
    ) -> None:
        self._tenants = tenants
        self._users = users
        self._credentials = credentials
        self._sessions = sessions
        self._hasher = hasher
        self._identifiers = identifiers
        self._clock = clock
        self._audit = audit
        self._session_ttl = session_ttl

        # Computed once, at construction, so that authenticating an unknown account costs roughly the
        # same as authenticating a known one with the wrong password. Returning early on an unknown
        # account is the classic way a login endpoint tells an attacker which addresses exist.
        self._timing_hash = hasher.hash(_TIMING_EQUALISATION_PASSWORD)

    # ------------------------------------------------------------------ registration

    def register(
        self,
        *,
        email: str,
        display_name: str,
        password: str,
        tenant_slug: str,
        request_id: str | None = None,
    ) -> RegisteredAccount:
        """Create a tenant and its first user, who owns it.

        Raises `AccountAlreadyExists` when the address is taken. See that class for why registration
        enumerates addresses at this stage and what would be needed to close it.
        """
        normalized_email = normalize_email(email)
        normalized_name = normalize_display_name(display_name)
        normalized_slug = normalize_slug(tenant_slug)
        self._assert_password_acceptable(password)

        if self._users.find_by_email(normalized_email) is not None:
            self._audit.record(
                action="register",
                outcome="denied",
                reason="email already registered",
                request_id=request_id,
            )
            raise AccountAlreadyExists("an account already exists for this address")

        if self._tenants.find_by_slug(normalized_slug) is not None:
            raise AccountAlreadyExists("that tenant identifier is taken")

        now = self._clock.now()
        tenant = Tenant(id=self._identifiers.new_id(), slug=normalized_slug, created_at=now)
        user = User(
            id=self._identifiers.new_id(),
            tenant_id=tenant.id,
            email=normalized_email,
            display_name=normalized_name,
            role=Role.OWNER,
            status=UserStatus.ACTIVE,
            created_at=now,
        )

        self._tenants.add(tenant)
        self._users.add(user)
        self._credentials.add(
            PasswordCredential(
                user_id=user.id,
                encoded_hash=self._hasher.hash(password),
                created_at=now,
                updated_at=now,
            )
        )
        self._audit.record(
            action="register",
            outcome="allowed",
            reason="new account and tenant created",
            actor_user_id=user.id,
            tenant_id=tenant.id,
            request_id=request_id,
        )
        return RegisteredAccount(tenant=tenant, user=user)

    # ------------------------------------------------------------------ authentication

    def authenticate(self, *, email: str, password: str, request_id: str | None = None) -> Session:
        """Verify credentials and start a session.

        Every failure raises the same `AuthenticationFailed`: unknown account, wrong password, suspended
        account, deleted account, malformed address. The caller cannot tell them apart, and the response
        time does not either.
        """
        try:
            normalized_email = normalize_email(email)
        except InvalidValue:
            # A malformed address is an authentication failure like any other. Reporting it as a
            # validation error would distinguish "this address is not even well formed" from "this
            # address is not registered", which is a signal an attacker can use.
            self._hasher.verify(password, self._timing_hash)
            self._audit.record(
                action="authenticate", outcome="denied", reason="malformed address", request_id=request_id
            )
            raise AuthenticationFailed() from None

        user = self._users.find_by_email(normalized_email)
        if user is None:
            self._hasher.verify(password, self._timing_hash)
            self._audit.record(action="authenticate", outcome="denied", reason="unknown account", request_id=request_id)
            raise AuthenticationFailed()

        credential = self._credentials.get_for_user(user.id)
        # A user without a credential is an inconsistent state, not a reason to skip verification:
        # verifying against the timing hash keeps the outcome and the cost identical to a wrong password.
        encoded = credential.encoded_hash if credential is not None else self._timing_hash
        if not self._hasher.verify(password, encoded):
            self._audit.record(
                action="authenticate",
                outcome="denied",
                reason="wrong password",
                actor_user_id=user.id,
                tenant_id=user.tenant_id,
                request_id=request_id,
            )
            raise AuthenticationFailed()

        if not user.is_active:
            self._audit.record(
                action="authenticate",
                outcome="denied",
                reason=f"account status is {user.status}",
                actor_user_id=user.id,
                tenant_id=user.tenant_id,
                request_id=request_id,
            )
            raise AuthenticationFailed()

        now = self._clock.now()
        token = self._identifiers.new_id()
        session = Session(
            id=self._identifiers.new_id(),
            user_id=user.id,
            tenant_id=user.tenant_id,
            created_at=now,
            expires_at=now + self._session_ttl,
            revoked_at=None,
            consent_version=CONSENT_VERSION,
            token_hash=session_token_hash(token),
            token=token,
        )
        self._sessions.add(session)
        self._audit.record(
            action="authenticate",
            outcome="allowed",
            reason="credentials verified",
            actor_user_id=user.id,
            tenant_id=user.tenant_id,
            request_id=request_id,
        )
        return session

    # ------------------------------------------------------------------ actor resolution

    def resolve_actor(self, *, session_id: str | None, request_id: str | None = None) -> Actor:
        """Resolve a session identifier into an actor.

        Raises `AuthenticationFailed` for an absent, unknown, expired, revoked, or inconsistent session,
        all with the same error. There is no path that reports *why* a session did not resolve.
        """
        if not session_id:
            raise AuthenticationFailed()

        session = self._sessions.get_by_token_hash(session_token_hash(session_id))
        if session is None:
            self._audit.record(
                action="resolve_actor", outcome="denied", reason="unknown session", request_id=request_id
            )
            raise AuthenticationFailed()

        now = self._clock.now()
        if session.revoked_at is not None:
            self._audit.record(
                action="resolve_actor",
                outcome="denied",
                reason="revoked session",
                actor_user_id=session.user_id,
                tenant_id=session.tenant_id,
                request_id=request_id,
            )
            raise AuthenticationFailed()

        if not session.is_valid_at(now):
            self._audit.record(
                action="resolve_actor",
                outcome="denied",
                reason="expired session",
                actor_user_id=session.user_id,
                tenant_id=session.tenant_id,
                request_id=request_id,
            )
            raise AuthenticationFailed()

        user = self._users.get(session.user_id)
        if user is None or not user.is_active:
            self._audit.record(
                action="resolve_actor",
                outcome="denied",
                reason="session holder is not usable",
                actor_user_id=session.user_id,
                tenant_id=session.tenant_id,
                request_id=request_id,
            )
            raise AuthenticationFailed()

        if user.tenant_id != session.tenant_id:
            # Inconsistent state between a session and its holder. Treated as an authentication failure
            # rather than an internal error, because the safe answer is to trust neither.
            self._audit.record(
                action="resolve_actor",
                outcome="denied",
                reason="session tenant does not match user tenant",
                actor_user_id=user.id,
                tenant_id=session.tenant_id,
                request_id=request_id,
            )
            raise AuthenticationFailed()

        tenant = self._tenants.get(user.tenant_id)
        return Actor(
            user_id=user.id,
            tenant_id=user.tenant_id,
            role=user.role,
            email=user.email,
            display_name=user.display_name,
            tenant_slug=tenant.slug if tenant is not None else None,
        )

    # ------------------------------------------------------------------ revocation

    def revoke_session(self, *, session_id: str, request_id: str | None = None) -> None:
        """Revoke one session. Revoking an unknown session is not an error.

        Reporting "no such session" would let a caller probe which identifiers are live, and the caller
        has nothing to gain from knowing: the outcome they want is that the session is not usable
        afterwards, which is true either way.
        """
        session = self._sessions.get_by_token_hash(session_token_hash(session_id))
        if session is None:
            self._audit.record(action="revoke_session", outcome="noop", reason="unknown session", request_id=request_id)
            return

        if session.revoked_at is None:
            self._sessions.save(
                Session(
                    id=session.id,
                    user_id=session.user_id,
                    tenant_id=session.tenant_id,
                    created_at=session.created_at,
                    expires_at=session.expires_at,
                    revoked_at=self._clock.now(),
                    consent_version=session.consent_version,
                    token_hash=session.token_hash,
                )
            )
        self._audit.record(
            action="revoke_session",
            outcome="allowed",
            reason="session revoked",
            actor_user_id=session.user_id,
            tenant_id=session.tenant_id,
            request_id=request_id,
        )

    def revoke_all_sessions(self, *, user_id: str, request_id: str | None = None) -> int:
        """Revoke every active session of a user and return the count."""
        revoked = self._sessions.revoke_all_for_user(user_id, self._clock.now())
        self._audit.record(
            action="revoke_all_sessions",
            outcome="allowed",
            reason=f"{revoked} session(s) revoked",
            actor_user_id=user_id,
            request_id=request_id,
        )
        return revoked

    # ------------------------------------------------------------------ helpers

    @staticmethod
    def _assert_password_acceptable(password: str) -> None:
        if not password:
            raise InvalidValue("password must not be empty")
        if len(password) < MIN_PASSWORD_LENGTH:
            raise InvalidValue(f"password must be at least {MIN_PASSWORD_LENGTH} characters")
        if len(password) > MAX_PASSWORD_LENGTH:
            raise InvalidValue("password is too long")
