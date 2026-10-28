"""The authentication endpoints over HTTP: session lifecycle, CSRF, and non-enumeration.

The unit tests (`test_identity.py`, `test_policy.py`) prove the use cases and the policy. These tests
prove the transport keeps the same promises once HTTP, cookies, and envelopes are involved: that
failure shapes stay identical across reasons, that the session cookie is not readable by page
scripts, that a cookie-authenticated write without the CSRF token fails, and that a session which
should no longer work does not.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from app.api.schemas import ErrorBody, ErrorEnvelope
from app.application.identity import DEFAULT_SESSION_TTL
from app.main import create_app
from fastapi.testclient import TestClient
from tests.helpers import DEFAULT_PASSWORD, build_harness

CSRF_HEADER = "X-CSRF-Token"
SESSION_TTL_PLUS_ONE = DEFAULT_SESSION_TTL + timedelta(seconds=1)


@pytest.fixture()
def client():
    """A test client around an application wired to a movable-clock identity service."""
    harness = build_harness()
    app = create_app(identity_service=harness.service)
    return TestClient(app), harness


def _csrf_token(http: TestClient) -> str:
    """The CSRF token the application set at login, read from the cookie jar."""
    return http.cookies["rsvp_csrf"]


def _register(http: TestClient, email: str = "owner@example.invalid", slug: str = "acme") -> dict:
    response = http.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "display_name": "Ada",
            "password": DEFAULT_PASSWORD,
            "tenant_slug": slug,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _login(http: TestClient, email: str = "owner@example.invalid") -> object:
    """Log in through the API and return the response, so tests may inspect headers."""
    response = http.post("/api/v1/auth/login", json={"email": email, "password": DEFAULT_PASSWORD})
    assert response.status_code == 200, response.text
    return response


def _error_of(response) -> ErrorBody:
    """Parse the error envelope and return its body, the part that must not vary.

    The envelope also carries `request_id`, which differs on every request by design; comparing the
    bodies asserts that status, code, message, and details are identical, and nothing else.
    """
    assert response.headers["content-type"].startswith("application/json")
    return ErrorEnvelope.model_validate(response.json()).error


# --------------------------------------------------------------------- registration


def test_registration_rejects_a_short_password_without_creating_an_account(client) -> None:
    http, _ = client
    response = http.post(
        "/api/v1/auth/register",
        json={
            "email": "short@example.invalid",
            "display_name": "Ada",
            "password": "1234",
            "tenant_slug": "short-pw",
        },
    )
    assert response.status_code == 422
    # No account was created (CHECK 1.2: the weak registration must not sign the user in).
    assert (
        http.post(
            "/api/v1/auth/login",
            json={"email": "short@example.invalid", "password": "1234"},
        ).status_code
        == 401
    )


def test_registration_creates_account_and_tenant(client) -> None:
    http, _ = client
    response = http.post(
        "/api/v1/auth/register",
        json={
            "email": "Owner@Example.invalid",
            "display_name": "Ada",
            "password": "a-password",
            "tenant_slug": "acme",
        },
    )
    assert response.status_code == 201
    body = response.json()
    # The address is normalised, not echoed as sent.
    assert body["email"] == "owner@example.invalid"
    assert body["tenant_slug"] == "acme"
    assert body["tenant_id"] and body["user_id"]


def test_registration_rejects_a_taken_address_with_one_conflict(client) -> None:
    http, _ = client
    payload = {
        "email": "owner@example.invalid",
        "display_name": "Ada",
        "password": DEFAULT_PASSWORD,
        "tenant_slug": "acme",
    }
    assert http.post("/api/v1/auth/register", json=payload).status_code == 201
    second = http.post("/api/v1/auth/register", json=payload)
    assert second.status_code == 409
    assert _error_of(second).code == "conflict"


def test_registration_rejects_an_unusable_address_as_validation(client) -> None:
    http, _ = client
    response = http.post(
        "/api/v1/auth/register",
        json={
            "email": "not-an-address",
            "display_name": "Ada",
            "password": DEFAULT_PASSWORD,
            "tenant_slug": "acme",
        },
    )
    assert response.status_code == 422
    assert _error_of(response).code == "validation_error"


# --------------------------------------------------------------------- login and its failure shape


def test_login_sets_an_httponly_session_cookie_and_a_readable_csrf_cookie(client) -> None:
    http, _ = client
    _register(http)
    login = _login(http)

    assert http.cookies.get("rsvp_session"), "the session cookie was not set"
    assert http.cookies.get("rsvp_csrf"), "the CSRF cookie was not set"

    set_cookie_headers = login.headers.get_list("set-cookie")
    session_headers = [h for h in set_cookie_headers if h.startswith("rsvp_session=")]
    csrf_headers = [h for h in set_cookie_headers if h.startswith("rsvp_csrf=")]
    assert len(session_headers) == 1 and len(csrf_headers) == 1
    # The session identifier must not be readable by page scripts, or XSS becomes session theft.
    assert "HttpOnly" in session_headers[0]
    assert "HttpOnly" not in csrf_headers[0], "the page must be able to echo the CSRF token back"
    assert "samesite=lax" in session_headers[0].lower()
    # Secure follows the setting; the default development/test setting leaves it off, and the
    # production setting turns it on. Neither is decided at this layer.
    assert "Secure" not in session_headers[0]


def test_login_reports_metadata_but_never_the_session_identifier(client) -> None:
    http, _ = client
    _register(http)
    body = _login(http).json()
    assert set(body) == {"user_id", "tenant_id", "consent_version", "expires_at"}
    # The session identifier travels in the HttpOnly cookie only, never in the body.
    for value in body.values():
        assert value != http.cookies.get("rsvp_session")


def test_every_login_failure_is_the_same_401_envelope(client) -> None:
    """Unknown account, wrong password, malformed address: identical status, code, and message."""
    http, _ = client
    _register(http)
    baseline = http.post("/api/v1/auth/login", json={"email": "owner@example.invalid", "password": "totally-wrong"})
    probes = [
        {"email": "ghost@example.invalid", "password": DEFAULT_PASSWORD},
        {"email": "owner@example.invalid", "password": "wrong-password"},
        {"email": "not-an-address", "password": DEFAULT_PASSWORD},
    ]
    for payload in probes:
        probe = http.post("/api/v1/auth/login", json=payload)
        assert probe.status_code == 401, payload
        assert _error_of(probe) == _error_of(baseline), (
            f"one authentication failure is distinguishable from another ({payload}), which is an account oracle"
        )


# --------------------------------------------------------------------- actor resolution over HTTP


def test_me_resolves_the_cookie_session(client) -> None:
    http, _ = client
    registered = _register(http)
    _login(http)
    response = http.get("/api/v1/auth/me")
    assert response.status_code == 200
    body = response.json()
    assert body["user_id"] == registered["user_id"]
    assert body["tenant_id"] == registered["tenant_id"]
    assert body["role"] == "owner"
    # CHECK 1.4/section-1 finding: the header must be able to say WHICH account is signed in.
    assert body["email"] == "owner@example.invalid"
    assert body["display_name"] == "Ada"
    assert body["tenant_slug"] == "acme"


def test_me_accepts_a_bearer_session_without_any_cookie(client) -> None:
    http, harness = client
    _register(http)
    session = harness.login(email="owner@example.invalid")
    response = http.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {session.token}"})
    assert response.status_code == 200
    assert response.json()["user_id"] == session.user_id


def test_me_without_a_session_is_one_unauthenticated_shape(client) -> None:
    http, _ = client
    bare = http.get("/api/v1/auth/me")
    assert bare.status_code == 401
    assert _error_of(bare).code == "unauthenticated"
    # No header, no cookie, and a forged bearer token all produce the same envelope.
    forged = http.get("/api/v1/auth/me", headers={"Authorization": "Bearer not-a-session"})
    assert _error_of(forged) == _error_of(bare)


def test_a_revoked_session_and_a_live_one_fail_identically_once_revoked(client) -> None:
    """The last request before revocation and the first after it differ only in outcome, not shape.

    Strictly: the live request succeeds, so the meaningful assertion is that the revoked failure is
    the same envelope as any other unauthenticated failure — it does not say "revoked".
    """
    http, harness = client
    _register(http)
    session = harness.login(email="owner@example.invalid")
    headers = {"Authorization": f"Bearer {session.token}"}

    harness.service.revoke_session(session_id=session.token)
    revoked = http.get("/api/v1/auth/me", headers=headers)
    unknown = http.get("/api/v1/auth/me", headers={"Authorization": "Bearer not-a-session"})
    assert revoked.status_code == 401
    assert _error_of(revoked) == _error_of(unknown), "a revocation must not be distinguishable from an unknown session"


# --------------------------------------------------------------------- CSRF and logout


def test_cookie_authenticated_logout_without_the_csrf_token_is_rejected(client) -> None:
    http, _ = client
    _register(http)
    _login(http)
    response = http.post("/api/v1/auth/logout")
    assert response.status_code == 403
    assert _error_of(response).code == "forbidden"
    # The session survived the rejected logout.
    assert http.get("/api/v1/auth/me").status_code == 200


def test_cookie_authenticated_logout_with_the_csrf_token_revokes_and_clears(client) -> None:
    http, _ = client
    _register(http)
    _login(http)
    token = _csrf_token(http)
    response = http.post("/api/v1/auth/logout", headers={CSRF_HEADER: token})
    assert response.status_code == 204
    assert response.content == b""
    # Revocation is server-side: replaying the stolen cookie no longer authenticates.
    assert http.get("/api/v1/auth/me").status_code == 401


def test_bearer_logout_needs_no_csrf_token(client) -> None:
    http, harness = client
    _register(http)
    session = harness.login(email="owner@example.invalid")
    headers = {"Authorization": f"Bearer {session.token}"}
    assert http.post("/api/v1/auth/logout", headers=headers).status_code == 204


def test_a_forged_csrf_token_fails_with_the_missing_token_shape(client) -> None:
    http, _ = client
    _register(http)
    _login(http)
    missing = http.post("/api/v1/auth/logout")
    forged = http.post("/api/v1/auth/logout", headers={CSRF_HEADER: "forged-token"})
    assert forged.status_code == 403
    assert _error_of(forged) == _error_of(missing)


# --------------------------------------------------------------------- expiry


def test_an_expired_session_stops_authenticating(client) -> None:
    http, harness = client
    _register(http)
    _login(http)
    assert http.get("/api/v1/auth/me").status_code == 200
    harness.clock.advance(SESSION_TTL_PLUS_ONE)
    response = http.get("/api/v1/auth/me")
    assert response.status_code == 401
    assert _error_of(response).code == "unauthenticated"
