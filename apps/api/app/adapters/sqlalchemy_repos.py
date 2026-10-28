"""Durable PostgreSQL repositories behind the F1-01 identity ports and the F1-03 upload ports.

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
from collections.abc import Sequence
from datetime import date, datetime
from typing import cast

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Engine,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    delete,
    func,
    select,
    text,
    update,
)
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.orm import Session as SqlSession

from app.domain.assessment import (
    AnswerKey,
    AssessmentAttempt,
    AssessmentQuestion,
    AttemptAnswer,
    AttemptStatus,
    EvidenceAnchor,
    QuestionKind,
    QuestionQuality,
)
from app.domain.calibration import (
    CalibrationProfile,
    CalibrationRun,
    CalibrationTrial,
    ProfileStatus,
    RunStatus,
)
from app.domain.deletion import DeletionReport, DeletionStatus, DocumentDeletion
from app.domain.export import ActivityExport, ExportStatus
from app.domain.identity import (
    PasswordCredential,
    Role,
    Session,
    Tenant,
    User,
    UserStatus,
)
from app.domain.ingestion import DocumentProcessing, DocumentProcessingStatus
from app.domain.jobs import Job, JobStatus, JobType
from app.domain.reading import (
    SUMMARY_COMPUTATION_VERSION,
    InvalidReading,
    ReadingEvent,
    ReadingEventType,
    ReadingMode,
    ReadingPosition,
    ReadingSession,
    ReadingSummary,
    TokenPosition,
)
from app.domain.training import (
    PlanStatus,
    SlotStatus,
    TrainingMode,
    TrainingPlan,
    TrainingSlot,
)
from app.domain.uploads import (
    Document,
    ObjectReference,
    Upload,
    UploadStatus,
    format_part_numbers,
    parse_part_numbers,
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
    # CHECK section-1 security finding: only the SHA-256 of the presented token reaches storage.
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)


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
    # Optional resource context (package F1-05, migration 0004): what the record is about. Bounded
    # like `request_id`; both are nullable so pre-0004 records and resource-less records stay valid.
    resource_type: Mapped[str | None] = mapped_column(String(32))
    resource_id: Mapped[str | None] = mapped_column(String(64))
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
        token_hash=row.token_hash,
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
                    token_hash=session_row.token_hash,
                )
            )
            try:
                session.commit()
            except IntegrityError as error:
                raise ValueError(f"session {session_row.id} already exists") from error

    def get_by_token_hash(self, token_hash: str) -> Session | None:
        with SqlSession(self._engine) as session:
            row = session.query(SessionRow).filter(SessionRow.token_hash == token_hash).one_or_none()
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


# --------------------------------------------------------------------------- uploads (F1-03)


class DocumentRow(Base):
    """The `documents` table: tenant- and user-owned metadata, until canonical versions arrive (F2)."""

    __tablename__ = "documents"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"), index=True)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    title: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class UploadRow(Base):
    """The `uploads` table.

    `status` is CHECK-constrained to the `UploadStatus` vocabulary in migration 0002. `part_numbers`
    stores the committed part numbers as an ordered comma-separated list: it is a small bounded list of
    integers recorded for auditability, not a relationship, so it stays a column rather than becoming
    either a JSON blob (ADR 0011 reserves JSONB for versioned payloads) or a speculative child table.
    """

    __tablename__ = "uploads"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'awaiting_parts', 'completed', 'aborted', 'expired')",
            name="ck_uploads_status",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"), index=True)
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"), index=True)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(String(16))
    content_type: Mapped[str] = mapped_column(String(255))
    expected_size_bytes: Mapped[int] = mapped_column(BigInteger())
    bytes_received: Mapped[int] = mapped_column(BigInteger())
    part_numbers: Mapped[str | None] = mapped_column(Text())
    storage_upload_id: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ObjectReferenceRow(Base):
    """The `object_references` table: where an original lives and what it hashes to."""

    __tablename__ = "object_references"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"), index=True)
    bucket: Mapped[str] = mapped_column(String(63))
    key: Mapped[str] = mapped_column(Text())
    size_bytes: Mapped[int] = mapped_column(BigInteger())
    content_type: Mapped[str] = mapped_column(String(255))
    sha256_hex: Mapped[str] = mapped_column(String(64))
    upload_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("uploads.id"), index=True)
    document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("documents.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


def _to_domain_document(row: DocumentRow) -> Document:
    return Document(
        id=str(row.id),
        tenant_id=str(row.tenant_id),
        owner_user_id=str(row.owner_user_id),
        title=row.title,
        created_at=row.created_at,
    )


def _to_domain_upload(row: UploadRow) -> Upload:
    return Upload(
        id=str(row.id),
        tenant_id=str(row.tenant_id),
        document_id=str(row.document_id),
        owner_user_id=str(row.owner_user_id),
        status=UploadStatus(row.status),
        content_type=row.content_type,
        expected_size_bytes=row.expected_size_bytes,
        bytes_received=row.bytes_received,
        part_numbers=parse_part_numbers(row.part_numbers),
        storage_upload_id=row.storage_upload_id,
        created_at=row.created_at,
        expires_at=row.expires_at,
        completed_at=row.completed_at,
    )


def _to_domain_object_reference(row: ObjectReferenceRow) -> ObjectReference:
    return ObjectReference(
        id=str(row.id),
        tenant_id=str(row.tenant_id),
        bucket=row.bucket,
        key=row.key,
        size_bytes=row.size_bytes,
        content_type=row.content_type,
        sha256_hex=row.sha256_hex,
        upload_id=str(row.upload_id) if row.upload_id is not None else None,
        document_id=str(row.document_id) if row.document_id is not None else None,
        created_at=row.created_at,
    )


class SqlAlchemyDocumentRepository:
    """Documents in PostgreSQL, tenant-scoped on read."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def add(self, document: Document) -> None:
        with SqlSession(self._engine) as session:
            session.add(
                DocumentRow(
                    id=_as_uuid(document.id),
                    tenant_id=_as_uuid(document.tenant_id),
                    owner_user_id=_as_uuid(document.owner_user_id),
                    title=document.title,
                    created_at=document.created_at,
                )
            )
            try:
                session.commit()
            except IntegrityError as error:
                # The only uniqueness violation reachable on insert is a repeated id; the foreign keys
                # report a missing tenant or user the same way, and the use case has already ruled
                # both out by construction.
                raise ValueError(f"document {document.id} already exists") from error

    def get(self, tenant_id: str, document_id: str) -> Document | None:
        with SqlSession(self._engine) as session:
            row = session.get(DocumentRow, _as_uuid(document_id))
            if row is None or str(row.tenant_id) != tenant_id:
                # A row from another tenant is indistinguishable from a missing row at this boundary:
                # the use case denies both with the same error.
                return None
            return _to_domain_document(row)

    def delete(self, tenant_id: str, document_id: str) -> None:
        """Remove the document row; the caller has purged everything that references it.

        Part of the deletion sweep (package F2-05): the tombstone in `document_deletions` is what
        survives, so this is a real delete, not a status flip.
        """
        with SqlSession(self._engine) as session:
            row = session.get(DocumentRow, _as_uuid(document_id))
            if row is None or str(row.tenant_id) != tenant_id:
                return  # already gone: the sweep's idempotence contract
            session.delete(row)
            session.commit()

    def list_for_owner(self, tenant_id: str, owner_user_id: str) -> list[Document]:
        """Every document the owner has in the tenant, newest first (F3-01 library)."""
        with SqlSession(self._engine) as session:
            rows = (
                session.query(DocumentRow)
                .filter(
                    DocumentRow.tenant_id == _as_uuid(tenant_id),
                    DocumentRow.owner_user_id == _as_uuid(owner_user_id),
                )
                .order_by(DocumentRow.created_at.desc(), DocumentRow.id.desc())
                .all()
            )
            return [
                Document(
                    id=str(row.id),
                    tenant_id=str(row.tenant_id),
                    owner_user_id=str(row.owner_user_id),
                    title=row.title,
                    created_at=row.created_at,
                )
                for row in rows
            ]


class SqlAlchemyUploadRepository:
    """Uploads in PostgreSQL, including the expiry scan the cleanup job uses."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def add(self, upload: Upload) -> None:
        with SqlSession(self._engine) as session:
            session.add(
                UploadRow(
                    id=_as_uuid(upload.id),
                    tenant_id=_as_uuid(upload.tenant_id),
                    document_id=_as_uuid(upload.document_id),
                    owner_user_id=_as_uuid(upload.owner_user_id),
                    status=upload.status.value,
                    content_type=upload.content_type,
                    expected_size_bytes=upload.expected_size_bytes,
                    bytes_received=upload.bytes_received,
                    part_numbers=format_part_numbers(upload.part_numbers) or None,
                    storage_upload_id=upload.storage_upload_id,
                    created_at=upload.created_at,
                    expires_at=upload.expires_at,
                    completed_at=upload.completed_at,
                )
            )
            try:
                session.commit()
            except IntegrityError as error:
                # A repeated id, a missing document or tenant, or the partial unique index that keeps
                # one upload active per document (migration 0002). All are caller-contract violations.
                raise ValueError(f"upload {upload.id} already exists or violates an upload constraint") from error

    def get(self, tenant_id: str, upload_id: str) -> Upload | None:
        with SqlSession(self._engine) as session:
            row = session.get(UploadRow, _as_uuid(upload_id))
            if row is None or str(row.tenant_id) != tenant_id:
                return None
            return _to_domain_upload(row)

    def save(self, upload: Upload) -> None:
        """Persist a change to an existing upload, mirroring `SqlAlchemySessionRepository.save`."""
        with SqlSession(self._engine) as session:
            row = session.get(UploadRow, _as_uuid(upload.id))
            if row is None:
                raise ValueError(f"upload {upload.id} does not exist")
            if row.tenant_id != _as_uuid(upload.tenant_id):
                raise ValueError(f"upload {upload.id} does not belong to tenant {upload.tenant_id}")
            row.status = upload.status.value
            row.bytes_received = upload.bytes_received
            row.part_numbers = format_part_numbers(upload.part_numbers) or None
            row.completed_at = upload.completed_at
            session.commit()

    def list_expired(self, *, before: datetime, limit: int) -> list[Upload]:
        with SqlSession(self._engine) as session:
            rows = session.scalars(
                select(UploadRow)
                .where(
                    UploadRow.expires_at < before,
                    # Only uploads that could still receive parts need cleanup.
                    UploadRow.status.in_([UploadStatus.PENDING.value, UploadStatus.AWAITING_PARTS.value]),
                )
                .order_by(UploadRow.expires_at, UploadRow.id)
                .limit(limit)
            ).all()
            return [_to_domain_upload(row) for row in rows]

    def delete_for_document(self, tenant_id: str, document_id: str) -> int:
        """Delete every upload row of a document in the tenant; return how many were removed.

        Part of the deletion sweep (package F2-05): completed and expired upload rows alike are
        historical pointers whose useful life ended with the document.
        """
        with SqlSession(self._engine) as session:
            rows = list(
                session.scalars(
                    select(UploadRow.id).where(
                        UploadRow.tenant_id == _as_uuid(tenant_id),
                        UploadRow.document_id == _as_uuid(document_id),
                    )
                ).all()
            )
            for row_id in rows:
                session.delete(session.get(UploadRow, row_id))
            session.commit()
            return len(rows)


class SqlAlchemyObjectReferenceRepository:
    """Object references in PostgreSQL, by identifier and by (bucket, key)."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def add(self, reference: ObjectReference) -> None:
        with SqlSession(self._engine) as session:
            session.add(
                ObjectReferenceRow(
                    id=_as_uuid(reference.id),
                    tenant_id=_as_uuid(reference.tenant_id),
                    bucket=reference.bucket,
                    key=reference.key,
                    size_bytes=reference.size_bytes,
                    content_type=reference.content_type,
                    sha256_hex=reference.sha256_hex,
                    upload_id=_as_uuid(reference.upload_id) if reference.upload_id is not None else None,
                    document_id=(_as_uuid(reference.document_id) if reference.document_id is not None else None),
                    created_at=reference.created_at,
                )
            )
            try:
                session.commit()
            except IntegrityError as error:
                # A repeated id or the (bucket, key) uniqueness that makes one stored object exactly
                # one reference.
                raise ValueError(
                    f"object reference {reference.id} already exists or key is already referenced"
                ) from error

    def get(self, tenant_id: str, reference_id: str) -> ObjectReference | None:
        with SqlSession(self._engine) as session:
            row = session.get(ObjectReferenceRow, _as_uuid(reference_id))
            if row is None or str(row.tenant_id) != tenant_id:
                return None
            return _to_domain_object_reference(row)

    def find_by_key(self, tenant_id: str, bucket: str, key: str) -> ObjectReference | None:
        with SqlSession(self._engine) as session:
            row = session.scalar(
                select(ObjectReferenceRow).where(
                    ObjectReferenceRow.tenant_id == _as_uuid(tenant_id),
                    ObjectReferenceRow.bucket == bucket,
                    ObjectReferenceRow.key == key,
                )
            )
            return _to_domain_object_reference(row) if row is not None else None

    def find_latest_for_document(self, tenant_id: str, document_id: str) -> ObjectReference | None:
        with SqlSession(self._engine) as session:
            row = session.scalar(
                select(ObjectReferenceRow)
                .where(
                    ObjectReferenceRow.tenant_id == _as_uuid(tenant_id),
                    ObjectReferenceRow.document_id == _as_uuid(document_id),
                )
                .order_by(ObjectReferenceRow.created_at.desc(), ObjectReferenceRow.id.desc())
                .limit(1)
            )
            return _to_domain_object_reference(row) if row is not None else None

    def find_by_hash(self, tenant_id: str, sha256_hex: str) -> ObjectReference | None:
        """Return one existing reference with this exact digest in the tenant, oldest first.

        The dedup lookup (package F2-05): identical bytes are shareable across references, and the
        oldest survivor is the most durable pointer. Tenant-scoped on purpose — matching bytes in
        another tenant are invisible, so permissions never merge.
        """
        with SqlSession(self._engine) as session:
            row = session.scalar(
                select(ObjectReferenceRow)
                .where(ObjectReferenceRow.tenant_id == _as_uuid(tenant_id), ObjectReferenceRow.sha256_hex == sha256_hex)
                .order_by(ObjectReferenceRow.created_at.asc(), ObjectReferenceRow.id.asc())
                .limit(1)
            )
            return _to_domain_object_reference(row) if row is not None else None

    def delete_for_document(self, tenant_id: str, document_id: str) -> list[ObjectReference]:
        """Delete every reference of a document in the tenant and return what was removed.

        The caller owns the refcount decision: each returned reference's (bucket, key) must be
        checked for surviving references before the stored object is deleted.
        """
        with SqlSession(self._engine) as session:
            rows = list(
                session.scalars(
                    select(ObjectReferenceRow).where(
                        ObjectReferenceRow.tenant_id == _as_uuid(tenant_id),
                        ObjectReferenceRow.document_id == _as_uuid(document_id),
                    )
                ).all()
            )
            for row in rows:
                session.delete(row)
            session.commit()
            return [_to_domain_object_reference(row) for row in rows]

    def exists_for_key(self, tenant_id: str, bucket: str, key: str) -> bool:
        """Return whether any reference in the tenant still points at this stored object."""
        with SqlSession(self._engine) as session:
            return (
                session.scalar(
                    select(ObjectReferenceRow.id).where(
                        ObjectReferenceRow.tenant_id == _as_uuid(tenant_id),
                        ObjectReferenceRow.bucket == bucket,
                        ObjectReferenceRow.key == key,
                    )
                )
                is not None
            )


# ---------------------------------------------------------------- document processing (F2-03)


class DocumentProcessingRow(Base):
    """The `document_processing` table: the ingestion pipeline's state machine, one row per document.

    `status` is CHECK-constrained to the F2-03 vocabulary (migration 0006). `last_job_id` is a plain
    column, deliberately not a foreign key: job rows are prunable operational history, while this
    state survives as long as the document does. `declared_charset` is the user's correction path
    for the decode ladder.
    """

    __tablename__ = "document_processing"

    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"), index=True)
    status: Mapped[str] = mapped_column(String(16))
    declared_charset: Mapped[str | None] = mapped_column(String(32))
    last_error: Mapped[str | None] = mapped_column(String(500))
    last_job_id: Mapped[uuid.UUID | None] = mapped_column(Uuid())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


def _to_domain_document_processing(row: DocumentProcessingRow) -> DocumentProcessing:
    return DocumentProcessing(
        document_id=str(row.document_id),
        tenant_id=str(row.tenant_id),
        status=DocumentProcessingStatus(row.status),
        declared_charset=row.declared_charset,
        last_error=row.last_error,
        last_job_id=str(row.last_job_id) if row.last_job_id is not None else None,
        updated_at=row.updated_at,
    )


class SqlAlchemyDocumentProcessingRepository:
    """The document processing state machine in PostgreSQL, tenant-scoped on read."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def add(self, processing: DocumentProcessing) -> None:
        with SqlSession(self._engine) as session:
            session.add(
                DocumentProcessingRow(
                    document_id=_as_uuid(processing.document_id),
                    tenant_id=_as_uuid(processing.tenant_id),
                    status=processing.status.value,
                    declared_charset=processing.declared_charset,
                    last_error=processing.last_error,
                    last_job_id=_as_uuid(processing.last_job_id) if processing.last_job_id is not None else None,
                    updated_at=processing.updated_at if processing.updated_at is not None else datetime.now(),
                )
            )
            try:
                session.commit()
            except IntegrityError as error:
                raise ValueError(f"document processing row for {processing.document_id} already exists") from error

    def get(self, tenant_id: str, document_id: str) -> DocumentProcessing | None:
        with SqlSession(self._engine) as session:
            row = session.get(DocumentProcessingRow, _as_uuid(document_id))
            if row is None or str(row.tenant_id) != tenant_id:
                return None
            return _to_domain_document_processing(row)

    def save(self, processing: DocumentProcessing) -> None:
        with SqlSession(self._engine) as session:
            row = session.get(DocumentProcessingRow, _as_uuid(processing.document_id))
            if row is None or str(row.tenant_id) != processing.tenant_id:
                raise ValueError(f"document processing row for {processing.document_id} does not exist")
            row.status = processing.status.value
            row.declared_charset = processing.declared_charset
            row.last_error = processing.last_error
            row.last_job_id = _as_uuid(processing.last_job_id) if processing.last_job_id is not None else None
            row.updated_at = processing.updated_at if processing.updated_at is not None else datetime.now()
            session.commit()

    def delete(self, tenant_id: str, document_id: str) -> None:
        with SqlSession(self._engine) as session:
            row = session.get(DocumentProcessingRow, _as_uuid(document_id))
            if row is None or str(row.tenant_id) != tenant_id:
                return  # already gone: the sweep's idempotence contract
            session.delete(row)
            session.commit()


# ------------------------------------------------------------------- deletions (F2-05)


class DocumentDeletionRow(Base):
    """The `document_deletions` table: one document's deletion state machine and report.

    The tombstone: it exists before the document row dies and survives it (note the deliberate
    absence of a document foreign key). `status` is CHECK-constrained to the F2-05 vocabulary
    (migration 0007); the report columns are typed counts, not JSON, so the honest state is
    queryable. `last_job_id` is a plain column like the processing row's: job rows are prunable.
    """

    __tablename__ = "document_deletions"

    document_id: Mapped[uuid.UUID] = mapped_column(Uuid(), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"), index=True)
    requested_by_user_id: Mapped[uuid.UUID] = mapped_column(Uuid())
    status: Mapped[str] = mapped_column(String(16))
    canonical_versions_deleted: Mapped[int] = mapped_column(Integer(), server_default="0")
    tokens_deleted: Mapped[int] = mapped_column(Integer(), server_default="0")
    references_deleted: Mapped[int] = mapped_column(Integer(), server_default="0")
    uploads_deleted: Mapped[int] = mapped_column(Integer(), server_default="0")
    objects_deleted: Mapped[int] = mapped_column(Integer(), server_default="0")
    objects_deferred: Mapped[int] = mapped_column(Integer(), server_default="0")
    backups_pending: Mapped[bool] = mapped_column(Boolean(), server_default=text("true"))
    last_error: Mapped[str | None] = mapped_column(String(500))
    last_job_id: Mapped[uuid.UUID | None] = mapped_column(Uuid())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


def _to_domain_document_deletion(row: DocumentDeletionRow) -> DocumentDeletion:
    report = (
        DeletionReport(
            canonical_versions_deleted=row.canonical_versions_deleted,
            tokens_deleted=row.tokens_deleted,
            references_deleted=row.references_deleted,
            uploads_deleted=row.uploads_deleted,
            objects_deleted=row.objects_deleted,
            objects_deferred=row.objects_deferred,
            backups_pending=row.backups_pending,
        )
        if row.status == DeletionStatus.COMPLETED.value
        else None
    )
    return DocumentDeletion(
        document_id=str(row.document_id),
        tenant_id=str(row.tenant_id),
        requested_by_user_id=str(row.requested_by_user_id),
        status=DeletionStatus(row.status),
        report=report,
        last_error=row.last_error,
        last_job_id=str(row.last_job_id) if row.last_job_id is not None else None,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


class SqlAlchemyDocumentDeletionRepository:
    """The document deletion tombstone in PostgreSQL, tenant-scoped on read."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def add(self, deletion: DocumentDeletion) -> None:
        with SqlSession(self._engine) as session:
            session.add(
                DocumentDeletionRow(
                    document_id=_as_uuid(deletion.document_id),
                    tenant_id=_as_uuid(deletion.tenant_id),
                    requested_by_user_id=_as_uuid(deletion.requested_by_user_id),
                    status=deletion.status.value,
                    last_error=deletion.last_error,
                    last_job_id=_as_uuid(deletion.last_job_id) if deletion.last_job_id is not None else None,
                    created_at=deletion.created_at,
                    updated_at=deletion.updated_at if deletion.updated_at is not None else deletion.created_at,
                )
            )
            try:
                session.commit()
            except IntegrityError as error:
                raise ValueError(f"document deletion row for {deletion.document_id} already exists") from error

    def get(self, tenant_id: str, document_id: str) -> DocumentDeletion | None:
        with SqlSession(self._engine) as session:
            row = session.get(DocumentDeletionRow, _as_uuid(document_id))
            if row is None or str(row.tenant_id) != tenant_id:
                return None
            return _to_domain_document_deletion(row)

    def save(self, deletion: DocumentDeletion) -> None:
        with SqlSession(self._engine) as session:
            row = session.get(DocumentDeletionRow, _as_uuid(deletion.document_id))
            if row is None or str(row.tenant_id) != deletion.tenant_id:
                raise ValueError(f"document deletion row for {deletion.document_id} does not exist")
            row.status = deletion.status.value
            report = deletion.report or DeletionReport()
            row.canonical_versions_deleted = report.canonical_versions_deleted
            row.tokens_deleted = report.tokens_deleted
            row.references_deleted = report.references_deleted
            row.uploads_deleted = report.uploads_deleted
            row.objects_deleted = report.objects_deleted
            row.objects_deferred = report.objects_deferred
            row.backups_pending = report.backups_pending
            row.last_error = deletion.last_error
            row.last_job_id = _as_uuid(deletion.last_job_id) if deletion.last_job_id is not None else None
            row.updated_at = deletion.updated_at if deletion.updated_at is not None else datetime.now()
            session.commit()


# ------------------------------------------------------------------------------- jobs (F1-04)


class JobRow(Base):
    """The `jobs` table: the authoritative state of asynchronous work (package F1-04 scope decision 1).

    `job_type` and `status` are CHECK-constrained to the `JobType` and `JobStatus` vocabularies in
    migration 0003, mirroring `UploadRow.status`. `tenant_id` is nullable because system jobs (a
    lifecycle sweep, for example) belong to no tenant. The unique index on `(job_type, idempotency_key)`
    is what makes enqueue idempotency trustworthy under concurrency — the service's lookup relies on it
    — and it lives in the migration like every other index in this codebase.
    """

    __tablename__ = "jobs"
    __table_args__ = (
        CheckConstraint("job_type IN ('diagnostic', 'ingest_document', 'delete_document')", name="ck_jobs_job_type"),
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled', 'dead')",
            name="ck_jobs_status",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(), primary_key=True)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("tenants.id"), index=True)
    job_type: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16))
    attempts: Mapped[int] = mapped_column(Integer())
    max_attempts: Mapped[int] = mapped_column(Integer())
    correlation_id: Mapped[str | None] = mapped_column(String(64))
    idempotency_key: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text())


def _to_domain_job(row: JobRow) -> Job:
    return Job(
        id=str(row.id),
        job_type=JobType(row.job_type),
        status=JobStatus(row.status),
        attempts=row.attempts,
        max_attempts=row.max_attempts,
        idempotency_key=row.idempotency_key,
        tenant_id=str(row.tenant_id) if row.tenant_id is not None else None,
        correlation_id=row.correlation_id,
        created_at=row.created_at,
        started_at=row.started_at,
        finished_at=row.finished_at,
        last_error=row.last_error,
    )


class SqlAlchemyJobRepository:
    """Jobs in PostgreSQL, including the idempotency lookup enqueue collapses onto."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def add(self, job: Job) -> None:
        with SqlSession(self._engine) as session:
            session.add(
                JobRow(
                    id=_as_uuid(job.id),
                    tenant_id=_as_uuid(job.tenant_id) if job.tenant_id is not None else None,
                    job_type=job.job_type.value,
                    status=job.status.value,
                    attempts=job.attempts,
                    max_attempts=job.max_attempts,
                    correlation_id=job.correlation_id,
                    idempotency_key=job.idempotency_key,
                    created_at=job.created_at,
                    started_at=job.started_at,
                    finished_at=job.finished_at,
                    last_error=job.last_error,
                )
            )
            try:
                session.commit()
            except IntegrityError as error:
                # A repeated id or the (job_type, idempotency_key) uniqueness that enqueue idempotency
                # depends on; a missing tenant reports the same way and the caller has ruled it out.
                raise ValueError(f"job {job.id} already exists or violates a job constraint") from error

    def get(self, job_id: str) -> Job | None:
        with SqlSession(self._engine) as session:
            row = session.get(JobRow, _as_uuid(job_id))
            return _to_domain_job(row) if row is not None else None

    def find_by_idempotency_key(self, job_type: JobType, idempotency_key: str) -> Job | None:
        with SqlSession(self._engine) as session:
            row = session.scalar(
                select(JobRow).where(
                    JobRow.job_type == job_type.value,
                    JobRow.idempotency_key == idempotency_key,
                )
            )
            return _to_domain_job(row) if row is not None else None

    def save(self, job: Job) -> None:
        """Persist a guarded transition's outcome, mirroring `SqlAlchemyUploadRepository.save`."""
        with SqlSession(self._engine) as session:
            row = session.get(JobRow, _as_uuid(job.id))
            if row is None:
                raise ValueError(f"job {job.id} does not exist")
            row.status = job.status.value
            row.attempts = job.attempts
            row.started_at = job.started_at
            row.finished_at = job.finished_at
            row.last_error = job.last_error
            session.commit()


class ReadingSessionRow(Base):
    """The `reading_sessions` table: one client-generated session, registered idempotently."""

    __tablename__ = "reading_sessions"

    session_id: Mapped[uuid.UUID] = mapped_column(Uuid(), primary_key=True)
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"), index=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"), index=True)
    device_id: Mapped[str] = mapped_column(String(128))
    mode: Mapped[str] = mapped_column(String(16))
    version: Mapped[int | None] = mapped_column(Integer())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ReadingPositionRow(Base):
    """The `reading_positions` table: one device's current position per document (last write wins)."""

    __tablename__ = "reading_positions"

    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"), primary_key=True)
    device_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"), index=True)
    version: Mapped[int] = mapped_column(Integer())
    node_stable_id: Mapped[str] = mapped_column(String(64))
    token_ordinal: Mapped[int] = mapped_column(Integer())
    mode: Mapped[str] = mapped_column(String(16))
    detail: Mapped[dict | None] = mapped_column(JSON())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ReadingEventRow(Base):
    """The `reading_events` table: append-only. PK is the client event id; `(device, seq)` is the
    per-device dedup key; there is no UPDATE path — history is never rewritten."""

    __tablename__ = "reading_events"

    event_id: Mapped[uuid.UUID] = mapped_column(Uuid(), primary_key=True)
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"), index=True)
    session_id: Mapped[uuid.UUID] = mapped_column(Uuid(), index=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    device_id: Mapped[str] = mapped_column(String(128))
    seq: Mapped[int] = mapped_column(Integer())
    type: Mapped[str] = mapped_column(String(32))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    payload: Mapped[dict] = mapped_column(JSON(), server_default=text("'{}'"))
    version: Mapped[int | None] = mapped_column(Integer())
    is_late: Mapped[bool] = mapped_column(Boolean(), server_default=text("false"))

    __table_args__ = (Index("uq_reading_events_device_seq", "device_id", "seq", unique=True),)


# --- Reading sessions, positions, and the append-only event store (F3-04) ----------------------


def _to_domain_position(row: ReadingPositionRow) -> ReadingPosition:
    return ReadingPosition(
        document_id=str(row.document_id),
        tenant_id=str(row.tenant_id),
        device_id=row.device_id,
        position=TokenPosition(
            version=row.version,
            node_stable_id=row.node_stable_id,
            token_ordinal=row.token_ordinal,
            mode=ReadingMode(row.mode),
            detail=row.detail,
        ),
        updated_at=row.updated_at,
    )


def _is_unique_violation(orig: BaseException | None) -> bool:
    """True when the DBAPI exception is SQLSTATE 23505, across psycopg2 (pgcode) and psycopg3 (diag)."""
    if orig is None:
        return False
    if getattr(orig, "pgcode", None) == "23505":
        return True
    diag = getattr(orig, "diag", None)
    return getattr(diag, "sqlstate", None) == "23505"


class SqlAlchemyReadingRepository:
    """The durable reading store: idempotent batch ingest, per-device dedup, last-write positions."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def register_session(self, session: ReadingSession) -> None:
        with SqlSession(self._engine) as sql:
            existing = sql.get(ReadingSessionRow, _as_uuid(session.session_id))
            if existing is not None:
                return
            sql.add(
                ReadingSessionRow(
                    session_id=_as_uuid(session.session_id),
                    document_id=_as_uuid(session.document_id),
                    tenant_id=_as_uuid(session.tenant_id),
                    device_id=session.device_id,
                    mode=session.mode.value,
                    version=session.version,
                    created_at=session.created_at,
                )
            )
            sql.commit()

    def ingest_events(
        self,
        events: Sequence[ReadingEvent],
        *,
        recorded_at: datetime,
    ) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
        accepted: list[str] = []
        duplicates: list[str] = []
        late: list[str] = []
        with SqlSession(self._engine) as sql:
            # One watermark query per device in the batch: late is decided against the pre-batch
            # high-water mark, exactly like the in-memory mirror.
            watermarks: dict[str, int] = {}
            device_ids = {event.device_id for event in events}
            for device_id in device_ids:
                watermark = sql.scalar(
                    select(func.max(ReadingEventRow.seq)).where(ReadingEventRow.device_id == device_id)
                )
                watermarks[device_id] = int(watermark or 0)
            for event in events:
                # Idempotence is a database guarantee (PK + unique (device, seq)); an IntegrityError
                # on either key means a retry of an already-stored event, reported as a duplicate.
                try:
                    is_late = event.seq <= watermarks.get(event.device_id, 0)
                    sql.add(
                        ReadingEventRow(
                            event_id=_as_uuid(event.event_id),
                            document_id=_as_uuid(event.document_id),
                            session_id=_as_uuid(event.session_id),
                            tenant_id=_as_uuid(event.tenant_id),
                            device_id=event.device_id,
                            seq=event.seq,
                            type=event.type.value,
                            occurred_at=event.occurred_at,
                            recorded_at=recorded_at,
                            payload=event.payload,
                            version=event.version,
                            is_late=is_late,
                        )
                    )
                    sql.commit()
                except IntegrityError as error:
                    sql.rollback()
                    # Only a unique violation is a dedup replay. Any other integrity failure (an
                    # unknown session FK, a CHECK rejection) is a contract error and must surface,
                    # not masquerade as a duplicate (review advisory sql-dedup-catchall, F3-04).
                    if not _is_unique_violation(error.orig):
                        raise InvalidReading("event references a session or value that does not exist") from error
                    duplicates.append(event.event_id)
                    continue
                accepted.append(event.event_id)
                if is_late:
                    late.append(event.event_id)
                else:
                    watermarks[event.device_id] = event.seq
        return tuple(accepted), tuple(duplicates), tuple(late)

    def upsert_position(self, position: ReadingPosition) -> None:
        with SqlSession(self._engine) as sql:
            row = sql.get(
                ReadingPositionRow,
                (_as_uuid(position.document_id), position.device_id),
            )
            if row is not None and row.updated_at > position.updated_at:
                # A stale PUT that commits after a newer one must not win: the row's updated_at is
                # the ordering authority (review advisory position-race, package F3-04).
                return
            if row is None:
                sql.add(
                    ReadingPositionRow(
                        document_id=_as_uuid(position.document_id),
                        device_id=position.device_id,
                        tenant_id=_as_uuid(position.tenant_id),
                        version=position.position.version,
                        node_stable_id=position.position.node_stable_id,
                        token_ordinal=position.position.token_ordinal,
                        mode=position.position.mode.value,
                        detail=position.position.detail,
                        updated_at=position.updated_at,
                    )
                )
            else:
                row.version = position.position.version
                row.node_stable_id = position.position.node_stable_id
                row.token_ordinal = position.position.token_ordinal
                row.mode = position.position.mode.value
                row.detail = position.position.detail
                row.updated_at = position.updated_at
            sql.commit()

    def get_position(self, document_id: str, device_id: str) -> ReadingPosition | None:
        with SqlSession(self._engine) as sql:
            row = sql.get(ReadingPositionRow, (_as_uuid(document_id), device_id))
            return None if row is None else _to_domain_position(row)

    def document_summary(self, document_id: str) -> ReadingSummary:
        document_key = _as_uuid(document_id)
        with SqlSession(self._engine) as sql:
            session_count = (
                sql.scalar(
                    select(func.count())
                    .select_from(ReadingSessionRow)
                    .where(ReadingSessionRow.document_id == document_key)
                )
                or 0
            )
            event_rows = sql.scalars(
                select(ReadingEventRow)
                .where(ReadingEventRow.document_id == document_key)
                .order_by(ReadingEventRow.occurred_at)
            ).all()
            position_rows = sql.scalars(
                select(ReadingPositionRow).where(ReadingPositionRow.document_id == document_key)
            ).all()
        last_event_at = max((row.occurred_at for row in event_rows), default=None)
        latest_position = (
            max((_to_domain_position(row) for row in position_rows), key=lambda p: p.updated_at)
            if position_rows
            else None
        )
        return ReadingSummary(
            document_id=document_id,
            computation_version=SUMMARY_COMPUTATION_VERSION,
            session_count=int(session_count),
            event_count=len(event_rows),
            devices=tuple(sorted({row.device_id for row in event_rows})),
            latest_position=latest_position,
            last_event_at=last_event_at,
        )

    def sessions_for_document(self, document_id: str) -> list[ReadingSession]:
        """All sessions registered for one document (the insights source, F5-04)."""
        with SqlSession(self._engine) as sql:
            rows = sql.scalars(
                select(ReadingSessionRow).where(ReadingSessionRow.document_id == _as_uuid(document_id))
            ).all()
        return [
            ReadingSession(
                document_id=str(row.document_id),
                tenant_id=str(row.tenant_id),
                session_id=str(row.session_id),
                device_id=row.device_id,
                mode=ReadingMode(row.mode),
                version=row.version,
                created_at=row.created_at,
            )
            for row in rows
        ]

    def events_for_document(self, document_id: str) -> list[ReadingEvent]:
        """All append-only events of one document, ordered by occurrence (the insights source, F5-04)."""
        with SqlSession(self._engine) as sql:
            rows = sql.scalars(
                select(ReadingEventRow)
                .where(ReadingEventRow.document_id == _as_uuid(document_id))
                .order_by(ReadingEventRow.occurred_at, ReadingEventRow.seq)
            ).all()
        return [
            ReadingEvent(
                document_id=str(row.document_id),
                tenant_id=str(row.tenant_id),
                session_id=str(row.session_id),
                device_id=row.device_id,
                event_id=str(row.event_id),
                seq=row.seq,
                type=ReadingEventType(row.type),
                occurred_at=row.occurred_at,
                payload=row.payload or {},
                version=row.version,
                is_late=row.is_late,
            )
            for row in rows
        ]

    def positions_for_document(self, document_id: str) -> list[ReadingPosition]:
        """All stored positions of one document, across devices (the export source, F5-06)."""
        with SqlSession(self._engine) as sql:
            rows = sql.scalars(
                select(ReadingPositionRow).where(ReadingPositionRow.document_id == _as_uuid(document_id))
            ).all()
            return [_to_domain_position(row) for row in rows]

    def delete_for_document(self, tenant_id: str, document_id: str) -> int:
        """Remove every reading row of one document (events, positions, sessions); idempotent."""
        document_uuid = _as_uuid(document_id)
        with SqlSession(self._engine) as sql:
            events_removed = sql.execute(delete(ReadingEventRow).where(ReadingEventRow.document_id == document_uuid))
            positions_removed = sql.execute(
                delete(ReadingPositionRow).where(ReadingPositionRow.document_id == document_uuid)
            )
            sessions_removed = sql.execute(
                delete(ReadingSessionRow).where(ReadingSessionRow.document_id == document_uuid)
            )
            sql.commit()
            # Core DELETE statements always return CursorResult, whose rowcount is typed.
            removed = (
                cast(CursorResult, events_removed).rowcount
                + cast(CursorResult, positions_removed).rowcount
                + cast(CursorResult, sessions_removed).rowcount
            )
            return int(removed)


class CalibrationRunRow(Base):
    """The `calibration_runs` table: one protocol execution, single-active per scope (ADR 0028)."""

    __tablename__ = "calibration_runs"

    run_id: Mapped[uuid.UUID] = mapped_column(Uuid(), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    language: Mapped[str] = mapped_column(String(35))
    domain: Mapped[str] = mapped_column(String(64))
    seed: Mapped[str] = mapped_column(String(64))
    trial_wpm: Mapped[list[int]] = mapped_column(JSON())
    status: Mapped[str] = mapped_column(String(16))
    policy_version: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class CalibrationTrialRow(Base):
    """The `calibration_trials` table: one raw-signal record per assigned trial index."""

    __tablename__ = "calibration_trials"

    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("calibration_runs.run_id"), primary_key=True)
    trial_index: Mapped[int] = mapped_column(Integer(), primary_key=True)
    target_wpm: Mapped[int] = mapped_column(Integer())
    effective_wpm: Mapped[int] = mapped_column(Integer())
    comprehension: Mapped[int] = mapped_column(Integer())
    confidence: Mapped[int] = mapped_column(Integer())
    effort: Mapped[int] = mapped_column(Integer())
    fatigue: Mapped[int] = mapped_column(Integer())
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class CalibrationProfileRow(Base):
    """The `calibration_profiles` table: the derived guidance, one row per scope."""

    __tablename__ = "calibration_profiles"

    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    language: Mapped[str] = mapped_column(String(35), primary_key=True)
    domain: Mapped[str] = mapped_column(String(64), primary_key=True)
    status: Mapped[str] = mapped_column(String(16))
    recommended_low: Mapped[int | None] = mapped_column(Integer())
    recommended_high: Mapped[int | None] = mapped_column(Integer())
    trials_count: Mapped[int] = mapped_column(Integer(), server_default=text("0"))
    usable_count: Mapped[int] = mapped_column(Integer(), server_default=text("0"))
    first_trial_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_trial_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    policy_version: Mapped[str] = mapped_column(String(32))
    computed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SqlAlchemyCalibrationRepository:
    """The durable calibration store: single-active runs, per-index trial dedup, per-scope profiles."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @staticmethod
    def _to_run(row: CalibrationRunRow) -> CalibrationRun:
        return CalibrationRun(
            run_id=str(row.run_id),
            tenant_id=str(row.tenant_id),
            user_id=str(row.user_id),
            language=row.language,
            domain=row.domain,
            seed=row.seed,
            trial_wpm=tuple(row.trial_wpm),
            status=RunStatus(row.status),
            policy_version=row.policy_version,
            created_at=row.created_at,
        )

    @staticmethod
    def _to_profile(row: CalibrationProfileRow) -> CalibrationProfile:
        return CalibrationProfile(
            tenant_id=str(row.tenant_id),
            user_id=str(row.user_id),
            language=row.language,
            domain=row.domain,
            policy_version=row.policy_version,
            status=ProfileStatus(row.status),
            recommended_low=row.recommended_low,
            recommended_high=row.recommended_high,
            trials_count=row.trials_count,
            usable_count=row.usable_count,
            first_trial_at=row.first_trial_at,
            last_trial_at=row.last_trial_at,
            computed_at=row.computed_at,
        )

    def save_run(self, run: CalibrationRun) -> None:
        with SqlSession(self._engine) as sql:
            sql.merge(
                CalibrationRunRow(
                    run_id=uuid.UUID(run.run_id),
                    tenant_id=uuid.UUID(run.tenant_id),
                    user_id=uuid.UUID(run.user_id),
                    language=run.language,
                    domain=run.domain,
                    seed=run.seed,
                    trial_wpm=list(run.trial_wpm),
                    status=run.status.value,
                    policy_version=run.policy_version,
                    created_at=run.created_at,
                )
            )
            sql.commit()

    def get_run(self, run_id: str) -> CalibrationRun | None:
        with SqlSession(self._engine) as sql:
            row = sql.get(CalibrationRunRow, uuid.UUID(run_id))
            return self._to_run(row) if row is not None else None

    def abandon_active_runs(self, *, tenant_id: str, user_id: str, language: str, domain: str) -> int:
        with SqlSession(self._engine) as sql:
            result = sql.execute(
                update(CalibrationRunRow)
                .where(
                    CalibrationRunRow.tenant_id == uuid.UUID(tenant_id),
                    CalibrationRunRow.user_id == uuid.UUID(user_id),
                    CalibrationRunRow.language == language,
                    CalibrationRunRow.domain == domain,
                    CalibrationRunRow.status == RunStatus.IN_PROGRESS.value,
                )
                .values(status=RunStatus.ABANDONED.value)
            )
            sql.commit()
            return int(cast(CursorResult, result).rowcount)

    def delete_runs(self, *, tenant_id: str, user_id: str, language: str, domain: str) -> int:
        scope = [
            CalibrationRunRow.tenant_id == uuid.UUID(tenant_id),
            CalibrationRunRow.user_id == uuid.UUID(user_id),
            CalibrationRunRow.language == language,
            CalibrationRunRow.domain == domain,
        ]
        with SqlSession(self._engine) as sql:
            run_ids = select(CalibrationRunRow.run_id).where(*scope)
            sql.execute(delete(CalibrationTrialRow).where(CalibrationTrialRow.run_id.in_(run_ids)))
            result = sql.execute(delete(CalibrationRunRow).where(*scope))
            sql.commit()
            return int(cast(CursorResult, result).rowcount)

    def delete_for_user(self, tenant_id: str, user_id: str) -> int:
        """Remove every run, trial, and profile of the user (F5-06 wipe); return the count."""
        scope = [
            CalibrationRunRow.tenant_id == uuid.UUID(tenant_id),
            CalibrationRunRow.user_id == uuid.UUID(user_id),
        ]
        profile_scope = [
            CalibrationProfileRow.tenant_id == uuid.UUID(tenant_id),
            CalibrationProfileRow.user_id == uuid.UUID(user_id),
        ]
        with SqlSession(self._engine) as sql:
            run_ids = select(CalibrationRunRow.run_id).where(*scope)
            trials_removed = sql.execute(delete(CalibrationTrialRow).where(CalibrationTrialRow.run_id.in_(run_ids)))
            runs_removed = sql.execute(delete(CalibrationRunRow).where(*scope))
            profiles_removed = sql.execute(delete(CalibrationProfileRow).where(*profile_scope))
            sql.commit()
            return (
                int(cast(CursorResult, trials_removed).rowcount)
                + int(cast(CursorResult, runs_removed).rowcount)
                + int(cast(CursorResult, profiles_removed).rowcount)
            )

    def runs_for_user(self, tenant_id: str, user_id: str) -> list[CalibrationRun]:
        """The user's runs across scopes, oldest first (the export source, F5-06)."""
        with SqlSession(self._engine) as sql:
            rows = sql.scalars(
                select(CalibrationRunRow)
                .where(
                    CalibrationRunRow.tenant_id == uuid.UUID(tenant_id),
                    CalibrationRunRow.user_id == uuid.UUID(user_id),
                )
                .order_by(CalibrationRunRow.created_at)
            ).all()
            return [self._to_run(row) for row in rows]

    def profiles_for_user(self, tenant_id: str, user_id: str) -> list[CalibrationProfile]:
        """The user's profiles across scopes (the export source, F5-06)."""
        with SqlSession(self._engine) as sql:
            rows = sql.scalars(
                select(CalibrationProfileRow).where(
                    CalibrationProfileRow.tenant_id == uuid.UUID(tenant_id),
                    CalibrationProfileRow.user_id == uuid.UUID(user_id),
                )
            ).all()
            return [self._to_profile(row) for row in rows]

    def add_trial(self, trial: CalibrationTrial) -> bool:
        with SqlSession(self._engine) as sql:
            key = (uuid.UUID(trial.run_id), trial.trial_index)
            if sql.get(CalibrationTrialRow, key) is not None:
                return False
            sql.add(
                CalibrationTrialRow(
                    run_id=uuid.UUID(trial.run_id),
                    trial_index=trial.trial_index,
                    target_wpm=trial.target_wpm,
                    effective_wpm=trial.effective_wpm,
                    comprehension=trial.comprehension,
                    confidence=trial.confidence,
                    effort=trial.effort,
                    fatigue=trial.fatigue,
                    recorded_at=trial.recorded_at,
                )
            )
            sql.commit()
            return True

    def trials_of_run(self, run_id: str) -> list[CalibrationTrial]:
        with SqlSession(self._engine) as sql:
            rows = sql.scalars(
                select(CalibrationTrialRow)
                .where(CalibrationTrialRow.run_id == uuid.UUID(run_id))
                .order_by(CalibrationTrialRow.trial_index)
            ).all()
            return [
                CalibrationTrial(
                    run_id=run_id,
                    trial_index=row.trial_index,
                    target_wpm=row.target_wpm,
                    effective_wpm=row.effective_wpm,
                    comprehension=row.comprehension,
                    confidence=row.confidence,
                    effort=row.effort,
                    fatigue=row.fatigue,
                    recorded_at=row.recorded_at,
                )
                for row in rows
            ]

    def save_profile(self, profile: CalibrationProfile) -> None:
        with SqlSession(self._engine) as sql:
            sql.merge(
                CalibrationProfileRow(
                    tenant_id=uuid.UUID(profile.tenant_id),
                    user_id=uuid.UUID(profile.user_id),
                    language=profile.language,
                    domain=profile.domain,
                    status=profile.status.value,
                    recommended_low=profile.recommended_low,
                    recommended_high=profile.recommended_high,
                    trials_count=profile.trials_count,
                    usable_count=profile.usable_count,
                    first_trial_at=profile.first_trial_at,
                    last_trial_at=profile.last_trial_at,
                    policy_version=profile.policy_version,
                    computed_at=profile.computed_at,
                )
            )
            sql.commit()

    def get_profile(self, *, tenant_id: str, user_id: str, language: str, domain: str) -> CalibrationProfile | None:
        with SqlSession(self._engine) as sql:
            row = sql.get(
                CalibrationProfileRow,
                (uuid.UUID(tenant_id), uuid.UUID(user_id), language, domain),
            )
            return self._to_profile(row) if row is not None else None

    def delete_profile(self, *, tenant_id: str, user_id: str, language: str, domain: str) -> bool:
        with SqlSession(self._engine) as sql:
            row = sql.get(
                CalibrationProfileRow,
                (uuid.UUID(tenant_id), uuid.UUID(user_id), language, domain),
            )
            if row is None:
                return False
            sql.delete(row)
            sql.commit()
            return True


class AssessmentQuestionRow(Base):
    """The `assessment_questions` table: one curated question pinned to one version's evidence."""

    __tablename__ = "assessment_questions"

    question_id: Mapped[uuid.UUID] = mapped_column(Uuid(), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"), index=True)
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"), index=True)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    version: Mapped[int] = mapped_column(Integer())
    kind: Mapped[str] = mapped_column(String(32))
    prompt: Mapped[str] = mapped_column(Text())
    choices: Mapped[list[str]] = mapped_column(JSON(), server_default=text("'[]'"))
    answer: Mapped[dict] = mapped_column(JSON())
    evidence_node_stable_id: Mapped[str] = mapped_column(String(64))
    evidence_span_start: Mapped[int] = mapped_column(Integer())
    evidence_span_end: Mapped[int] = mapped_column(Integer())
    quality: Mapped[str] = mapped_column(String(16))
    scoring_version: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AssessmentAttemptRow(Base):
    """The `assessment_attempts` table: one server-scored answer with its rules."""

    __tablename__ = "assessment_attempts"

    attempt_id: Mapped[uuid.UUID] = mapped_column(Uuid(), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"), index=True)
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    question_id: Mapped[uuid.UUID] = mapped_column(Uuid())
    question_version: Mapped[int | None] = mapped_column(Integer())
    answer: Mapped[dict] = mapped_column(JSON())
    confidence: Mapped[int | None] = mapped_column(Integer())
    correct: Mapped[bool] = mapped_column(Boolean())
    scoring_version: Mapped[str] = mapped_column(String(32))
    question_quality: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), server_default=text("'scored'"))
    appeal_reason: Mapped[str | None] = mapped_column(Text())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class SqlAlchemyAssessmentRepository:
    """The durable assessment store: document-scoped questions, per-user scored attempts."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @staticmethod
    def _to_question(row: AssessmentQuestionRow) -> AssessmentQuestion:
        return AssessmentQuestion(
            question_id=str(row.question_id),
            tenant_id=str(row.tenant_id),
            document_id=str(row.document_id),
            owner_user_id=str(row.owner_user_id),
            version=row.version,
            kind=QuestionKind(row.kind),
            prompt=row.prompt,
            choices=tuple(row.choices),
            answer=AnswerKey(**row.answer),
            evidence=EvidenceAnchor(
                node_stable_id=row.evidence_node_stable_id,
                span_start=row.evidence_span_start,
                span_end=row.evidence_span_end,
            ),
            quality=QuestionQuality(row.quality),
            scoring_version=row.scoring_version,
            created_at=row.created_at,
        )

    def save_question(self, question: AssessmentQuestion) -> None:
        with SqlSession(self._engine) as sql:
            sql.merge(
                AssessmentQuestionRow(
                    question_id=uuid.UUID(question.question_id),
                    tenant_id=uuid.UUID(question.tenant_id),
                    document_id=uuid.UUID(question.document_id),
                    owner_user_id=uuid.UUID(question.owner_user_id),
                    version=question.version,
                    kind=question.kind.value,
                    prompt=question.prompt,
                    choices=list(question.choices),
                    answer=question.answer.model_dump(mode="json", exclude_none=True),
                    evidence_node_stable_id=question.evidence.node_stable_id,
                    evidence_span_start=question.evidence.span_start,
                    evidence_span_end=question.evidence.span_end,
                    quality=question.quality.value,
                    scoring_version=question.scoring_version,
                    created_at=question.created_at,
                )
            )
            sql.commit()

    def get_question(self, question_id: str) -> AssessmentQuestion | None:
        with SqlSession(self._engine) as sql:
            row = sql.get(AssessmentQuestionRow, uuid.UUID(question_id))
            return self._to_question(row) if row is not None else None

    def questions_for_document(self, document_id: str) -> list[AssessmentQuestion]:
        with SqlSession(self._engine) as sql:
            rows = sql.scalars(
                select(AssessmentQuestionRow)
                .where(AssessmentQuestionRow.document_id == uuid.UUID(document_id))
                .order_by(AssessmentQuestionRow.created_at)
            ).all()
            return [self._to_question(row) for row in rows]

    def save_attempt(self, attempt: AssessmentAttempt) -> None:
        with SqlSession(self._engine) as sql:
            sql.merge(
                AssessmentAttemptRow(
                    attempt_id=uuid.UUID(attempt.attempt_id),
                    tenant_id=uuid.UUID(attempt.tenant_id),
                    document_id=uuid.UUID(attempt.document_id),
                    user_id=uuid.UUID(attempt.user_id),
                    question_id=uuid.UUID(attempt.question_id),
                    question_version=attempt.question_version,
                    answer=attempt.answer.model_dump(mode="json", exclude_none=True),
                    confidence=attempt.confidence,
                    correct=attempt.correct,
                    scoring_version=attempt.scoring_version,
                    question_quality=attempt.question_quality.value,
                    status=attempt.status.value,
                    appeal_reason=attempt.appeal_reason,
                    created_at=attempt.created_at,
                )
            )
            sql.commit()

    def get_attempt(self, attempt_id: str) -> AssessmentAttempt | None:
        with SqlSession(self._engine) as sql:
            row = sql.get(AssessmentAttemptRow, uuid.UUID(attempt_id))
            return self._to_attempt(row) if row is not None else None

    def attempts_for_document(self, document_id: str, user_id: str) -> list[AssessmentAttempt]:
        with SqlSession(self._engine) as sql:
            rows = sql.scalars(
                select(AssessmentAttemptRow)
                .where(
                    AssessmentAttemptRow.document_id == uuid.UUID(document_id),
                    AssessmentAttemptRow.user_id == uuid.UUID(user_id),
                )
                .order_by(AssessmentAttemptRow.created_at)
            ).all()
            return [self._to_attempt(row) for row in rows]

    def delete_for_document(self, tenant_id: str, document_id: str) -> int:
        with SqlSession(self._engine) as sql:
            attempts_removed = sql.execute(
                delete(AssessmentAttemptRow).where(
                    AssessmentAttemptRow.tenant_id == uuid.UUID(tenant_id),
                    AssessmentAttemptRow.document_id == uuid.UUID(document_id),
                )
            )
            questions_removed = sql.execute(
                delete(AssessmentQuestionRow).where(
                    AssessmentQuestionRow.tenant_id == uuid.UUID(tenant_id),
                    AssessmentQuestionRow.document_id == uuid.UUID(document_id),
                )
            )
            sql.commit()
            return int(cast(CursorResult, attempts_removed).rowcount + cast(CursorResult, questions_removed).rowcount)

    @staticmethod
    def _to_attempt(row: AssessmentAttemptRow) -> AssessmentAttempt:
        return AssessmentAttempt(
            attempt_id=str(row.attempt_id),
            tenant_id=str(row.tenant_id),
            document_id=str(row.document_id),
            user_id=str(row.user_id),
            question_id=str(row.question_id),
            question_version=row.question_version,
            answer=AttemptAnswer(**row.answer),
            confidence=row.confidence,
            correct=row.correct,
            scoring_version=row.scoring_version,
            question_quality=QuestionQuality(row.question_quality),
            status=AttemptStatus(row.status),
            appeal_reason=row.appeal_reason,
            created_at=row.created_at,
        )


class TrainingPlanRow(Base):
    """The `training_plans` table: one practice plan; exactly one active per user (ADR 0030)."""

    __tablename__ = "training_plans"

    plan_id: Mapped[uuid.UUID] = mapped_column(Uuid(), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    mode: Mapped[str] = mapped_column(String(16))
    weekly_sessions: Mapped[int] = mapped_column(Integer())
    session_minutes: Mapped[int] = mapped_column(Integer())
    target_wpm: Mapped[int | None] = mapped_column(Integer())
    language: Mapped[str | None] = mapped_column(String(35))
    timezone: Mapped[str] = mapped_column(String(64))
    reminder_enabled: Mapped[bool] = mapped_column(Boolean(), server_default=text("false"))
    reminder_time: Mapped[str | None] = mapped_column(String(5))
    status: Mapped[str] = mapped_column(String(16))
    start_date: Mapped[date] = mapped_column(Date())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class TrainingSlotRow(Base):
    """The `training_sessions` table: one day slot; a missed one simply stays planned."""

    __tablename__ = "training_sessions"

    plan_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("training_plans.plan_id"), primary_key=True)
    day_index: Mapped[int] = mapped_column(Integer(), primary_key=True)
    planned_date: Mapped[date] = mapped_column(Date())
    status: Mapped[str] = mapped_column(String(16), server_default=text("'planned'"))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_date: Mapped[date | None] = mapped_column(Date())


class SqlAlchemyTrainingRepository:
    """The durable training store: per-user plans and their `(plan_id, day_index)` slots."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @staticmethod
    def _to_plan(row: TrainingPlanRow) -> TrainingPlan:
        return TrainingPlan(
            plan_id=str(row.plan_id),
            tenant_id=str(row.tenant_id),
            user_id=str(row.user_id),
            mode=TrainingMode(row.mode),
            weekly_sessions=row.weekly_sessions,
            session_minutes=row.session_minutes,
            target_wpm=row.target_wpm,
            language=row.language,
            timezone=row.timezone,
            reminder_enabled=row.reminder_enabled,
            reminder_time=row.reminder_time,
            status=PlanStatus(row.status),
            start_date=row.start_date,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    @staticmethod
    def _to_slot(row: TrainingSlotRow) -> TrainingSlot:
        return TrainingSlot(
            plan_id=str(row.plan_id),
            day_index=row.day_index,
            planned_date=row.planned_date,
            status=SlotStatus(row.status),
            completed_at=row.completed_at,
            completed_date=row.completed_date,
        )

    def save_plan(self, plan: TrainingPlan) -> None:
        with SqlSession(self._engine) as sql:
            sql.merge(
                TrainingPlanRow(
                    plan_id=uuid.UUID(plan.plan_id),
                    tenant_id=uuid.UUID(plan.tenant_id),
                    user_id=uuid.UUID(plan.user_id),
                    mode=plan.mode.value,
                    weekly_sessions=plan.weekly_sessions,
                    session_minutes=plan.session_minutes,
                    target_wpm=plan.target_wpm,
                    language=plan.language,
                    timezone=plan.timezone,
                    reminder_enabled=plan.reminder_enabled,
                    reminder_time=plan.reminder_time,
                    status=plan.status.value,
                    start_date=plan.start_date,
                    created_at=plan.created_at,
                    updated_at=plan.updated_at,
                )
            )
            sql.commit()

    def get_plan(self, plan_id: str) -> TrainingPlan | None:
        with SqlSession(self._engine) as sql:
            row = sql.get(TrainingPlanRow, uuid.UUID(plan_id))
            return self._to_plan(row) if row is not None else None

    def active_plan_of(self, *, tenant_id: str, user_id: str) -> TrainingPlan | None:
        with SqlSession(self._engine) as sql:
            row = sql.scalars(
                select(TrainingPlanRow).where(
                    TrainingPlanRow.tenant_id == uuid.UUID(tenant_id),
                    TrainingPlanRow.user_id == uuid.UUID(user_id),
                    TrainingPlanRow.status == PlanStatus.ACTIVE.value,
                )
            ).first()
            return self._to_plan(row) if row is not None else None

    def save_slot(self, slot: TrainingSlot) -> None:
        with SqlSession(self._engine) as sql:
            sql.merge(
                TrainingSlotRow(
                    plan_id=uuid.UUID(slot.plan_id),
                    day_index=slot.day_index,
                    planned_date=slot.planned_date,
                    status=slot.status.value,
                    completed_at=slot.completed_at,
                    completed_date=slot.completed_date,
                )
            )
            sql.commit()

    def get_slot(self, plan_id: str, day_index: int) -> TrainingSlot | None:
        with SqlSession(self._engine) as sql:
            row = sql.get(TrainingSlotRow, (uuid.UUID(plan_id), day_index))
            return self._to_slot(row) if row is not None else None

    def slots_of_plan(self, plan_id: str) -> list[TrainingSlot]:
        with SqlSession(self._engine) as sql:
            rows = sql.scalars(
                select(TrainingSlotRow)
                .where(TrainingSlotRow.plan_id == uuid.UUID(plan_id))
                .order_by(TrainingSlotRow.day_index)
            ).all()
            return [self._to_slot(row) for row in rows]


class ExportRow(Base):
    """The `exports` table (F5-06): one honest row per export, outliving its object."""

    __tablename__ = "exports"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    status: Mapped[str] = mapped_column(String(16))
    object_key: Mapped[str | None] = mapped_column(String(512))
    sha256_hex: Mapped[str | None] = mapped_column(String(64))
    size_bytes: Mapped[int | None] = mapped_column(Integer())
    schema_version: Mapped[str] = mapped_column(String(32))
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    last_error: Mapped[str | None] = mapped_column(String(500))


def _to_domain_export(row: ExportRow) -> ActivityExport:
    return ActivityExport(
        export_id=str(row.id),
        tenant_id=str(row.tenant_id),
        user_id=str(row.user_id),
        status=ExportStatus(row.status),
        object_key=row.object_key,
        sha256_hex=row.sha256_hex,
        size_bytes=row.size_bytes,
        schema_version=row.schema_version,
        requested_at=row.requested_at,
        completed_at=row.completed_at,
        expires_at=row.expires_at,
        last_error=row.last_error,
    )


class SqlAlchemyExportRepository:
    """The durable export store: one honest row per export, outliving its object."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def save(self, export: ActivityExport) -> None:
        with SqlSession(self._engine) as sql:
            row = sql.get(ExportRow, _as_uuid(export.export_id))
            if row is None:
                sql.add(
                    ExportRow(
                        id=_as_uuid(export.export_id),
                        tenant_id=_as_uuid(export.tenant_id),
                        user_id=_as_uuid(export.user_id),
                        status=export.status.value,
                        object_key=export.object_key,
                        sha256_hex=export.sha256_hex,
                        size_bytes=export.size_bytes,
                        schema_version=export.schema_version,
                        requested_at=export.requested_at,
                        completed_at=export.completed_at,
                        expires_at=export.expires_at,
                        last_error=export.last_error,
                    )
                )
            else:
                # Transitions update the row in place; identity, tenant, and user never move.
                row.status = export.status.value
                row.object_key = export.object_key
                row.sha256_hex = export.sha256_hex
                row.size_bytes = export.size_bytes
                row.schema_version = export.schema_version
                row.completed_at = export.completed_at
                row.expires_at = export.expires_at
                row.last_error = export.last_error
            sql.commit()

    def get(self, export_id: str) -> ActivityExport | None:
        with SqlSession(self._engine) as sql:
            row = sql.get(ExportRow, _as_uuid(export_id))
            return None if row is None else _to_domain_export(row)

    def for_user(self, tenant_id: str, user_id: str) -> list[ActivityExport]:
        with SqlSession(self._engine) as sql:
            rows = sql.scalars(
                select(ExportRow)
                .where(
                    ExportRow.tenant_id == _as_uuid(tenant_id),
                    ExportRow.user_id == _as_uuid(user_id),
                )
                .order_by(ExportRow.requested_at.desc())
            ).all()
            return [_to_domain_export(row) for row in rows]
