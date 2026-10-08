"""Durable PostgreSQL repositories behind the F1-01 identity ports.

The ORM models live here, in the adapters layer, and nowhere else (ADR 0011): the domain dataclasses
in `app.domain.identity` stay free of any ORM import, so the domain remains pure and importable by
anything without a database. Each repository converts between the ORM row and the frozen domain
object at the boundary — the domain objects that reach a use case are always detached copies, so no
use case can accidentally keep using a session-bound object after the transaction ends.

Every public method opens its own session and commits: the F1-01 ports have no unit-of-work concept,
and a session-per-call keeps each port method an independent, failure-isolated operation. A use case
that needs cross-repository atomicity would need a different port shape, which is a deliberate
deferral, not an oversight.

Duplicate-identifier behaviour mirrors the in-memory adapters: a storage-level uniqueness violation
surfaces as `ValueError` rather than a driver exception, so the two implementations of a port are
interchangeable in tests and callers do not depend on which one is wired in.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Engine,
    ForeignKey,
    Index,
    String,
    Text,
    Uuid,
    select,
    update,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.orm import Session as SqlSession

from app.domain.identity import (
    PasswordCredential,
    Role,
    Session,
    Tenant,
    User,
    UserStatus,
)

# Lengths mirror the domain bounds (MAX_EMAIL_LENGTH, MAX_DISPLAY_NAME_LENGTH, slug length) so the
# storage layer rejects exactly what the domain rejects. The audit/request columns take a UUID hex
# request identifier (32 characters) with headroom.


def _as_uuid(value: str) -> uuid.UUID:
    """Convert an application-minted identifier to its native UUID, with a readable failure.

    The durable stack is only ever paired with `Uuid4IdGenerator` (see runtime.py); a value that is
    not a UUID here means a non-random identifier source was wired into a durable composition, and
    that must fail loudly rather than silently corrupt the opacity guarantee.
    """
    try:
        return uuid.UUID(value)
    except ValueError as error:
        raise ValueError(f"identifier {value!r} is not a UUID; durable repositories require one") from error


class Base(DeclarativeBase):
    """Declarative base for the adapters-layer ORM models. Shared with migrations/env.py."""


class TenantRow(Base):
    """The `tenants` table."""

    __tablename__ = "tenants"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(), primary_key=True)
    slug: Mapped[str] = mapped_column(String(63), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class UserRow(Base):
    """The `users` table.

    `role` and `status` are CHECK-constrained in migration 0001 to the values of `Role` and
    `UserStatus`; the strings are converted at this boundary so the domain enum remains the only
    vocabulary the application speaks.
    """

    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            "role IN ('owner', 'admin', 'member', 'reader')",
            name="ck_users_role",
        ),
        CheckConstraint(
            "status IN ('active', 'suspended', 'deleted')",
            name="ck_users_status",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"), index=True)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    display_name: Mapped[str] = mapped_column(String(80))
    role: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class CredentialRow(Base):
    """The `password_credentials` table. The primary key on `user_id` enforces the 1:1 relation."""

    __tablename__ = "password_credentials"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    encoded_hash: Mapped[str] = mapped_column(Text())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class SessionRow(Base):
    """The `sessions` table. Expiry and revocation are separate columns, as in the domain."""

    __tablename__ = "sessions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    consent_version: Mapped[str] = mapped_column(String(63))


class AuditEventRow(Base):
    """The `audit_events` table. Append-only: no code path updates or deletes a row."""

    __tablename__ = "audit_events"
    __table_args__ = (Index("ix_audit_events_created_at", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(), primary_key=True)
    action: Mapped[str] = mapped_column(String(64))
    outcome: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str] = mapped_column(Text())
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), index=True)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("tenants.id"), index=True)
    request_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


def _to_domain(row: TenantRow) -> Tenant:
    return Tenant(id=str(row.id), slug=row.slug, created_at=row.created_at)


def _to_domain_user(row: UserRow) -> User:
    return User(
        id=str(row.id),
        tenant_id=str(row.tenant_id),
        email=row.email,
        display_name=row.display_name,
        role=Role(row.role),
        status=UserStatus(row.status),
        created_at=row.created_at,
    )


def _to_domain_session(row: SessionRow) -> Session:
    return Session(
        id=str(row.id),
        user_id=str(row.user_id),
        tenant_id=str(row.tenant_id),
        created_at=row.created_at,
        expires_at=row.expires_at,
        revoked_at=row.revoked_at,
        consent_version=row.consent_version,
    )


class SqlAlchemyTenantRepository:
    """Tenants in PostgreSQL, by identifier and by slug."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def add(self, tenant: Tenant) -> None:
        with SqlSession(self._engine) as session:
            session.add(TenantRow(id=_as_uuid(tenant.id), slug=tenant.slug, created_at=tenant.created_at))
            try:
                session.commit()
            except IntegrityError as error:
                # The only uniqueness violations reachable on insert are a repeated id or slug.
                raise ValueError("tenant id or slug already exists") from error

    def get(self, tenant_id: str) -> Tenant | None:
        with SqlSession(self._engine) as session:
            row = session.get(TenantRow, _as_uuid(tenant_id))
            return _to_domain(row) if row is not None else None

    def find_by_slug(self, slug: str) -> Tenant | None:
        with SqlSession(self._engine) as session:
            row = session.scalar(select(TenantRow).where(TenantRow.slug == slug))
            return _to_domain(row) if row is not None else None


class SqlAlchemyUserRepository:
    """Users in PostgreSQL, by identifier, by globally unique email, and per tenant."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def add(self, user: User) -> None:
        with SqlSession(self._engine) as session:
            session.add(
                UserRow(
                    id=_as_uuid(user.id),
                    tenant_id=_as_uuid(user.tenant_id),
                    email=user.email,
                    display_name=user.display_name,
                    role=user.role.value,
                    status=user.status.value,
                    created_at=user.created_at,
                )
            )
            try:
                session.commit()
            except IntegrityError as error:
                # The only uniqueness violations reachable on insert are a repeated id or email.
                raise ValueError("user id or email already exists") from error

    def get(self, user_id: str) -> User | None:
        with SqlSession(self._engine) as session:
            row = session.get(UserRow, _as_uuid(user_id))
            return _to_domain_user(row) if row is not None else None

    def find_by_email(self, email: str) -> User | None:
        with SqlSession(self._engine) as session:
            row = session.scalar(select(UserRow).where(UserRow.email == email))
            return _to_domain_user(row) if row is not None else None

    def list_for_tenant(self, tenant_id: str) -> list[User]:
        with SqlSession(self._engine) as session:
            rows = session.scalars(
                select(UserRow).where(UserRow.tenant_id == _as_uuid(tenant_id)).order_by(UserRow.created_at, UserRow.id)
            ).all()
            return [_to_domain_user(row) for row in rows]


class SqlAlchemyCredentialRepository:
    """Password verifiers in PostgreSQL, one per user.

    The table carries no tenant column: a credential is reachable only through its user, whose row
    already carries `tenant_id`, and a code path that can read credentials is a narrower surface than
    one that can read users — see the `CredentialRepository` port for that reasoning.
    """

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def add(self, credential: PasswordCredential) -> None:
        with SqlSession(self._engine) as session:
            session.add(
                CredentialRow(
                    user_id=_as_uuid(credential.user_id),
                    encoded_hash=credential.encoded_hash,
                    created_at=credential.created_at,
                    updated_at=credential.updated_at,
                )
            )
            try:
                session.commit()
            except IntegrityError as error:
                # The primary key on user_id is the only unique constraint; a violation means the
                # user already has a credential (or the user does not exist, which the FK reports
                # the same way and which the use case has already ruled out).
                raise ValueError(f"credential for {credential.user_id} already exists") from error

    def get_for_user(self, user_id: str) -> PasswordCredential | None:
        with SqlSession(self._engine) as session:
            row = session.get(CredentialRow, _as_uuid(user_id))
            if row is None:
                return None
            return PasswordCredential(
                user_id=str(row.user_id),
                encoded_hash=row.encoded_hash,
                created_at=row.created_at,
                updated_at=row.updated_at,
            )

    def save(self, credential: PasswordCredential) -> None:
        """Insert or overwrite the verifier for a user."""
        with SqlSession(self._engine) as session:
            row = session.get(CredentialRow, _as_uuid(credential.user_id))
            if row is None:
                session.add(
                    CredentialRow(
                        user_id=_as_uuid(credential.user_id),
                        encoded_hash=credential.encoded_hash,
                        created_at=credential.created_at,
                        updated_at=credential.updated_at,
                    )
                )
            else:
                row.encoded_hash = credential.encoded_hash
                row.created_at = credential.created_at
                row.updated_at = credential.updated_at
            session.commit()


class SqlAlchemySessionRepository:
    """Sessions in PostgreSQL, including the bulk revocation the port promises."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def add(self, session_row: Session) -> None:
        with SqlSession(self._engine) as session:
            session.add(
                SessionRow(
                    id=_as_uuid(session_row.id),
                    user_id=_as_uuid(session_row.user_id),
                    tenant_id=_as_uuid(session_row.tenant_id),
                    created_at=session_row.created_at,
                    expires_at=session_row.expires_at,
                    revoked_at=session_row.revoked_at,
                    consent_version=session_row.consent_version,
                )
            )
            try:
                session.commit()
            except IntegrityError as error:
                raise ValueError(f"session {session_row.id} already exists") from error

    def get(self, session_id: str) -> Session | None:
        with SqlSession(self._engine) as session:
            row = session.get(SessionRow, _as_uuid(session_id))
            return _to_domain_session(row) if row is not None else None

    def save(self, session_row: Session) -> None:
        """Persist a change to an existing session, used for revocation.

        Stricter than the in-memory adapter, which would silently overwrite a row that was never
        added: a `save` for a session that does not exist is a caller bug, and here it raises rather
        than inserting a half-specified session with a fabricated past.
        """
        with SqlSession(self._engine) as session:
            row = session.get(SessionRow, _as_uuid(session_row.id))
            if row is None:
                raise ValueError(f"session {session_row.id} does not exist")
            row.revoked_at = session_row.revoked_at
            row.expires_at = session_row.expires_at
            row.consent_version = session_row.consent_version
            session.commit()

    def revoke_all_for_user(self, user_id: str, revoked_at: datetime) -> int:
        """Revoke every active session of a user and return how many were revoked.

        A single UPDATE, matched by the `ix_sessions_user_id` index; the row count comes back from
        the driver without reading the rows.
        """
        with SqlSession(self._engine) as session:
            result = session.execute(
                update(SessionRow)
                .where(SessionRow.user_id == _as_uuid(user_id), SessionRow.revoked_at.is_(None))
                .values(revoked_at=revoked_at)
            )
            session.commit()
            # `rowcount` is typed loosely on CursorResult but is always an int for an UPDATE.
            return int(getattr(result, "rowcount", 0))
