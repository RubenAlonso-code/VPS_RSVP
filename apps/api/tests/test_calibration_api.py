"""The calibration API (F5-01, ADR 0028): protocol lifecycle through HTTP.

The service-level suite (test_calibration.py) pins the domain rules; this suite pins the HTTP
contract: status codes, the fixed 403 envelope for foreign records, honest 404 for a missing
profile, and the end-to-end journey from run start to derived profile.
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest
from app.adapters.memory.audit import RecordingAuditLog
from app.adapters.memory.calibration import InMemoryCalibrationRepository
from app.application.calibration import CalibrationService
from app.main import create_app
from fastapi.testclient import TestClient
from tests.helpers import DEFAULT_PASSWORD, build_harness


@dataclass
class CalibrationApiHarness:
    """The app with an injected calibration service, plus authenticated headers."""

    http: TestClient
    calibrations: InMemoryCalibrationRepository
    headers: dict[str, str]
    stranger_headers: dict[str, str]


def build_api() -> CalibrationApiHarness:
    identity = build_harness()
    calibrations = InMemoryCalibrationRepository()
    app = create_app(
        identity_service=identity.service,
        calibration_service=CalibrationService(calibrations=calibrations, audit=RecordingAuditLog()),
    )
    http = TestClient(app)
    registered = http.post(
        "/api/v1/auth/register",
        json={
            "email": "owner@example.invalid",
            "display_name": "Ada",
            "password": DEFAULT_PASSWORD,
            "tenant_slug": "acme",
        },
    )
    assert registered.status_code == 201, registered.text
    session = identity.login(email="owner@example.invalid")
    identity.register(email="other@example.invalid", display_name="Other", tenant_slug="other-co")
    stranger = identity.login(email="other@example.invalid")
    return CalibrationApiHarness(
        http=http,
        calibrations=calibrations,
        headers={"Authorization": f"Bearer {session.token}"},
        stranger_headers={"Authorization": f"Bearer {stranger.token}"},
    )


@pytest.fixture()
def api() -> CalibrationApiHarness:
    return build_api()


def _completed_run(api: CalibrationApiHarness) -> dict:
    """A run with every trial recorded and completed: the happy path, exercised through HTTP."""
    started = api.http.post("/api/v1/calibration/runs", json={"language": "en"}, headers=api.headers)
    assert started.status_code == 201, started.text
    run = started.json()
    for index, speed in enumerate(run["trial_wpm"]):
        submitted = api.http.post(
            f"/api/v1/calibration/runs/{run['run_id']}/trials",
            json={
                "trial_index": index,
                "target_wpm": speed,
                "effective_wpm": speed,
                "comprehension": 90 if speed <= 600 else 40,
                "confidence": 60,
                "effort": 2,
                "fatigue": 1,
            },
            headers=api.headers,
        )
        assert submitted.status_code == 201, submitted.text
    completed = api.http.post(f"/api/v1/calibration/runs/{run['run_id']}/complete", headers=api.headers)
    assert completed.status_code == 200, completed.text
    return completed.json()


class TestRunLifecycle:
    def test_start_run_assigns_the_full_ladder(self, api: CalibrationApiHarness) -> None:
        started = api.http.post("/api/v1/calibration/runs", json={"language": "en"}, headers=api.headers)
        assert started.status_code == 201
        body = started.json()
        assert sorted(body["trial_wpm"]) == [250, 400, 600, 850]
        assert body["status"] == "in_progress"
        assert body["policy_version"] == "calibration-v1"

    def test_invalid_language_is_422(self, api: CalibrationApiHarness) -> None:
        started = api.http.post("/api/v1/calibration/runs", json={"language": "not a tag!"}, headers=api.headers)
        assert started.status_code == 422

    def test_wrong_trial_speed_is_422(self, api: CalibrationApiHarness) -> None:
        started = api.http.post("/api/v1/calibration/runs", json={"language": "en"}, headers=api.headers)
        run = started.json()
        submitted = api.http.post(
            f"/api/v1/calibration/runs/{run['run_id']}/trials",
            json={
                "trial_index": 0,
                "target_wpm": 123,
                "effective_wpm": 123,
                "comprehension": 80,
                "confidence": 50,
                "effort": 2,
                "fatigue": 1,
            },
            headers=api.headers,
        )
        assert submitted.status_code == 422

    def test_duplicate_trial_index_is_422(self, api: CalibrationApiHarness) -> None:
        started = api.http.post("/api/v1/calibration/runs", json={"language": "en"}, headers=api.headers)
        run = started.json()
        speed = run["trial_wpm"][0]
        for _ in range(2):
            submitted = api.http.post(
                f"/api/v1/calibration/runs/{run['run_id']}/trials",
                json={
                    "trial_index": 0,
                    "target_wpm": speed,
                    "effective_wpm": speed,
                    "comprehension": 80,
                    "confidence": 50,
                    "effort": 2,
                    "fatigue": 1,
                },
                headers=api.headers,
            )
        assert submitted.status_code == 422

    def test_run_view_carries_recorded_trials(self, api: CalibrationApiHarness) -> None:
        _completed_run(api)  # completed the latest active run
        started = api.http.post("/api/v1/calibration/runs", json={"language": "en"}, headers=api.headers)
        run = started.json()
        speed = run["trial_wpm"][0]
        api.http.post(
            f"/api/v1/calibration/runs/{run['run_id']}/trials",
            json={
                "trial_index": 0,
                "target_wpm": speed,
                "effective_wpm": speed,
                "comprehension": 80,
                "confidence": 50,
                "effort": 2,
                "fatigue": 1,
            },
            headers=api.headers,
        )
        view = api.http.get(f"/api/v1/calibration/runs/{run['run_id']}", headers=api.headers)
        assert view.status_code == 200
        body = view.json()
        assert len(body["trials"]) == 1
        assert body["trials"][0]["target_wpm"] == speed


class TestProfilesAndOwnership:
    def test_completed_run_derives_a_profile(self, api: CalibrationApiHarness) -> None:
        profile = _completed_run(api)
        assert profile["status"] == "active"
        assert (profile["recommended_low"], profile["recommended_high"]) == (250, 600)
        assert profile["trials_count"] == 4
        assert profile["usable_count"] == 3

    def test_missing_profile_is_404(self, api: CalibrationApiHarness) -> None:
        missing = api.http.get("/api/v1/calibration/profile?language=en", headers=api.headers)
        assert missing.status_code == 404

    def test_profile_is_private_per_user(self, api: CalibrationApiHarness) -> None:
        _completed_run(api)
        stranger = api.http.get("/api/v1/calibration/profile?language=en", headers=api.stranger_headers)
        assert stranger.status_code == 404  # honest empty: another user's data does not exist here

    def test_foreign_run_is_403(self, api: CalibrationApiHarness) -> None:
        started = api.http.post("/api/v1/calibration/runs", json={"language": "en"}, headers=api.headers)
        foreign = api.http.get(
            f"/api/v1/calibration/runs/{started.json()['run_id']}",
            headers=api.stranger_headers,
        )
        assert foreign.status_code == 403
        assert foreign.json()["error"]["message"] == "forbidden"

    def test_skip_then_reset(self, api: CalibrationApiHarness) -> None:
        skipped = api.http.post("/api/v1/calibration/profile/skip", json={"language": "en"}, headers=api.headers)
        assert skipped.status_code == 200
        assert skipped.json()["status"] == "skipped"
        assert skipped.json()["trials_count"] == 0
        present = api.http.get("/api/v1/calibration/profile?language=en", headers=api.headers)
        assert present.status_code == 200
        reset = api.http.delete("/api/v1/calibration/profile?language=en", headers=api.headers)
        assert reset.status_code == 204
        gone = api.http.get("/api/v1/calibration/profile?language=en", headers=api.headers)
        assert gone.status_code == 404


class TestPassages:
    def test_known_language_gets_its_own_set(self, api: CalibrationApiHarness) -> None:
        response = api.http.get("/api/v1/calibration/passages?language=es", headers=api.headers)
        assert response.status_code == 200
        body = response.json()
        assert body["fallback"] is False
        assert all(passage["language"] == "es" for passage in body["passages"])

    def test_unknown_language_gets_the_honest_fallback_flag(self, api: CalibrationApiHarness) -> None:
        response = api.http.get("/api/v1/calibration/passages?language=de", headers=api.headers)
        assert response.status_code == 200
        body = response.json()
        assert body["fallback"] is True
        assert all(passage["language"] == "en" for passage in body["passages"])
