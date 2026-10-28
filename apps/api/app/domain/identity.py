"""Identity entities and value objects.

Immutable dataclasses with no behaviour that needs I/O. Everything a caller must know is a field or a
total function of the fields, so the same object can be asserted in a test and stored by an adapter
without either knowing about the other.
"""

from __future__ import annotations

import hashlib
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from app.domain.errors import InvalidDisplayName, InvalidEmail

# The version of the consent text a session was created under. Recorded per session so a future policy
# change can require re-consent without guessing what someone actually agreed to.
CONSENT_VERSION = "2026-10-08"

# Bounds that exist to keep storage and display sane, not to be a specification of what an email
# address may look like. Deliberately permissive: an over-strict validator rejects valid addresses, and
# the authoritative check is that a message reaches the owner.
MAX_EMAIL_LENGTH = 254
MAX_DISPLAY_NAME_LENGTH = 80


class Role(StrEnum):
    """A user's role inside their tenant.

    Ordered by privilege for readability only. `app.domain.authorization` holds the permissions; nothing
    should infer access from the order of these values.
    """

    OWNER = "owner"
    ADMIN = "admin"
    MEMBER = "member"
    READER = "reader"


class UserStatus(StrEnum):
    """Account state. A suspended or deleted user keeps their records and loses access."""

    ACTIVE = "active"
    SUSPENDED = "suspended"
    DELETED = "deleted"


def normalize_email(value: str) -> str:
    """Return a canonical account identifier, or raise.

    Lower-cased and trimmed, because `Alice@Example.com` and `alice@example.com` are the same mailbox at
    every provider that matters. Unicode is normalised to NFKC first, so a lookalike form cannot create a
    second account that reads identically.

    Documented limitation: this is not RFC 5322 and does not attempt to be. It rejects what is obviously
    unusable and accepts what might work.
    """
    candidate = unicodedata.normalize("NFKC", value).strip().lower()
    if not candidate or len(candidate) > MAX_EMAIL_LENGTH:
        raise InvalidEmail("address length is out of range")
    if candidate.count("@") != 1:
        raise InvalidEmail("address must contain exactly one '@'")
    local, _, domain = candidate.partition("@")
    if not local or not domain or "." not in domain:
        raise InvalidEmail("address must have a local part and a dotted domain")
    if any(character.isspace() for character in candidate):
        raise InvalidEmail("address must not contain whitespace")
    if domain.startswith(".") or domain.endswith(".") or ".." in domain:
        raise InvalidEmail("domain must not have empty labels")
    return candidate


def normalize_display_name(value: str) -> str:
    """Return a display name with surrounding whitespace removed, or raise."""
    candidate = unicodedata.normalize("NFKC", value).strip()
    if not candidate or len(candidate) > MAX_DISPLAY_NAME_LENGTH:
        raise InvalidDisplayName("display name length is out of range")
    if any(character in candidate for character in ("\n", "\r", "\t")):
        raise InvalidDisplayName("display name must not contain control whitespace")
    return candidate


def normalize_slug(value: str) -> str:
    """Return a tenant slug: lower-case alphanumerics and single hyphens."""
    candidate = value.strip().lower()
    if not candidate or len(candidate) > 63:
        raise InvalidDisplayName("slug length is out of range")
    if candidate.startswith("-") or candidate.endswith("-") or "--" in candidate:
        raise InvalidDisplayName("slug must not have empty segments")
    if not all(character.isalnum() or character == "-" for character in candidate):
        raise InvalidDisplayName("slug may only contain letters, digits, and hyphens")
    return candidate


@dataclass(frozen=True, slots=True)
class Tenant:
    """The isolation boundary. Every user-owned record belongs to exactly one tenant."""

    id: str
    slug: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class User:
    """A person inside a tenant."""

    id: str
    tenant_id: str
    email: str
    display_name: str
    role: Role
    status: UserStatus
    created_at: datetime

    @property
    def is_active(self) -> bool:
        """Whether this account may obtain a session."""
        return self.status is UserStatus.ACTIVE


@dataclass(frozen=True, slots=True)
class PasswordCredential:
    """The stored password verifier for a user, kept apart from the user record.

    Separate on purpose. A `User` is a profile that ends up in responses, logs, and list endpoints; a
    credential is a secret that must never be serialised anywhere. Keeping the hash on the profile makes
    leaking it a matter of one careless response model, and it would also mean a user cannot exist without
    one, which is wrong for an account created by invitation or by an external identity provider.

    `encoded_hash` is an opaque string produced by the hasher port. The domain stores it and never
    interprets it, so the algorithm can change without touching this layer.
    """

    user_id: str
    encoded_hash: str
    created_at: datetime
    updated_at: datetime


def session_token_hash(token: str) -> str:
    """The only form of a session token that ever reaches storage.

    CHECK section-1 security finding: the presented token was literally `sessions.id`, so anyone who
    read the database or a backup held live sessions. SHA-256 of a high-entropy token is safe to
    store and fast to look up; the token itself rides once to the transport and is forgotten.
    """
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class Session:
    """A logged-in browser session, or an issued token.

    Expiry and revocation are two different things and both are recorded. Expiry is a property of the
    session's age; revocation is a decision. Collapsing them into one field would make "when did this end
    and why" unanswerable after the fact.
    """

    id: str
    user_id: str
    tenant_id: str
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None
    consent_version: str
    # CHECK section-1 security finding: storage holds only the SHA-256 of the presented token.
    # `token` rides once from creation to the transport that sets the cookie; it is never
    # persisted and is None on any session rehydrated from storage.
    token_hash: str = ""
    token: str | None = None

    def is_valid_at(self, moment: datetime) -> bool:
        """Whether this session may authenticate a request at `moment`."""
        return self.revoked_at is None and moment < self.expires_at
