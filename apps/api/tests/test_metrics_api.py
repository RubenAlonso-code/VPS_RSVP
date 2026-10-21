"""The metrics endpoint's observable contracts (F9-02, ADR 0048 D4).

Pinned here: process-local counters reflect request outcomes (status classes, rate-limited
rejections, authentication outcomes), and `/api/metricsz` — the healthz sibling — is never
rate-limited. Honest scope: counters reset on restart and are per-process; a shared metrics
store is an operator pending.
"""

from __future__ import annotations

from app.main import create_app
from fastapi.testclient import TestClient
from tests.helpers import DEFAULT_PASSWORD, build_harness

_BAD_LOGIN = {"email": "ghost@example.invalid", "password": "wrong"}


def metrics_of(client: TestClient) -> dict[str, int]:
    response = client.get("/api/metricsz")
    assert response.status_code == 200
    return response.json()


class TestRequestCounters:
    def test_status_classes_are_counted(self) -> None:
        harness = build_harness()
        client = TestClient(create_app(identity_service=harness.service))
        for _ in range(3):
            client.get("/api/healthz")
        snapshot = metrics_of(client)
        assert snapshot["requests_2xx"] == 3
        client.get("/api/v1/documents")  # unauthenticated -> 401
        snapshot = metrics_of(client)
        # The previous metricsz read counted itself after its own response, so 4 twos: 3 healthz + 1
        # metricsz. Each read reports everything completed before it starts.
        assert snapshot["requests_2xx"] == 4
        assert snapshot["requests_4xx"] == 1


class TestAuthCounters:
    def test_login_outcomes_are_counted(self) -> None:
        harness = build_harness()
        client = TestClient(create_app(identity_service=harness.service))
        harness.register(email="counter@example.invalid", tenant_slug="tenant")
        assert (
            client.post(
                "/api/v1/auth/login", json={"email": "counter@example.invalid", "password": DEFAULT_PASSWORD}
            ).status_code
            == 200
        )
        for _ in range(2):
            client.post("/api/v1/auth/login", json=_BAD_LOGIN)
        snapshot = metrics_of(client)
        assert snapshot["auth_success_total"] == 1
        assert snapshot["auth_failure_total"] == 2


class TestRateLimitCounter:
    def test_rate_limited_rejections_are_counted(self) -> None:
        harness = build_harness()
        client = TestClient(create_app(identity_service=harness.service))
        for _ in range(10):
            client.post("/api/v1/auth/login", json=_BAD_LOGIN)
        assert client.post("/api/v1/auth/login", json=_BAD_LOGIN).status_code == 429
        snapshot = metrics_of(client)
        assert snapshot["rate_limited_total"] == 1


class TestMetricszExclusion:
    def test_metricsz_is_never_rate_limited(self) -> None:
        harness = build_harness()
        client = TestClient(create_app(identity_service=harness.service))
        for _ in range(241):
            response = client.get("/api/metricsz")
            assert response.status_code == 200, "metricsz is a healthz sibling and never rate-limited"
