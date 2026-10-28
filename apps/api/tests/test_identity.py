"""Identity use cases: registration, authentication, actor resolution, revocation (package F1-01).

The tests are grouped by the guarantee they defend, not by the method they call. The two guarantees that
matter most are that every authentication failure looks identical from outside, and that a session which
should no longer work does not.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from app.adapters.memory.identity import CountingIdGenerator, FixedClock
from app.adapters.security.passwords import DEFAULT_ITERATIONS, Pbkdf2PasswordHasher
from app.application.identity import IdentityService
from app.domain.errors import AccountAlreadyExists, AuthenticationFailed, InvalidValue
from app.domain.identity import CONSENT_VERSION, Role, Session, UserStatus, normalize_email, session_token_hash
from tests.helpers import (
    BASE_TIME,
    DEFAULT_PASSWORD,
    TEST_ITERATIONS,
    TwoTenantFixture,
    build_harness,
    build_two_tenants,
)


class CountingHasher:
    """A hasher that records how many verifications it performed.

    Timing equalisation is a claim about work done on each path. Counting the work is a test of the
    mechanism; measuring the clock on a shared CI runner is a test of the runner.
    """

    def __init__(self, inner: Pbkdf2PasswordHasher) -> None:
        self._inner = inner
        self.verifications = 0

    def hash(self, password: str) -> str:
        return self._inner.hash(password)

    def verify(self, password: str, encoded: str) -> bool:
        self.verifications += 1
        return self._inner.verify(password, encoded)


class TestRegistration:
    def test_creates_a_tenant_and_an_owner_who_is_active(self) -> None:
        harness = build_harness()
        account = harness.register()

        assert account.tenant.slug == "acme"
        assert account.user.role is Role.OWNER
        assert account.user.status is UserStatus.ACTIVE
        assert account.user.tenant_id == account.tenant.id
        assert account.user.created_at == BASE_TIME

    def test_session_token_is_never_stored_as_the_session_identifier(self) -> None:
        """CHECK section-1 security finding: the cookie value was literally sessions.id.

        The presented token must be a secret that only its SHA-256 hash reaches storage, so a
        database or backup leak cannot be replayed as live sessions.
        """
        harness = build_harness()
        harness.register()
        session = harness.login()

        assert session.token is not None
        assert session.token != session.id
        # The token resolves; the internal identifier does not authenticate.
        actor = harness.service.resolve_actor(session_id=session.token)
        assert actor.user_id == session.user_id
        with pytest.raises(AuthenticationFailed):
            # Presenting the stored identifier is not authentication: the token is the secret.
            harness.service.resolve_actor(session_id=session.id)

    def test_normalises_the_address_so_case_cannot_create_a_second_account(self) -> None:
        harness = build_harness()
        account = harness.register(email="  Owner@Example.INVALID  ")
        assert account.user.email == "owner@example.invalid"
        assert harness.users.find_by_email("owner@example.invalid") is not None

    def test_stores_a_credential_that_is_not_the_password(self) -> None:
        harness = build_harness()
        account = harness.register()
        credential = harness.credentials.get_for_user(account.user.id)

        assert credential is not None
        assert DEFAULT_PASSWORD not in credential.encoded_hash
        assert credential.encoded_hash.startswith("pbkdf2_sha256$")

    def test_keeps_the_credential_out_of_the_user_record(self) -> None:
        # The separation is the point: a user record is serialised into responses, a secret is not.
        harness = build_harness()
        account = harness.register()
        assert not hasattr(account.user, "password_hash")
        assert DEFAULT_PASSWORD not in repr(account.user)

    def test_two_accounts_with_the_same_password_get_different_hashes(self) -> None:
        harness = build_harness()
        first = harness.register(email="a@example.invalid", tenant_slug="a")
        second = harness.register(email="b@example.invalid", tenant_slug="b")
        assert (
            harness.credentials.get_for_user(first.user.id).encoded_hash
            != harness.credentials.get_for_user(second.user.id).encoded_hash
        )

    def test_rejects_a_duplicate_address(self) -> None:
        harness = build_harness()
        harness.register()
        with pytest.raises(AccountAlreadyExists):
            harness.register(email="owner@example.invalid", tenant_slug="other")

    @pytest.mark.parametrize(
        "bad_email",
        ["", "not-an-address", "two@@example.invalid", "no-domain@localhost", "with space@example.invalid"],
    )
    def test_rejects_an_unusable_address(self, bad_email: str) -> None:
        harness = build_harness()
        with pytest.raises(InvalidValue):
            harness.register(email=bad_email)

    @pytest.mark.parametrize("bad_password", ["", "x" * 5000, "123456789", "12345678"])
    def test_rejects_an_unacceptable_password(self, bad_password: str) -> None:
        harness = build_harness()
        with pytest.raises(InvalidValue):
            harness.register(password=bad_password)

    def test_accepts_a_minimum_length_password(self) -> None:
        harness = build_harness()
        registered = harness.register(password="x" * 10)
        assert registered.user.id

    def test_rejects_an_unusable_tenant_identifier(self) -> None:
        harness = build_harness()
        with pytest.raises(InvalidValue):
            harness.register(tenant_slug="Not A Slug")


class TestAuthentication:
    def test_returns_a_session_bound_to_the_user_and_tenant(self) -> None:
        harness = build_harness()
        account = harness.register()
        session = harness.login()

        assert session.user_id == account.user.id
        assert session.tenant_id == account.tenant.id
        assert session.revoked_at is None
        assert session.consent_version == CONSENT_VERSION

    def test_session_expires_after_the_configured_lifetime(self) -> None:
        harness = build_harness(session_ttl=timedelta(hours=2))
        harness.register()
        session = harness.login()
        assert session.expires_at - session.created_at == timedelta(hours=2)

    def test_records_the_consent_version_in_force(self) -> None:
        harness = build_harness()
        harness.register()
        session = harness.login()
        assert session.consent_version == CONSENT_VERSION

    @pytest.mark.parametrize(
        ("email", "password"),
        [
            ("owner@example.invalid", "the wrong password"),
            ("nobody@example.invalid", DEFAULT_PASSWORD),
            ("not-an-address", DEFAULT_PASSWORD),
        ],
        ids=["wrong-password", "unknown-account", "malformed-address"],
    )
    def test_every_failure_raises_the_same_error(self, email: str, password: str) -> None:
        harness = build_harness()
        harness.register()
        with pytest.raises(AuthenticationFailed) as caught:
            harness.login(email=email, password=password)
        assert str(caught.value) == ""
        assert caught.value.args == ()

    def test_a_malformed_address_is_not_reported_as_a_validation_error(self) -> None:
        # Reporting it as validation would tell a caller which addresses are even well formed.
        harness = build_harness()
        with pytest.raises(AuthenticationFailed):
            harness.login(email="not-an-address")

    @pytest.mark.parametrize("status", [UserStatus.SUSPENDED, UserStatus.DELETED])
    def test_an_inactive_account_cannot_authenticate(self, status: UserStatus) -> None:
        harness = build_harness()
        account = harness.register()
        harness.users._by_id[account.user.id] = type(account.user)(
            id=account.user.id,
            tenant_id=account.user.tenant_id,
            email=account.user.email,
            display_name=account.user.display_name,
            role=account.user.role,
            status=status,
            created_at=account.user.created_at,
        )
        with pytest.raises(AuthenticationFailed):
            harness.login()

    def test_the_reason_is_recorded_in_the_audit_log(self) -> None:
        # The reason must exist for an investigation, and it must exist only there.
        harness = build_harness()
        harness.register()

        with pytest.raises(AuthenticationFailed):
            harness.login(password="wrong")
        with pytest.raises(AuthenticationFailed):
            harness.login(email="nobody@example.invalid")

        reasons = harness.audit.reasons_for("authenticate")
        assert "wrong password" in reasons
        assert "unknown account" in reasons

    def test_both_failures_record_the_same_outcome(self) -> None:
        # If the outcome differed, the audit log itself would become the enumeration oracle.
        harness = build_harness()
        harness.register()
        with pytest.raises(AuthenticationFailed):
            harness.login(password="wrong")
        with pytest.raises(AuthenticationFailed):
            harness.login(email="nobody@example.invalid")
        assert set(harness.audit.outcomes_for("authenticate")) == {"denied"}

    def test_an_unknown_account_performs_the_same_number_of_verifications_as_a_wrong_password(self) -> None:
        # The mechanism behind timing equalisation, tested by counting work rather than by racing a clock.
        harness = build_harness()
        harness.register()
        counting = CountingHasher(harness.hasher)
        service = IdentityService(
            tenants=harness.tenants,
            users=harness.users,
            credentials=harness.credentials,
            sessions=harness.sessions,
            hasher=counting,
            identifiers=CountingIdGenerator(),
            clock=harness.clock,
            audit=harness.audit,
        )

        counting.verifications = 0
        with pytest.raises(AuthenticationFailed):
            service.authenticate(email="owner@example.invalid", password="wrong")
        wrong_password_calls = counting.verifications

        counting.verifications = 0
        with pytest.raises(AuthenticationFailed):
            service.authenticate(email="nobody@example.invalid", password="wrong")
        unknown_account_calls = counting.verifications

        assert wrong_password_calls == 1
        assert unknown_account_calls == wrong_password_calls


class TestActorResolution:
    def test_resolves_a_valid_session_into_an_actor(self) -> None:
        harness = build_harness()
        account = harness.register()
        actor = harness.actor_for(harness.login())

        assert actor.user_id == account.user.id
        assert actor.tenant_id == account.tenant.id
        assert actor.role is Role.OWNER

    @pytest.mark.parametrize("session_id", [None, "", "no-such-session"])
    def test_an_unusable_session_identifier_does_not_resolve(self, session_id: str | None) -> None:
        harness = build_harness()
        with pytest.raises(AuthenticationFailed):
            harness.service.resolve_actor(session_id=session_id)

    def test_an_expired_session_does_not_resolve(self) -> None:
        harness = build_harness(session_ttl=timedelta(minutes=30))
        harness.register()
        session = harness.login()

        harness.clock.advance(timedelta(minutes=29))
        assert harness.service.resolve_actor(session_id=session.token).user_id == session.user_id

        harness.clock.advance(timedelta(minutes=1))
        with pytest.raises(AuthenticationFailed):
            harness.service.resolve_actor(session_id=session.token)

    def test_a_session_is_invalid_exactly_at_its_expiry_moment(self) -> None:
        harness = build_harness(session_ttl=timedelta(minutes=10))
        harness.register()
        session = harness.login()

        harness.clock.set(session.expires_at - timedelta(microseconds=1))
        assert harness.service.resolve_actor(session_id=session.token) is not None

        harness.clock.set(session.expires_at)
        with pytest.raises(AuthenticationFailed):
            harness.service.resolve_actor(session_id=session.token)

    def test_a_revoked_session_does_not_resolve(self) -> None:
        harness = build_harness()
        harness.register()
        session = harness.login()
        harness.service.revoke_session(session_id=session.token)

        with pytest.raises(AuthenticationFailed):
            harness.service.resolve_actor(session_id=session.token)

    def test_a_revoked_session_does_not_become_valid_again_when_the_clock_moves(self) -> None:
        harness = build_harness()
        harness.register()
        session = harness.login()
        harness.service.revoke_session(session_id=session.token)
        harness.clock.advance(timedelta(seconds=1))
        with pytest.raises(AuthenticationFailed):
            harness.service.resolve_actor(session_id=session.token)

    def test_a_session_whose_holder_is_missing_does_not_resolve(self) -> None:
        harness = build_harness()
        harness.register()
        session = harness.login()
        harness.users._by_id.clear()
        with pytest.raises(AuthenticationFailed):
            harness.service.resolve_actor(session_id=session.token)

    def test_a_session_whose_tenant_disagrees_with_its_holder_does_not_resolve(self) -> None:
        # Inconsistent state between a session and its holder. The safe answer is to trust neither.
        harness = build_harness()
        account = harness.register()
        session = harness.login()
        harness.users._by_id[account.user.id] = type(account.user)(
            id=account.user.id,
            tenant_id="a-different-tenant",
            email=account.user.email,
            display_name=account.user.display_name,
            role=account.user.role,
            status=account.user.status,
            created_at=account.user.created_at,
        )
        with pytest.raises(AuthenticationFailed):
            harness.service.resolve_actor(session_id=session.token)

    def test_every_resolution_failure_is_the_same_error(self) -> None:
        harness = build_harness()
        harness.register()
        session = harness.login()
        harness.service.revoke_session(session_id=session.token)

        for session_id in (None, "unknown", session.id):
            with pytest.raises(AuthenticationFailed) as caught:
                harness.service.resolve_actor(session_id=session_id)
            assert str(caught.value) == ""
            assert caught.value.args == ()


class TestRevocation:
    def test_revoking_an_unknown_session_is_not_an_error(self) -> None:
        # Reporting "no such session" would let a caller probe which identifiers are live.
        harness = build_harness()
        harness.service.revoke_session(session_id="no-such-session")
        assert harness.audit.outcomes_for("revoke_session") == ["noop"]

    def test_revoking_twice_keeps_the_first_moment_of_revocation(self) -> None:
        harness = build_harness()
        harness.register()
        session = harness.login()

        harness.service.revoke_session(session_id=session.token)
        first = harness.sessions.get_by_token_hash(session_token_hash(session.token))
        assert isinstance(first, Session) and first.revoked_at == BASE_TIME

        harness.clock.advance(timedelta(hours=1))
        harness.service.revoke_session(session_id=session.token)
        second = harness.sessions.get_by_token_hash(session_token_hash(session.token))
        assert isinstance(second, Session) and second.revoked_at == first.revoked_at

    def test_revoking_all_sessions_leaves_none_usable(self) -> None:
        harness = build_harness()
        account = harness.register()
        sessions = [harness.login() for _ in range(3)]

        revoked = harness.service.revoke_all_sessions(user_id=account.user.id)
        assert revoked == 3
        for session in sessions:
            with pytest.raises(AuthenticationFailed):
                harness.service.resolve_actor(session_id=session.token)

    def test_revoking_all_sessions_reports_only_the_active_ones(self) -> None:
        harness = build_harness()
        account = harness.register()
        first = harness.login()
        harness.login()
        harness.service.revoke_session(session_id=first.token)

        assert harness.service.revoke_all_sessions(user_id=account.user.id) == 1

    def test_revoking_all_sessions_for_an_unknown_user_is_harmless(self) -> None:
        harness = build_harness()
        assert harness.service.revoke_all_sessions(user_id="no-such-user") == 0

    def test_revoking_one_session_leaves_the_others_working(self) -> None:
        harness = build_harness()
        harness.register()
        first = harness.login()
        second = harness.login()

        harness.service.revoke_session(session_id=first.token)
        assert harness.service.resolve_actor(session_id=second.token) is not None


class TestTwoTenantFixture:
    def test_the_helper_builds_two_genuinely_separate_tenants(self) -> None:
        fixture = build_two_tenants()
        assert fixture.first_actor.tenant_id != fixture.second_actor.tenant_id
        assert fixture.first_actor.user_id != fixture.second_actor.user_id
        assert len(fixture.harness.users.list_for_tenant(fixture.first_actor.tenant_id)) == 1
        assert len(fixture.harness.users.list_for_tenant(fixture.second_actor.tenant_id)) == 1

    def test_each_session_resolves_only_to_its_own_tenant(self) -> None:
        fixture = build_two_tenants()
        resolved_first = fixture.harness.service.resolve_actor(session_id=fixture.first_session.token)
        resolved_second = fixture.harness.service.resolve_actor(session_id=fixture.second_session.token)

        assert resolved_first.tenant_id == fixture.first_actor.tenant_id
        assert resolved_second.tenant_id == fixture.second_actor.tenant_id
        assert resolved_first.tenant_id != resolved_second.tenant_id

    def test_revoking_one_tenants_session_does_not_touch_the_other(self) -> None:
        fixture = build_two_tenants()
        fixture.harness.service.revoke_session(session_id=fixture.first_session.token)

        with pytest.raises(AuthenticationFailed):
            fixture.harness.service.resolve_actor(session_id=fixture.first_session.token)
        assert fixture.harness.service.resolve_actor(session_id=fixture.second_session.token) is not None

    def test_the_fixture_type_is_the_documented_one(self) -> None:
        assert isinstance(build_two_tenants(), TwoTenantFixture)


class TestPasswordHasher:
    """The hasher is a security boundary of its own, so it is tested directly."""

    def test_a_hash_verifies_against_its_own_password(self) -> None:
        hasher = Pbkdf2PasswordHasher(iterations=TEST_ITERATIONS)
        encoded = hasher.hash("a password")
        assert hasher.verify("a password", encoded) is True

    def test_a_hash_does_not_verify_against_another_password(self) -> None:
        hasher = Pbkdf2PasswordHasher(iterations=TEST_ITERATIONS)
        assert hasher.verify("another password", hasher.hash("a password")) is False

    @pytest.mark.parametrize(
        "malformed",
        [
            "",
            "not-a-hash",
            "pbkdf2_sha256$1000$onlythree",
            "md5$1000$c2FsdA==$aGFzaA==",
            "pbkdf2_sha256$x$c2FsdA==$aGFzaA==",
        ],
    )
    def test_a_malformed_hash_returns_false_rather_than_raising(self, malformed: str) -> None:
        # Raising here would be a failure mode distinguishable from a wrong password.
        hasher = Pbkdf2PasswordHasher(iterations=TEST_ITERATIONS)
        assert hasher.verify("anything", malformed) is False

    def test_a_hash_written_with_other_parameters_still_verifies(self) -> None:
        # Raising the cost must not lock anyone out, which is why the parameters travel inside the hash.
        weak = Pbkdf2PasswordHasher(iterations=1_000).hash("a password")
        assert Pbkdf2PasswordHasher(iterations=999_999).verify("a password", weak) is True

    def test_the_production_default_is_not_lowered_to_make_tests_fast(self) -> None:
        assert DEFAULT_ITERATIONS >= 600_000


class TestNormalization:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("Owner@Example.Invalid", "owner@example.invalid"),
            ("  spaced@example.invalid ", "spaced@example.invalid"),
        ],
    )
    def test_addresses_are_canonical(self, raw: str, expected: str) -> None:
        assert normalize_email(raw) == expected

    def test_a_usable_clock_is_required(self) -> None:
        from datetime import datetime

        with pytest.raises(ValueError):
            FixedClock(datetime(2026, 10, 8, 12, 0))
