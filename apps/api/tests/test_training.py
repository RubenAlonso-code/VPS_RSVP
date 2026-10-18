"""F5-03 (ADR 0030): training plans and reading-mode profiles.

Guardrails are structural: plans never punish missed sessions (a missed slot simply stays planned),
a speed target must sit inside the user's active calibration range, and the mode vocabulary contains
no enforcement field — mode profiles are descriptive defaults, and fixed/manual controls are never
locked away.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from app.adapters.memory.audit import RecordingAuditLog
from app.adapters.memory.calibration import InMemoryCalibrationRepository
from app.adapters.memory.training import InMemoryTrainingRepository
from app.application.training import TrainingService
from app.domain.authorization import Actor
from app.domain.calibration import CalibrationProfile, ProfileStatus
from app.domain.errors import AuthorizationDenied
from app.domain.identity import Role
from app.domain.training import (
    HORIZON_WEEKS,
    MODE_PROFILES,
    InvalidTraining,
    TrainingMode,
)

TENANT = "tenant-1"
USER = "user-1"
STRANGER = "user-2"
BASE_TIME = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
START_DATE = date(2026, 1, 1)


def _actor(user_id: str = USER) -> Actor:
    return Actor(user_id=user_id, tenant_id=TENANT, role=Role.MEMBER)


@pytest.fixture()
def service() -> TrainingService:
    return TrainingService(
        plans=InMemoryTrainingRepository(),
        calibrations=InMemoryCalibrationRepository(),
        audit=RecordingAuditLog(),
    )


def _calibrated(
    service: TrainingService, *, low: int = 250, high: int = 600, status: ProfileStatus = ProfileStatus.ACTIVE
) -> None:
    service.calibrations.save_profile(  # type: ignore[union-attr]
        CalibrationProfile(
            tenant_id=TENANT,
            user_id=USER,
            language="en",
            domain="general",
            status=status,
            recommended_low=low,
            recommended_high=high,
            trials_count=4,
            usable_count=2,
        )
    )


class TestModeProfiles:
    def test_four_declared_modes(self) -> None:
        assert set(MODE_PROFILES) == {
            TrainingMode.STUDY,
            TrainingMode.SPEED,
            TrainingMode.COMPREHENSION,
            TrainingMode.LEARNING,
        }

    def test_profiles_are_descriptive_defaults_with_no_enforcement_field(self) -> None:
        from app.domain.training import TrainingModeProfile

        assert set(TrainingModeProfile.model_fields) == {
            "mode",
            "intent",
            "default_session_minutes",
            "supports_target_wpm",
        }
        for profile in MODE_PROFILES.values():
            assert profile.intent
            assert profile.default_session_minutes > 0

    def test_only_speed_targets_a_wpm(self) -> None:
        assert MODE_PROFILES[TrainingMode.SPEED].supports_target_wpm is True
        assert all(
            profile.supports_target_wpm is False
            for mode, profile in MODE_PROFILES.items()
            if mode is not TrainingMode.SPEED
        )


class TestPlanCreation:
    def test_plan_is_created_with_a_full_slot_horizon(self, service: TrainingService) -> None:
        plan = service.create_plan(
            actor=_actor(),
            mode="speed",
            weekly_sessions=7,
            session_minutes=15,
            timezone="Europe/Madrid",
            target_wpm=400,
            language="en",
            start_date=START_DATE,
            now=BASE_TIME,
        )
        assert plan.status == "active"
        sessions = service.list_sessions(actor=_actor(), plan_id=plan.plan_id)
        assert len(sessions) == HORIZON_WEEKS * 7
        assert [slot.planned_date for slot in sessions[:7]] == [
            START_DATE,
            date(2026, 1, 2),
            date(2026, 1, 3),
            date(2026, 1, 4),
            date(2026, 1, 5),
            date(2026, 1, 6),
            date(2026, 1, 7),
        ]

    def test_weekly_spacing_respects_the_session_count(self, service: TrainingService) -> None:
        plan = service.create_plan(
            actor=_actor(),
            mode="study",
            weekly_sessions=1,
            session_minutes=25,
            timezone="Europe/Madrid",
            start_date=START_DATE,
            now=BASE_TIME,
        )
        sessions = service.list_sessions(actor=_actor(), plan_id=plan.plan_id)
        assert len(sessions) == HORIZON_WEEKS * 1
        assert [slot.planned_date for slot in sessions] == [
            START_DATE,
            date(2026, 1, 8),
            date(2026, 1, 15),
            date(2026, 1, 22),
        ]

    def test_bounds_and_timezone_are_validated(self, service: TrainingService) -> None:
        for kwargs in (
            {"weekly_sessions": 0},
            {"weekly_sessions": 8},
            {"session_minutes": 4},
            {"session_minutes": 121},
            {"timezone": "Mars/Olympus"},
            {"reminder_time": "25:99"},
        ):
            with pytest.raises(InvalidTraining):
                service.create_plan(
                    actor=_actor(),
                    mode="study",
                    weekly_sessions=kwargs.pop("weekly_sessions", 3),
                    session_minutes=kwargs.pop("session_minutes", 20),
                    timezone=kwargs.pop("timezone", "Europe/Madrid"),
                    start_date=START_DATE,
                    now=BASE_TIME,
                    **kwargs,
                )

    def test_target_wpm_only_in_speed_mode(self, service: TrainingService) -> None:
        with pytest.raises(InvalidTraining):
            service.create_plan(
                actor=_actor(),
                mode="study",
                weekly_sessions=3,
                session_minutes=20,
                timezone="Europe/Madrid",
                target_wpm=400,
                start_date=START_DATE,
                now=BASE_TIME,
            )

    def test_new_plan_supersedes_the_active_one(self, service: TrainingService) -> None:
        first = service.create_plan(
            actor=_actor(),
            mode="study",
            weekly_sessions=3,
            session_minutes=20,
            timezone="Europe/Madrid",
            start_date=START_DATE,
            now=BASE_TIME,
        )
        second = service.create_plan(
            actor=_actor(),
            mode="learning",
            weekly_sessions=3,
            session_minutes=30,
            timezone="Europe/Madrid",
            start_date=START_DATE,
            now=BASE_TIME,
        )
        assert service.get_plan(actor=_actor(), plan_id=first.plan_id).status == "archived"
        assert service.get_plan(actor=_actor(), plan_id=second.plan_id).status == "active"


class TestSpeedGuardrail:
    def test_target_above_calibrated_range_is_rejected(self, service: TrainingService) -> None:
        _calibrated(service)
        with pytest.raises(InvalidTraining):
            service.create_plan(
                actor=_actor(),
                mode="speed",
                weekly_sessions=3,
                session_minutes=15,
                timezone="Europe/Madrid",
                target_wpm=700,
                language="en",
                start_date=START_DATE,
                now=BASE_TIME,
            )

    def test_target_below_calibrated_range_is_rejected(self, service: TrainingService) -> None:
        _calibrated(service)
        with pytest.raises(InvalidTraining):
            service.create_plan(
                actor=_actor(),
                mode="speed",
                weekly_sessions=3,
                session_minutes=15,
                timezone="Europe/Madrid",
                target_wpm=200,
                language="en",
                start_date=START_DATE,
                now=BASE_TIME,
            )

    def test_target_inside_the_range_is_accepted(self, service: TrainingService) -> None:
        _calibrated(service)
        plan = service.create_plan(
            actor=_actor(),
            mode="speed",
            weekly_sessions=3,
            session_minutes=15,
            timezone="Europe/Madrid",
            target_wpm=400,
            language="en",
            start_date=START_DATE,
            now=BASE_TIME,
        )
        assert plan.target_wpm == 400

    def test_without_an_active_profile_the_target_is_guidance(self, service: TrainingService) -> None:
        _calibrated(service, status=ProfileStatus.STALE)
        plan = service.create_plan(
            actor=_actor(),
            mode="speed",
            weekly_sessions=3,
            session_minutes=15,
            timezone="Europe/Madrid",
            target_wpm=900,
            language="en",
            start_date=START_DATE,
            now=BASE_TIME,
        )
        assert plan.target_wpm == 900  # guidance only; no profile backs it


class TestSessionLifecycle:
    def _plan(self, service: TrainingService) -> object:
        return service.create_plan(
            actor=_actor(),
            mode="study",
            weekly_sessions=3,
            session_minutes=20,
            timezone="Asia/Tokyo",
            start_date=START_DATE,
            now=BASE_TIME,
        )

    def test_completion_records_the_day_in_the_plan_timezone(self, service: TrainingService) -> None:
        plan = self._plan(service)
        # 23:30 UTC on Jan 1 is already Jan 2 in Tokyo: attribution must say Jan 2.
        slot = service.complete_session(
            actor=_actor(),
            plan_id=plan.plan_id,
            day_index=0,
            now=datetime(2026, 1, 1, 23, 30, tzinfo=UTC),
        )
        assert slot.status == "completed"
        assert slot.completed_date == date(2026, 1, 2)
        with pytest.raises(InvalidTraining):
            service.complete_session(actor=_actor(), plan_id=plan.plan_id, day_index=0, now=BASE_TIME)

    def test_skip_is_explicit_and_idempotence_refused(self, service: TrainingService) -> None:
        plan = self._plan(service)
        slot = service.skip_session(actor=_actor(), plan_id=plan.plan_id, day_index=1)
        assert slot.status == "skipped"
        with pytest.raises(InvalidTraining):
            service.skip_session(actor=_actor(), plan_id=plan.plan_id, day_index=1)

    def test_missed_sessions_change_nothing(self, service: TrainingService) -> None:
        plan = self._plan(service)
        fresh = service.get_plan(actor=_actor(), plan_id=plan.plan_id)
        assert fresh.status == "active"
        for slot in service.list_sessions(actor=_actor(), plan_id=plan.plan_id):
            assert slot.status == "planned"

    def test_paused_plan_refuses_completions(self, service: TrainingService) -> None:
        plan = self._plan(service)
        service.edit_plan(actor=_actor(), plan_id=plan.plan_id, status="paused")
        with pytest.raises(InvalidTraining):
            service.complete_session(actor=_actor(), plan_id=plan.plan_id, day_index=0, now=BASE_TIME)
        resumed = service.edit_plan(actor=_actor(), plan_id=plan.plan_id, status="active")
        assert resumed.status == "active"
        slot = service.complete_session(actor=_actor(), plan_id=plan.plan_id, day_index=0, now=BASE_TIME)
        assert slot.status == "completed"

    def test_archive_is_terminal_and_keeps_history_readable(self, service: TrainingService) -> None:
        plan = self._plan(service)
        service.complete_session(actor=_actor(), plan_id=plan.plan_id, day_index=0, now=BASE_TIME)
        archived = service.archive_plan(actor=_actor(), plan_id=plan.plan_id)
        assert archived.status == "archived"
        assert len(service.list_sessions(actor=_actor(), plan_id=plan.plan_id)) == HORIZON_WEEKS * 3
        with pytest.raises(InvalidTraining):
            service.complete_session(actor=_actor(), plan_id=plan.plan_id, day_index=1, now=BASE_TIME)
        with pytest.raises(InvalidTraining):
            service.archive_plan(actor=_actor(), plan_id=plan.plan_id)


class TestGoalEdit:
    def test_goal_edit_updates_targets(self, service: TrainingService) -> None:
        plan = service.create_plan(
            actor=_actor(),
            mode="speed",
            weekly_sessions=3,
            session_minutes=15,
            timezone="Europe/Madrid",
            target_wpm=400,
            language="en",
            start_date=START_DATE,
            now=BASE_TIME,
        )
        _calibrated(service)
        edited = service.edit_plan(
            actor=_actor(),
            plan_id=plan.plan_id,
            session_minutes=30,
            target_wpm=500,
        )
        assert edited.session_minutes == 30
        assert edited.target_wpm == 500

    def test_goal_edit_runs_the_guardrail(self, service: TrainingService) -> None:
        plan = service.create_plan(
            actor=_actor(),
            mode="speed",
            weekly_sessions=3,
            session_minutes=15,
            timezone="Europe/Madrid",
            target_wpm=400,
            language="en",
            start_date=START_DATE,
            now=BASE_TIME,
        )
        _calibrated(service)
        with pytest.raises(InvalidTraining):
            service.edit_plan(actor=_actor(), plan_id=plan.plan_id, target_wpm=800)

    def test_language_edit_runs_the_guardrail_on_the_retained_target(self, service: TrainingService) -> None:
        """R3-language-edit-skips-guardrail (cleanup P1 item 4): switching to a language with
        a narrower calibrated range must re-check the plan's retained target."""
        plan = service.create_plan(
            actor=_actor(),
            mode="speed",
            weekly_sessions=3,
            session_minutes=15,
            timezone="Europe/Madrid",
            target_wpm=600,
            language="en",
            start_date=START_DATE,
            now=BASE_TIME,
        )
        _calibrated(service)  # "en": 250-600, so 600 is valid at creation
        _calibrated(service, low=250, high=400)  # placeholder; overridden below for "fr"
        service.calibrations.save_profile(  # type: ignore[union-attr]
            CalibrationProfile(
                tenant_id=TENANT,
                user_id=USER,
                language="fr",
                domain="general",
                status=ProfileStatus.ACTIVE,
                recommended_low=250,
                recommended_high=400,
                trials_count=4,
                usable_count=2,
            )
        )
        with pytest.raises(InvalidTraining, match="outside the calibrated range 250-400"):
            service.edit_plan(actor=_actor(), plan_id=plan.plan_id, language="fr")

    def test_stranger_cannot_edit(self, service: TrainingService) -> None:
        plan = service.create_plan(
            actor=_actor(),
            mode="study",
            weekly_sessions=3,
            session_minutes=20,
            timezone="Europe/Madrid",
            start_date=START_DATE,
            now=BASE_TIME,
        )
        with pytest.raises(AuthorizationDenied):
            service.edit_plan(actor=_actor(STRANGER), plan_id=plan.plan_id, session_minutes=30)
