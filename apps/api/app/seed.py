"""Synthetic seed: two tenants, each with owner, admin, member, and reader users.

Run inside the API container, where `DATABASE_URL` is populated by Compose:

    make seed        # -> docker compose run --rm --no-deps -T api python -m app.seed

The seed is **idempotent**: a tenant whose slug already exists is skipped together with its users,
so running it repeatedly — by hand, from an entrypoint, in CI — converges instead of duplicating.
A run interrupted between a tenant and one of its users leaves the tenant present; the next run
skips that tenant, and completing it is a manual fix-up, not a seed concern.

The data is synthetic by construction (acceptance criterion of F1-02: "seed contains no private
data"): every address is under the reserved `.invalid` top-level domain (RFC 2606), every password
is one fixed seed-only phrase, and the tenant and display names are invented labels. Nothing here
resembles a real person, organisation, or mailbox, and nothing here should ever be granted real
privileges.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import create_engine

from app.adapters.runtime import (
    SystemClock,
    Uuid4IdGenerator,
    build_identity_service,
)
from app.adapters.security.passwords import Pbkdf2PasswordHasher
from app.adapters.sqlalchemy_repos import (
    SqlAlchemyCredentialRepository,
    SqlAlchemyTenantRepository,
    SqlAlchemyUserRepository,
)
from app.domain.identity import PasswordCredential, Role, User, UserStatus

SEED_PASSWORD = "seed-only synthetic pass phrase"


@dataclass(frozen=True, slots=True)
class SeedTenant:
    """One tenant the seed creates, with its human-readable label for display names."""

    slug: str
    display_name: str


SEED_TENANTS = (
    SeedTenant(slug="acme-industries", display_name="Acme Industries"),
    SeedTenant(slug="globex-labs", display_name="Globex Labs"),
)


def _email_for(tenant: SeedTenant, role: Role) -> str:
    return f"{role.value}@{tenant.slug}.invalid"


def _display_name_for(tenant: SeedTenant, role: Role) -> str:
    return f"{tenant.display_name} {role.value.capitalize()}"


def seed(*, database_url: str) -> dict[str, int]:
    """Create the synthetic tenants and users. Returns how many tenants were created and skipped."""
    # The canonical durable composition (package F1-02 design decision 3). Registration creates a
    # tenant and its owner and nothing else, because the identity service has no "add a user to an
    # existing tenant" use case yet — a deliberate F1-01 deferral. The remaining roles are therefore
    # written through the same durable repositories the service uses, over a second engine on the
    # same URL; when an invite use case exists, that loop should move into the service.
    service = build_identity_service(database_url=database_url)
    engine = create_engine(database_url)
    tenants = SqlAlchemyTenantRepository(engine)
    users = SqlAlchemyUserRepository(engine)
    credentials = SqlAlchemyCredentialRepository(engine)
    identifiers = Uuid4IdGenerator()
    clock = SystemClock()
    hasher = Pbkdf2PasswordHasher()

    created = 0
    skipped = 0
    for tenant in SEED_TENANTS:
        if tenants.find_by_slug(tenant.slug) is not None:
            skipped += 1
            continue
        account = service.register(
            email=_email_for(tenant, Role.OWNER),
            display_name=_display_name_for(tenant, Role.OWNER),
            password=SEED_PASSWORD,
            tenant_slug=tenant.slug,
        )
        for role in (Role.ADMIN, Role.MEMBER, Role.READER):
            now = clock.now()
            user = User(
                id=identifiers.new_id(),
                tenant_id=account.tenant.id,
                email=_email_for(tenant, role),
                display_name=_display_name_for(tenant, role),
                role=role,
                status=UserStatus.ACTIVE,
                created_at=now,
            )
            users.add(user)
            credentials.add(
                PasswordCredential(
                    user_id=user.id,
                    encoded_hash=hasher.hash(SEED_PASSWORD),
                    created_at=now,
                    updated_at=now,
                )
            )
        created += 1
    engine.dispose()
    return {"tenants": created, "skipped": skipped}


def main() -> None:
    """Entry point for `python -m app.seed`. Refuses to guess a database."""
    from app.settings.config import get_settings

    settings = get_settings()
    if settings.app_env == "production":
        raise SystemExit(
            "APP_ENV is 'production'; the seed refuses to run. Its users share a password that is "
            "published in this repository, so they must never exist on a deployed instance."
        )
    if not settings.database_url:
        raise SystemExit("DATABASE_URL is not set; the seed refuses to guess a database.")
    result = seed(database_url=settings.database_url)
    print(
        f"seed complete: {result['tenants']} tenant(s) created, {result['skipped']} already present"
        f" ({len(SEED_TENANTS)} tenants, 4 users each, all synthetic)"
    )


if __name__ == "__main__":
    main()
