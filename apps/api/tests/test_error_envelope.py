"""Error-envelope contract tests (package F0-03).

The envelope is a contract, so it is tested as one: exact key sets, stable codes, correlation
identifiers, and — critically — the guarantee that internal details do not escape.

The failure cases run against a purpose-built probe application rather than adding artificial product
routes to the real API. The probe carries the same shared handlers and middleware as the application,
so what it proves is that the shared behaviour is correct. One test runs against the real application
to prove the handlers are actually wired into it.
"""

from __future__ import annotations

import pytest
from fastapi import APIRouter, FastAPI, Query
from fastapi.testclient import TestClient

from app.api.errors import ErrorCode, register_error_handlers
from app.api.middleware import REQUEST_ID_HEADER, RequestIdMiddleware
from app.main import create_app

INTERNAL_DETAIL = "internal detail that must never reach the client"

# Keys the envelope promises, and nothing else. An extra top-level key is a contract change.
ENVELOPE_KEYS = {"error", "request_id"}
ERROR_KEYS = {"code", "message", "details"}


def build_probe_app() -> FastAPI:
    """Build an application with the shared transport behaviour and inputs that fail on purpose."""
    app = FastAPI()
    app.add_middleware(RequestIdMiddleware)
    register_error_handlers(app)

    router = APIRouter()

    @router.get("/probe")
    def probe(limit: int = Query(..., ge=1)) -> dict[str, int]:
        return {"limit": limit}

    @router.get("/boom")
    def boom() -> None:
        raise RuntimeError(INTERNAL_DETAIL)

    app.include_router(router)
    return app


@pytest.fixture()
def client() -> TestClient:
    return TestClient(build_probe_app(), raise_server_exceptions=False)


def assert_envelope(payload: dict) -> None:
    """Assert the documented envelope shape, exactly."""
    assert set(payload) == ENVELOPE_KEYS, f"unexpected envelope keys: {set(payload)}"
    assert set(payload["error"]) == ERROR_KEYS, f"unexpected error keys: {set(payload['error'])}"
    assert isinstance(payload["error"]["code"], str) and payload["error"]["code"]
    assert isinstance(payload["error"]["message"], str) and payload["error"]["message"]
    assert isinstance(payload["error"]["details"], list)
    assert isinstance(payload["request_id"], str) and payload["request_id"]


class TestEnvelopeShape:
    def test_not_found_returns_the_envelope(self, client: TestClient) -> None:
        response = client.get("/does-not-exist")
        assert response.status_code == 404
        payload = response.json()
        assert_envelope(payload)
        assert payload["error"]["code"] == str(ErrorCode.NOT_FOUND)

    def test_validation_error_returns_the_envelope_with_field_details(self, client: TestClient) -> None:
        response = client.get("/probe", params={"limit": "not-a-number"})
        assert response.status_code == 422
        payload = response.json()
        assert_envelope(payload)
        assert payload["error"]["code"] == str(ErrorCode.VALIDATION_ERROR)
        assert payload["error"]["details"], "a validation failure must name the offending field"
        assert payload["error"]["details"][0]["field"], "each detail must carry a field location"

    def test_missing_required_query_parameter_is_a_validation_error(self, client: TestClient) -> None:
        response = client.get("/probe")
        assert response.status_code == 422
        assert response.json()["error"]["code"] == str(ErrorCode.VALIDATION_ERROR)

    def test_unhandled_error_returns_the_envelope_without_leaking_internals(self, client: TestClient) -> None:
        response = client.get("/boom")
        assert response.status_code == 500
        payload = response.json()
        assert_envelope(payload)
        assert payload["error"]["code"] == str(ErrorCode.INTERNAL_ERROR)
        body = response.text
        assert INTERNAL_DETAIL not in body, "an internal failure detail escaped into the response"
        assert "Traceback" not in body
        assert "RuntimeError" not in body

    def test_liveness_endpoint_matches_the_contract(self) -> None:
        # Proves the shared handlers and middleware are wired into the real application, not only the
        # probe: the endpoint exists, and the request identifier is present on a success too.
        application = create_app()
        with TestClient(application) as real_client:
            response = real_client.get("/api/healthz")
            assert response.status_code == 200
            assert REQUEST_ID_HEADER in response.headers
            payload = response.json()
            assert payload["status"] == "ok"
            assert payload["service"] == "api"
            assert set(payload) == {"status", "service", "version", "app_env", "model_mode"}


class TestRequestId:
    def test_request_id_is_echoed_in_header_and_envelope(self, client: TestClient) -> None:
        response = client.get("/does-not-exist")
        payload = response.json()
        assert response.headers[REQUEST_ID_HEADER] == payload["request_id"]

    def test_safe_client_supplied_request_id_is_preserved(self, client: TestClient) -> None:
        supplied = "client-supplied.request_id:1234"
        response = client.get("/does-not-exist", headers={REQUEST_ID_HEADER: supplied})
        assert response.headers[REQUEST_ID_HEADER] == supplied
        assert response.json()["request_id"] == supplied

    @pytest.mark.parametrize(
        "unsafe",
        [
            "with spaces and stuff",
            "semi;colon;injection",
            "a" * 129,
            "<script>alert(1)</script>",
            "",
        ],
    )
    def test_unsafe_client_supplied_request_id_is_replaced(self, client: TestClient, unsafe: str) -> None:
        # A caller-supplied identifier reaches log lines and response headers, so it is untrusted
        # input: anything outside the accepted character set and length is discarded, not echoed.
        response = client.get("/does-not-exist", headers={REQUEST_ID_HEADER: unsafe})
        returned = response.headers[REQUEST_ID_HEADER]
        assert returned != unsafe
        assert returned
        assert response.json()["request_id"] == returned

    def test_generated_request_ids_differ_between_requests(self, client: TestClient) -> None:
        first = client.get("/does-not-exist").headers[REQUEST_ID_HEADER]
        second = client.get("/does-not-exist").headers[REQUEST_ID_HEADER]
        assert first != second
