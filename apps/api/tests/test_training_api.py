"""The training API (F5-03, ADR 0030): plans, mode profiles, and slots through HTTP.

The service-level suite (test_training.py) pins the domain rules; this suite pins the contract:
the descriptive profile listing, honest 404 for no active plan, 422 on guardrail violations
(out-of-range speed target, unknown timezone), and the complete/skip/archive journey.
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest
from app.adapters.memory.audit import RecordingAuditLog
from app.adapters.memory.calibration import InMemoryCalibrationRepository
from app.adapters.memory.training import InMemoryTrainingRepository
from app.application.training import TrainingService
from app.domain.calibration import CalibrationProfile
from app.main import create_app
from fastapi.testclient import TestClient
from tests.helpers import DEFAULT_PASSWORD, build_harness


@dataclass
class TrainingApiHarness:
    """The app with an injected training service, plus authenticated headers."""

    http: TestClient
    plans: InMemoryTrainingRepository
    calibrations: InMemoryCalibrationRepository
    headers: dict[str, str]
    stranger_headers: dict[str, str]


def build_api() -> TrainingApiHarness:
    identity = build_harness()
    plans = InMemoryTrainingRepository()
    calibrations = InMemoryCalibrationRepository()
    app = create_app(
        identity_service=identity.service,
        training_service=TrainingService(plans=plans, calibrations=calibrations, audit=RecordingAuditLog()),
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
    return TrainingApiHarness(
        http=http,
        plans=plans,
        calibrations=calibrations,
        headers={"Authorization": f"Bearer {session.token}"},
        stranger_headers={"Authorization": f"Bearer {stranger.token}"},
    )


@pytest.fixture()
def api() -> TrainingApiHarness:
    return build_api()


def _create_plan(api: TrainingApiHarness, **overrides: object) -> dict:
    body: dict = {
        "mode": "study",
        "weekly_sessions": 3,
        "session_minutes": 20,
        "timezone": "Europe/Madrid",
        "start_date": "2026-01-01",
    }
    body.update(overrides)
    created = api.http.post("/api/v1/training/plans", json=body, headers=api.headers)
    assert created.status_code == 201, created.text
    return created.json()


class TestProfilesAndPlans:
    def test_mode_profiles_are_listed(self, api: TrainingApiHarness) -> None:
        response = api.http.get("/api/v1/training/profile", headers=api.headers)
        assert response.status_code == 200
        modes = {profile["mode"] for profile in response.json()}
        assert modes == {"study", "speed", "comprehension", "learning"}
        # No enforcement field exists in the public vocabulary (ADR 0030 D2).
        assert all("lock" not in key and "enforce" not in key for profile in response.json() for key in profile)

    def test_plan_creation_materializes_slots(self, api: TrainingApiHarness) -> None:
        plan = _create_plan(api)
        assert plan["status"] == "active"
        assert plan["slot_count"] == 12  # 4 weeks x 3 sessions
        sessions = api.http.get(f"/api/v1/training/plans/{plan['plan_id']}/sessions", headers=api.headers)
        assert sessions.status_code == 200
        assert sessions.json()[0]["planned_date"] == "2026-01-01"

    def test_unknown_timezone_is_422(self, api: TrainingApiHarness) -> None:
        refused = api.http.post(
            "/api/v1/training/plans",
            json={
                "mode": "study",
                "weekly_sessions": 3,
                "session_minutes": 20,
                "timezone": "Mars/Olympus",
                "start_date": "2026-01-01",
            },
            headers=api.headers,
        )
        assert refused.status_code == 422

    def test_active_plan_is_honest_404_before_any_plan(self, api: TrainingApiHarness) -> None:
        missing = api.http.get("/api/v1/training/plans/active", headers=api.headers)
        assert missing.status_code == 404

    def test_supersede_through_http(self, api: TrainingApiHarness) -> None:
        first = _create_plan(api)
        _create_plan(api, mode="learning")
        active = api.http.get("/api/v1/training/plans/active", headers=api.headers)
        assert active.status_code == 200
        assert active.json()["plan_id"] != first["plan_id"]
        old = api.http.get(f"/api/v1/training/plans/{first['plan_id']}/sessions", headers=api.headers)
        assert old.status_code == 200  # archived history stays readable


class TestGuardrailAndLifecycle:
    def _speed_plan(self, api: TrainingApiHarness) -> dict:
        return _create_plan(
            api,
            mode="speed",
            weekly_sessions=3,
            session_minutes=15,
            target_wpm=400,
            language="en",
        )

    def test_out_of_range_target_is_422(self, api: TrainingApiHarness) -> None:
        api.calibrations.save_profile(
            CalibrationProfile(
                tenant_id=api.http.get("/api/v1/auth/me", headers=api.headers).json()["tenant_id"],
                user_id=api.http.get("/api/v1/auth/me", headers=api.headers).json()["user_id"],
                language="en",
                domain="general",
                status="active",
                recommended_low=250,
                recommended_high=600,
                trials_count=4,
                usable_count=2,
            )
        )
        refused = api.http.post(
            "/api/v1/training/plans",
            json={
                "mode": "speed",
                "weekly_sessions": 3,
                "session_minutes": 15,
                "timezone": "Europe/Madrid",
                "target_wpm": 900,
                "language": "en",
                "start_date": "2026-01-01",
            },
            headers=api.headers,
        )
        assert refused.status_code == 422
        assert "calibrated range" in refused.json()["error"]["message"]
        assert self._speed_plan(api)["target_wpm"] == 400  # in-range target works

    def test_complete_skip_archive_journey(self, api: TrainingApiHarness) -> None:
        plan = self._speed_plan(api)
        completed = api.http.post(
            f"/api/v1/training/plans/{plan['plan_id']}/sessions/0/complete",
            headers=api.headers,
        )
        assert completed.status_code == 200
        assert completed.json()["status"] == "completed"
        again = api.http.post(
            f"/api/v1/training/plans/{plan['plan_id']}/sessions/0/complete",
            headers=api.headers,
        )
        assert again.status_code == 422
        skipped = api.http.post(
            f"/api/v1/training/plans/{plan['plan_id']}/sessions/1/skip",
            headers=api.headers,
        )
        assert skipped.json()["status"] == "skipped"
        archived = api.http.delete(f"/api/v1/training/plans/{plan['plan_id']}", headers=api.headers)
        assert archived.status_code == 200
        assert archived.json()["status"] == "archived"
        blocked = api.http.post(
            f"/api/v1/training/plans/{plan['plan_id']}/sessions/2/complete",
            headers=api.headers,
        )
        assert blocked.status_code == 422

    def test_paused_plan_refuses_completions(self, api: TrainingApiHarness) -> None:
        plan = _create_plan(api)
        paused = api.http.patch(
            f"/api/v1/training/plans/{plan['plan_id']}",
            json={"status": "paused"},
            headers=api.headers,
        )
        assert paused.json()["status"] == "paused"
        blocked = api.http.post(
            f"/api/v1/training/plans/{plan['plan_id']}/sessions/0/complete",
            headers=api.headers,
        )
        assert blocked.status_code == 422

    def test_foreign_plan_is_403(self, api: TrainingApiHarness) -> None:
        plan = _create_plan(api)
        foreign = api.http.patch(
            f"/api/v1/training/plans/{plan['plan_id']}",
            json={"session_minutes": 30},
            headers=api.stranger_headers,
        )
        assert foreign.status_code == 403
        assert foreign.json()["error"]["message"] == "forbidden"
