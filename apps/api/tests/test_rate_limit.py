"""Rate limiter tests (F9-01, ADR 0046 D1/D2, S1/S2)."""

from datetime import UTC, datetime, timedelta

from app.adapters.rate_limit import RateLimiter, client_key_of
from app.main import create_app
from fastapi.testclient import TestClient
from tests.helpers import DEFAULT_PASSWORD, build_harness

NOW = datetime(2026, 10, 19, 12, 0, 0, tzinfo=UTC)


class FakeRequest:
    """Minimal duck type for client_key_of."""

    def __init__(self, forwarded: str | None = None, host: str | None = "10.0.0.9") -> None:
        self.headers = {"x-forwarded-for": forwarded} if forwarded else {}
        self.client = type("Peer", (), {"host": host})() if host else None


class TestSlidingWindowCore:
    def test_allows_up_to_the_limit(self) -> None:
        limiter = RateLimiter(limit=3, window_seconds=60.0)
        assert all(limiter.allow("k", NOW + timedelta(seconds=i)) for i in range(3))

    def test_denies_beyond_the_limit(self) -> None:
        limiter = RateLimiter(limit=3, window_seconds=60.0)
        for i in range(3):
            limiter.allow("k", NOW + timedelta(seconds=i))
        assert limiter.allow("k", NOW + timedelta(seconds=3)) is False

    def test_window_slides_and_allowance_returns(self) -> None:
        limiter = RateLimiter(limit=3, window_seconds=60.0)
        for i in range(3):
            limiter.allow("k", NOW + timedelta(seconds=i))
        assert limiter.allow("k", NOW + timedelta(seconds=61)) is True

    def test_keys_are_isolated(self) -> None:
        limiter = RateLimiter(limit=1, window_seconds=60.0)
        assert limiter.allow("a", NOW) is True
        assert limiter.allow("b", NOW) is True
        assert limiter.allow("a", NOW) is False

    def test_client_key_prefers_the_first_forwarded_hop(self) -> None:
        assert client_key_of(FakeRequest(forwarded="203.0.113.7, 10.0.0.1")) == "203.0.113.7"

    def test_client_key_falls_back_to_the_peer_host(self) -> None:
        assert client_key_of(FakeRequest()) == "10.0.0.9"


def login(client: TestClient, email: str, password: str, **headers: str):
    return client.post("/api/v1/auth/login", json={"email": email, "password": password}, headers=headers)


class TestLoginLimiting:
    def test_eleventh_login_from_one_client_is_rate_limited(self) -> None:
        harness = build_harness()
        harness.register(email="victim@example.invalid", tenant_slug="tenant")
        client = TestClient(create_app(identity_service=harness.service))
        for _ in range(10):
            assert login(client, "victim@example.invalid", "wrong-password").status_code == 401
        limited = login(client, "victim@example.invalid", "wrong-password")
        assert limited.status_code == 429
        assert limited.json()["error"]["code"] == "rate_limited"

    def test_rotated_clients_still_exhaust_the_email_window(self) -> None:
        harness = build_harness()
        harness.register(email="victim@example.invalid", tenant_slug="tenant")
        client = TestClient(create_app(identity_service=harness.service))
        for hop in range(10):
            response = login(
                client,
                "victim@example.invalid",
                "wrong-password",
                **{"X-Forwarded-For": f"203.0.113.{hop}"},
            )
            assert response.status_code == 401
        rotated = login(
            client,
            "victim@example.invalid",
            "wrong-password",
            **{"X-Forwarded-For": "203.0.113.99"},
        )
        assert rotated.status_code == 429  # the credential window, not the client one

    def test_successful_logins_count_toward_the_client_window(self) -> None:
        harness = build_harness()
        harness.register(email="reader@example.invalid", tenant_slug="tenant")
        client = TestClient(create_app(identity_service=harness.service))
        for _ in range(10):
            assert login(client, "reader@example.invalid", DEFAULT_PASSWORD).status_code == 200
        assert login(client, "reader@example.invalid", DEFAULT_PASSWORD).status_code == 429


class TestApiLimiting:
    def test_api_window_answers_429_after_the_limit(self) -> None:
        harness = build_harness()
        client = TestClient(create_app(identity_service=harness.service))
        codes = [client.get("/api/v1/documents").status_code for _ in range(241)]
        assert codes[0] == 401  # unauthenticated calls still consume the window
        assert codes[-1] == 429
        assert codes[-1] != 401

    def test_api_window_ignores_rotated_cookie_values(self) -> None:
        client = TestClient(create_app(identity_service=build_harness().service))
        codes = [client.get("/api/v1/documents", cookies={"rsvp_session": f"fake-{i}"}).status_code for i in range(241)]
        assert codes[-1] == 429

    def test_health_is_never_rate_limited(self) -> None:
        harness = build_harness()
        client = TestClient(create_app(identity_service=harness.service))
        for _ in range(20):
            response = client.get("/api/healthz")
            assert response.status_code == 200
