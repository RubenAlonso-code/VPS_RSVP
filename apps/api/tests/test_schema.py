#!/usr/bin/env python3
"""Schema tests for migration 0001 (package F1-02).

Standard library and the API's own persistence stack only, executed directly inside the API container:

    make test-schema        # mounts apps/api into the container and runs this file
    # equivalently:
    docker compose run --rm --no-deps -T -v "$(PWD)/apps/api:/src:ro" api \
        sh -c "cd /src && python tests/test_schema.py"

`make test` (the hermetic unit gate) also collects this file under pytest; there it SKIPS, because a
host without PostgreSQL cannot run it. A database is required, and the tests say so instead of faking
one: they connect to the server named by `TEST_DATABASE_URL` (falling back to `DATABASE_URL`, which
Compose always sets inside the container) and skip when neither is set or the server is unreachable.

The tests never touch the database named in the URL. They create a **throwaway database on the same
server** (the container user is the instance superuser, so `CREATE DATABASE` is available), run the
Alembic migrations against it, and drop it afterwards. Running them against the live `rsvp` database
would destroy local data; this module's whole design exists to make that impossible.

Migrations are run programmatically (`alembic.command`) with a `Config` whose `script_location` is the
mounted migrations directory and whose `sqlalchemy.url` is the throwaway database. `migrations/env.py`
actually reads the `DATABASE_URL` environment variable, so the variable is swapped for the duration of
a migration run and restored afterwards — the config option is set as well, as the documented intent.
"""

from __future__ import annotations

import os
import sys
import unittest
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

# When run as a script, sys.path[0] is tests/, so the app package would not be importable. Adding the
# API root mirrors what migrations/env.py does for the same reason.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from app import seed
from app.adapters.runtime import build_identity_service
from app.adapters.security.passwords import Pbkdf2PasswordHasher
from app.adapters.sqlalchemy_repos import (
    SqlAlchemyCredentialRepository,
    SqlAlchemyTenantRepository,
    SqlAlchemyUserRepository,
)
from app.domain.errors import AuthenticationFailed
from app.domain.identity import PasswordCredential, Role, Tenant, User, UserStatus
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import IntegrityError, OperationalError

API_ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS_DIR = API_ROOT / "migrations"

# The complete inventory migration 0001 creates. A migration that silently stops creating one of these
# must fail here, not in production.
TABLES = ("tenants", "users", "password_credentials", "sessions", "audit_events")
PRIMARY_KEYS = {
    "tenants": "pk_tenants",
    "users": "pk_users",
    "password_credentials": "pk_password_credentials",
    "sessions": "pk_sessions",
    "audit_events": "pk_audit_events",
}
UNIQUE_CONSTRAINTS = {
    "tenants": {"uq_tenants_slug"},
    "users": {"uq_users_email"},
}
FOREIGN_KEYS = {
    "users": {"fk_users_tenant_id"},
    "password_credentials": {"fk_password_credentials_user_id"},
    "sessions": {"fk_sessions_user_id", "fk_sessions_tenant_id"},
    "audit_events": {"fk_audit_events_actor_user_id", "fk_audit_events_tenant_id"},
}
CHECK_CONSTRAINTS = {"users": {"ck_users_role", "ck_users_status"}}
INDEXES = {
    "users": {"ix_users_tenant_id"},
    "sessions": {"ix_sessions_user_id", "ix_sessions_tenant_id"},
    "audit_events": {
        "ix_audit_events_tenant_id",
        "ix_audit_events_actor_user_id",
        "ix_audit_events_created_at",
    },
}

# Hashing at the production cost (600k iterations) would make a suite that hashes a dozen passwords
# take minutes; the low count is what tests/helpers.py uses, for the same recorded reason.
TEST_ITERATIONS = 1_000

# The maintenance database of the official PostgreSQL image. The throwaway database is created from a
# connection to it, never from a connection to the live database named in the URL.
MAINTENANCE_DATABASE = "postgres"


def _database_url() -> str | None:
    """Return the URL of a reachable PostgreSQL server, or None when the tests must skip."""
    return os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL") or None


def _fast_hasher() -> Pbkdf2PasswordHasher:
    return Pbkdf2PasswordHasher(iterations=TEST_ITERATIONS)


class ThrowawayDatabase:
    """A short-lived database on the same server as the configured URL, dropped on `drop`.

    The name carries the process id and a random suffix, so concurrent runs cannot collide, and
    `DROP DATABASE IF EXISTS` clears anything a crashed earlier run may have left behind. Only
    databases this module generates are ever dropped; the live database named in the configured URL
    is never named here.
    """

    def __init__(self, base_url: str) -> None:
        self._base_url = base_url
        self.name = f"rsvp_schema_test_{os.getpid()}_{uuid.uuid4().hex[:8]}"
        self._admin_engine = sa.create_engine(_as_maintenance_url(base_url))
        self._execute_admin(f'DROP DATABASE IF EXISTS "{self.name}"')
        self._execute_admin(f'CREATE DATABASE "{self.name}"')

    @property
    def url(self) -> str:
        """The URL of the throwaway database, same server and driver as the configured URL.

        `render_as_string(hide_password=False)` is required: `str(url)` masks the password with
        `***` by design, which would produce a URL that authenticates against nothing.
        """
        return make_url(self._base_url).set(database=self.name).render_as_string(hide_password=False)

    def drop(self) -> None:
        """Terminate remaining backends, then drop the database and the admin engine.

        Termination is needed because the engines built inside `build_identity_service` are not
        reachable for disposal; a still-open pooled connection would make DROP DATABASE fail with
        "database is being accessed by other users". The database exists only for these tests, so
        terminating its sessions is safe.
        """
        self._execute_admin(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = :name AND pid <> pg_backend_pid()",
            {"name": self.name},
        )

        self._execute_admin(f'DROP DATABASE IF EXISTS "{self.name}"')
        self._admin_engine.dispose()

    def _execute_admin(self, statement: str, parameters: dict[str, str] | None = None) -> None:
        with self._admin_engine.connect() as connection:
            # CREATE/DROP DATABASE cannot run inside a transaction; autocommit is required.
            connection = connection.execution_options(isolation_level="AUTOCOMMIT")
            connection.execute(sa.text(statement), parameters or {})


def _as_maintenance_url(base_url: str) -> URL:
    """The configured URL pointed at the server's maintenance database instead of the live one."""
    return make_url(base_url).set(database=MAINTENANCE_DATABASE)


@contextmanager
def _alembic_config(database_url: str) -> Iterator[Config]:
    """A programmatic Alembic configuration aimed at the mounted migrations and the throwaway DB.

    `migrations/env.py` ignores `sqlalchemy.url` and reads the `DATABASE_URL` environment variable, so
    the variable is swapped for the duration of the run and restored afterwards; whatever the caller
    had configured is left exactly as it was.
    """
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    # Documentation of intent; env.py takes the URL from the environment variable set below.
    config.set_main_option("sqlalchemy.url", database_url)
    previous = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = database_url
    try:
        yield config
    finally:
        if previous is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous


def upgrade_head(database_url: str) -> None:
    """Migrate the throwaway database to head. Idempotent: Alembic no-ops when already there."""
    with _alembic_config(database_url) as config:
        command.upgrade(config, "head")


def downgrade_base(database_url: str) -> None:
    with _alembic_config(database_url) as config:
        command.downgrade(config, "base")


def _index_names(inspector: sa.Inspector, table: str) -> set[str]:
    names: set[str] = set()
    for index in inspector.get_indexes(table):
        name = index["name"]
        if name is not None:
            names.add(name)
    return names


def _constraint_names(inspector: sa.Inspector, getter: str, table: str) -> set[str]:
    names: set[str] = set()
    for row in getattr(inspector, getter)(table):
        name = row["name"]
        if name is not None:
            names.add(name)
    return names


def assert_0001_schema(test: unittest.TestCase, inspector: sa.Inspector) -> None:
    """Assert the complete 0001 inventory: every table, index, and named constraint exists."""
    tables = set(inspector.get_table_names())
    for table in TABLES:
        test.assertIn(table, tables, f"table {table} missing after upgrade")
        test.assertEqual(
            inspector.get_pk_constraint(table)["name"],
            PRIMARY_KEYS[table],
            f"primary key of {table} missing or renamed",
        )
    for table, expected in UNIQUE_CONSTRAINTS.items():
        test.assertLessEqual(expected, _constraint_names(inspector, "get_unique_constraints", table))
    for table, expected in FOREIGN_KEYS.items():
        test.assertLessEqual(expected, _constraint_names(inspector, "get_foreign_keys", table))
    for table, expected in CHECK_CONSTRAINTS.items():
        test.assertLessEqual(expected, _constraint_names(inspector, "get_check_constraints", table))
    for table, expected in INDEXES.items():
        test.assertLessEqual(expected, _index_names(inspector, table))


def insert_user_row(
    engine: sa.Engine,
    *,
    tenant_id: uuid.UUID,
    email: str,
    role: str = Role.MEMBER.value,
    status: str = UserStatus.ACTIVE.value,
) -> None:
    """Insert a user row bypassing the domain, for tests of the storage constraints themselves."""
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO users (id, tenant_id, email, display_name, role, status, created_at)"
                " VALUES (:id, :tenant_id, :email, :display_name, :role, :status, :created_at)"
            ),
            {
                "id": uuid.uuid4(),
                "tenant_id": tenant_id,
                "email": email,
                "display_name": "Storage Probe",
                "role": role,
                "status": status,
                "created_at": datetime.now(UTC),
            },
        )


class SchemaTestBase(unittest.TestCase):
    """A test class sharing one throwaway database, created in setUpClass and dropped afterwards.

    Subclasses that need the 0001 schema call `upgrade_head` themselves (it is idempotent); the
    migration round-trip class manages the migration state inside its own test instead.
    """

    database: ThrowawayDatabase
    engine: sa.Engine

    @classmethod
    def setUpClass(cls) -> None:
        url = _database_url()
        if url is None:
            raise unittest.SkipTest(
                "no TEST_DATABASE_URL or DATABASE_URL is set; schema tests need PostgreSQL"
                " (run them with `make test-schema`)"
            )
        try:
            cls.database = ThrowawayDatabase(url)
        except OperationalError as error:
            raise unittest.SkipTest(f"PostgreSQL is not reachable: {error}") from error
        cls.addClassCleanup(cls.database.drop)
        cls.engine = sa.create_engine(cls.database.url)
        cls.addClassCleanup(cls.engine.dispose)

    @classmethod
    def migrate_to_head(cls) -> None:
        upgrade_head(cls.database.url)


class MigrationRoundTripTest(SchemaTestBase):
    """The empty round trip: upgrade, downgrade, upgrade against a database that starts empty."""

    def test_empty_round_trip_creates_the_full_0001_inventory_twice(self) -> None:
        fresh = sa.inspect(self.engine)
        for table in TABLES:
            self.assertNotIn(table, fresh.get_table_names(), "a fresh throwaway database is not empty")

        upgrade_head(self.database.url)
        assert_0001_schema(self, sa.inspect(self.engine))
        self.assertEqual(
            sa.inspect(self.engine).get_table_names().count("alembic_version"),
            1,
            "Alembic's own bookkeeping table is missing",
        )

        downgrade_base(self.database.url)
        after_downgrade = set(sa.inspect(self.engine).get_table_names())
        for table in TABLES:
            self.assertNotIn(table, after_downgrade, f"downgrade left {table} behind")

        upgrade_head(self.database.url)
        assert_0001_schema(self, sa.inspect(self.engine))


class PopulatedRoundTripTest(SchemaTestBase):
    """Data written through the durable composition is still there for a fresh composition."""

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.migrate_to_head()

    def test_rows_survive_a_fresh_service_instance(self) -> None:
        slug = "round-trip-tenant"
        email = f"owner-{uuid.uuid4().hex[:8]}@roundtrip.invalid"
        password = "correct horse battery staple"

        first = build_identity_service(database_url=self.database.url, hasher=_fast_hasher())
        account = first.register(email=email, display_name="Round Trip", password=password, tenant_slug=slug)
        session = first.authenticate(email=email, password=password)
        actor = first.resolve_actor(session_id=session.token)
        first.revoke_session(session_id=session.token)

        second = build_identity_service(database_url=self.database.url, hasher=_fast_hasher())
        # The fresh service re-reads the session and its holder from storage; a revoked session must
        # fail to resolve exactly because both rows survived with the revocation intact.
        with self.assertRaises(AuthenticationFailed):
            second.resolve_actor(session_id=session.token)

        # Explicit row checks through the public repositories, so the assertions do not depend on
        # the use cases having a code path that touches every table.
        tenants = SqlAlchemyTenantRepository(self.engine)
        users = SqlAlchemyUserRepository(self.engine)
        credentials = SqlAlchemyCredentialRepository(self.engine)
        tenant = tenants.find_by_slug(slug)
        user = users.find_by_email(email)
        self.assertIsNotNone(tenant, "tenant did not survive the round trip")
        self.assertIsNotNone(user, "user did not survive the round trip")
        assert tenant is not None and user is not None
        self.assertEqual(tenant.id, account.tenant.id)
        self.assertEqual(user.id, account.user.id)
        self.assertEqual(user.role, Role.OWNER)
        self.assertIsNotNone(credentials.get_for_user(user.id), "the password verifier did not survive")
        self.assertEqual(actor.user_id, user.id)

        with self.engine.connect() as connection:
            audit_rows = connection.execute(
                sa.text("SELECT COUNT(*) FROM audit_events WHERE tenant_id = :tenant_id"),
                {"tenant_id": uuid.UUID(tenant.id)},
            ).scalar_one()
        self.assertGreater(audit_rows, 0, "the durable audit log wrote nothing")


class ConstraintTest(SchemaTestBase):
    """The storage constraints themselves: uniqueness, foreign keys, CHECKs, and tenant indexes."""

    tenants: SqlAlchemyTenantRepository
    users: SqlAlchemyUserRepository
    credentials: SqlAlchemyCredentialRepository

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.migrate_to_head()
        cls.tenants = SqlAlchemyTenantRepository(cls.engine)
        cls.users = SqlAlchemyUserRepository(cls.engine)
        cls.credentials = SqlAlchemyCredentialRepository(cls.engine)

    def _tenant(self) -> Tenant:
        tenant = Tenant(id=str(uuid.uuid4()), slug=f"constraint-{uuid.uuid4().hex[:8]}", created_at=datetime.now(UTC))
        self.tenants.add(tenant)
        return tenant

    def _user(self, *, tenant_id: str, email: str) -> User:
        moment = datetime.now(UTC)
        user = User(
            id=str(uuid.uuid4()),
            tenant_id=tenant_id,
            email=email,
            display_name="Constraint Probe",
            role=Role.MEMBER,
            status=UserStatus.ACTIVE,
            created_at=moment,
        )
        self.users.add(user)
        self.credentials.add(
            PasswordCredential(user_id=user.id, encoded_hash="stub", created_at=moment, updated_at=moment)
        )
        return user

    def test_duplicate_email_raises_valueerror_from_the_user_repository(self) -> None:
        tenant_id = self._tenant().id
        email = f"dup-{uuid.uuid4().hex[:8]}@constraint.invalid"
        self._user(tenant_id=tenant_id, email=email)
        with self.assertRaises(ValueError):
            self._user(tenant_id=tenant_id, email=email)

    def test_duplicate_slug_raises_valueerror_from_the_tenant_repository(self) -> None:
        first = self._tenant()
        second = Tenant(id=str(uuid.uuid4()), slug=first.slug, created_at=datetime.now(UTC))
        with self.assertRaises(ValueError):
            self.tenants.add(second)

    def test_a_user_of_an_unknown_tenant_is_rejected_by_the_foreign_key(self) -> None:
        with self.assertRaises(IntegrityError) as caught:
            insert_user_row(self.engine, tenant_id=uuid.uuid4(), email=f"orphan-{uuid.uuid4().hex[:8]}@x.invalid")
        self.assertIn("fk_users_tenant_id", str(caught.exception), "the tenant foreign key did not fire")

    def test_an_invalid_role_is_rejected_by_the_check_constraint(self) -> None:
        with self.assertRaises(IntegrityError) as caught:
            insert_user_row(
                self.engine,
                tenant_id=uuid.UUID(self._tenant().id),
                email=f"role-{uuid.uuid4().hex[:8]}@x.invalid",
                role="wizard",
            )
        self.assertIn("ck_users_role", str(caught.exception), "the role CHECK did not fire")

    def test_an_invalid_status_is_rejected_by_the_check_constraint(self) -> None:
        with self.assertRaises(IntegrityError) as caught:
            insert_user_row(
                self.engine,
                tenant_id=uuid.UUID(self._tenant().id),
                email=f"status-{uuid.uuid4().hex[:8]}@x.invalid",
                status="vacationing",
            )
        self.assertIn("ck_users_status", str(caught.exception), "the status CHECK did not fire")

    def test_tenant_indexes_exist_on_users_and_sessions(self) -> None:
        inspector = sa.inspect(self.engine)
        users_indexes = _index_names(inspector, "users")
        sessions_indexes = _index_names(inspector, "sessions")
        self.assertIn("ix_users_tenant_id", users_indexes)
        self.assertIn("ix_sessions_tenant_id", sessions_indexes)
        self.assertIn("ix_sessions_user_id", sessions_indexes)


class SeedTest(SchemaTestBase):
    """The synthetic seed: idempotent, role-complete, and free of any real-looking data."""

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        # A clean slate, so the exact counts below mean something regardless of test order.
        downgrade_base(cls.database.url)
        cls.migrate_to_head()

    def _stored_users(self) -> Sequence[sa.Row]:
        with self.engine.connect() as connection:
            return connection.execute(
                sa.text("SELECT email, display_name, role, tenant_id FROM users ORDER BY email")
            ).all()

    def _stored_slugs(self) -> set[str]:
        with self.engine.connect() as connection:
            return {row.slug for row in connection.execute(sa.text("SELECT slug FROM tenants"))}

    def test_seed_creates_only_synthetic_data(self) -> None:
        seed.seed(database_url=self.database.url)

        expected_slugs = {tenant.slug for tenant in seed.SEED_TENANTS}
        self.assertEqual(self._stored_slugs(), expected_slugs, "the seed created unexpected tenants")
        users = self._stored_users()
        self.assertEqual(len(users), 4 * len(seed.SEED_TENANTS), "the seed did not create 4 users per tenant")
        for row in users:
            self.assertTrue(row.email.endswith(".invalid"), f"{row.email} is not a reserved synthetic address")
            self.assertTrue(row.display_name, "a seeded user has no display name")
        for tenant in seed.SEED_TENANTS:
            with self.engine.connect() as connection:
                roles = {
                    row.role
                    for row in connection.execute(
                        sa.text("SELECT u.role FROM users u JOIN tenants t ON t.id = u.tenant_id WHERE t.slug = :slug"),
                        {"slug": tenant.slug},
                    )
                }
            self.assertEqual(roles, {role.value for role in Role}, f"tenant {tenant.slug} is not role-complete")

    def test_seed_is_idempotent(self) -> None:
        seed.seed(database_url=self.database.url)
        before = self._stored_users()
        seed.seed(database_url=self.database.url)
        self.assertEqual(self._stored_users(), before, "a second seed run changed the data")


if __name__ == "__main__":
    unittest.main()
