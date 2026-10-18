"""The training service (F5-03, ADR 0030): plan lifecycle, slot transitions, and the speed guardrail.

Ownership is per user: a plan is created by its owner and only its owner may edit, pause, archive,
or mark its slots. The guardrails are structural — missed sessions stay `planned` untouched, and a
speed target must sit inside the user's active calibration range when one exists.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from typing import NoReturn
from zoneinfo import ZoneInfo

from app.application.ports import AuditLog, CalibrationRepository, TrainingRepository
from app.domain.authorization import Actor
from app.domain.calibration import ProfileStatus
from app.domain.errors import AuthorizationDenied
from app.domain.training import (
    HORIZON_WEEKS,
    MAX_SESSION_MINUTES,
    MAX_TARGET_WPM,
    MAX_WEEKLY_SESSIONS,
    MIN_SESSION_MINUTES,
    MIN_WEEKLY_SESSIONS,
    MODE_PROFILES,
    InvalidTraining,
    PlanStatus,
    SlotStatus,
    TrainingMode,
    TrainingPlan,
    TrainingSlot,
    completion_date,
    planned_dates,
    validate_reminder_time,
    validate_timezone,
)

_UNSET = object()


def _now() -> datetime:
    return datetime.now(UTC)


class TrainingService:
    """Application boundary for training plans."""

    def __init__(
        self,
        *,
        plans: TrainingRepository,
        calibrations: CalibrationRepository | None = None,
        audit: AuditLog,
    ) -> None:
        self._plans = plans
        # The calibration store, when composed with one: the speed guardrail's evidence source.
        # Public by design — tests seed profiles through it and the runtime wires the real repo.
        self.calibrations = calibrations
        self._audit = audit

    def _deny(self, actor: Actor, action: str, resource_id: str, request_id: str | None) -> NoReturn:
        self._audit.record(
            action=action,
            outcome="denied",
            reason="training plan is absent or not owned by the actor",
            actor_user_id=actor.user_id,
            tenant_id=actor.tenant_id,
            request_id=request_id,
            resource_type="training_plan",
            resource_id=resource_id,
        )
        raise AuthorizationDenied()

    def _owned_plan(self, actor: Actor, plan_id: str, request_id: str | None) -> TrainingPlan:
        plan = self._plans.get_plan(plan_id)
        if plan is None or plan.tenant_id != actor.tenant_id or plan.user_id != actor.user_id:
            self._deny(actor, "train", plan_id, request_id)
        return plan

    # --- creation ---------------------------------------------------------------------------------

    def create_plan(
        self,
        *,
        actor: Actor,
        mode: str,
        weekly_sessions: int,
        session_minutes: int,
        timezone: str,
        target_wpm: int | None = None,
        language: str | None = None,
        reminder_enabled: bool = False,
        reminder_time: str | None = None,
        start_date: date | None = None,
        request_id: str | None = None,
        now: datetime | None = None,
    ) -> TrainingPlan:
        """Create the user's plan; a previous active plan is archived (supersede), never deleted."""
        try:
            plan_mode = TrainingMode(mode)
        except ValueError as exc:
            raise InvalidTraining(f"unknown mode {mode!r}") from exc
        if not MIN_WEEKLY_SESSIONS <= weekly_sessions <= MAX_WEEKLY_SESSIONS:
            raise InvalidTraining(f"weekly_sessions must be {MIN_WEEKLY_SESSIONS}..{MAX_WEEKLY_SESSIONS}")
        if not MIN_SESSION_MINUTES <= session_minutes <= MAX_SESSION_MINUTES:
            raise InvalidTraining(f"session_minutes must be {MIN_SESSION_MINUTES}..{MAX_SESSION_MINUTES}")
        validate_timezone(timezone)
        validate_reminder_time(reminder_time)
        self._check_target(plan_mode, target_wpm, language, actor)
        moment = now or _now()
        plan = TrainingPlan(
            plan_id=str(uuid.uuid4()),
            tenant_id=actor.tenant_id,
            user_id=actor.user_id,
            mode=plan_mode,
            weekly_sessions=weekly_sessions,
            session_minutes=session_minutes,
            target_wpm=target_wpm,
            language=language,
            timezone=timezone,
            reminder_enabled=reminder_enabled,
            reminder_time=reminder_time,
            status=PlanStatus.ACTIVE,
            start_date=start_date or moment.astimezone(ZoneInfo(timezone)).date(),
            created_at=moment,
            updated_at=moment,
        )
        previous = self._plans.active_plan_of(tenant_id=actor.tenant_id, user_id=actor.user_id)
        if previous is not None:
            self._plans.save_plan(previous.model_copy(update={"status": PlanStatus.ARCHIVED, "updated_at": moment}))
        self._plans.save_plan(plan)
        self._materialize_slots(plan)
        return plan

    def _materialize_slots(self, plan: TrainingPlan) -> None:
        count = HORIZON_WEEKS * plan.weekly_sessions
        for day_index, planned_day in enumerate(planned_dates(plan.start_date, plan.weekly_sessions, count)):
            self._plans.save_slot(TrainingSlot(plan_id=plan.plan_id, day_index=day_index, planned_date=planned_day))

    def _check_target(self, mode: TrainingMode, target_wpm: int | None, language: str | None, actor: Actor) -> None:
        if target_wpm is None:
            return
        if mode is not TrainingMode.SPEED:
            raise InvalidTraining("target_wpm is only meaningful in speed mode")
        if not 1 <= target_wpm <= MAX_TARGET_WPM:
            raise InvalidTraining(f"target_wpm must be 1..{MAX_TARGET_WPM}")
        if not language or self.calibrations is None:
            return  # guidance only: no evidence exists to check against
        profile = self.calibrations.get_profile(
            tenant_id=actor.tenant_id, user_id=actor.user_id, language=language, domain="general"
        )
        if profile is None or profile.status is not ProfileStatus.ACTIVE:
            return
        low, high = profile.recommended_low, profile.recommended_high
        if low is None or high is None:
            return
        if not low <= target_wpm <= high:
            raise InvalidTraining(
                f"target {target_wpm} WPM is outside the calibrated range {low}-{high} WPM; "
                "recalibrate or lower the goal"
            )

    # --- reading ----------------------------------------------------------------------------------

    def get_plan(self, *, actor: Actor, plan_id: str, request_id: str | None = None) -> TrainingPlan:
        return self._owned_plan(actor, plan_id, request_id)

    def active_plan(self, *, actor: Actor, request_id: str | None = None) -> TrainingPlan | None:
        """The user's single active plan, or None when none exists (honest empty)."""
        return self._plans.active_plan_of(tenant_id=actor.tenant_id, user_id=actor.user_id)

    def list_sessions(self, *, actor: Actor, plan_id: str, request_id: str | None = None) -> list[TrainingSlot]:
        self._owned_plan(actor, plan_id, request_id)
        return self._plans.slots_of_plan(plan_id)

    def mode_profiles(self) -> list:
        """The declared mode profiles, static and descriptive (ADR 0030 D2)."""
        return list(MODE_PROFILES.values())

    # --- editing ----------------------------------------------------------------------------------

    def edit_plan(
        self,
        *,
        actor: Actor,
        plan_id: str,
        status: str | None = None,
        weekly_sessions: int | None = None,
        session_minutes: int | None = None,
        target_wpm: int | object | None = _UNSET,
        language: str | object | None = _UNSET,
        reminder_enabled: bool | object = _UNSET,
        reminder_time: str | object | None = _UNSET,
        request_id: str | None = None,
        now: datetime | None = None,
    ) -> TrainingPlan:
        """Edit goals or lifecycle state; archived plans are immutable, and the guardrail re-runs."""
        plan = self._owned_plan(actor, plan_id, request_id)
        if plan.status is PlanStatus.ARCHIVED:
            raise InvalidTraining(f"plan {plan_id} is archived and cannot be edited")
        updates: dict = {"updated_at": now or _now()}
        if session_minutes is not None:
            if not MIN_SESSION_MINUTES <= session_minutes <= MAX_SESSION_MINUTES:
                raise InvalidTraining(f"session_minutes must be {MIN_SESSION_MINUTES}..{MAX_SESSION_MINUTES}")
            updates["session_minutes"] = session_minutes
        if weekly_sessions is not None and weekly_sessions != plan.weekly_sessions:
            raise InvalidTraining(
                "weekly_sessions shapes the materialized slots; archive and create a new plan instead"
            )
        if target_wpm is not _UNSET:
            effective_language = language if language is not _UNSET else plan.language
            self._check_target(plan.mode, target_wpm, effective_language, actor)  # type: ignore[arg-type]
            updates["target_wpm"] = target_wpm
        elif language is not _UNSET:
            # A language switch alone re-checks the retained target against the new scope's
            # calibration: the guardrail cannot be dodged by not touching the goal.
            self._check_target(plan.mode, plan.target_wpm, language, actor)  # type: ignore[arg-type]
        if language is not _UNSET:
            updates["language"] = language
        if reminder_enabled is not _UNSET:
            updates["reminder_enabled"] = reminder_enabled
        if reminder_time is not _UNSET:
            validate_reminder_time(reminder_time)  # type: ignore[arg-type]
            updates["reminder_time"] = reminder_time
        if status is not None:
            requested = PlanStatus(status)
            current = plan.status
            if (requested is PlanStatus.ACTIVE and current is PlanStatus.PAUSED) or (
                requested is PlanStatus.PAUSED and current is PlanStatus.ACTIVE
            ):
                updates["status"] = requested
            else:
                raise InvalidTraining(f"cannot move plan {plan_id} from {current.value} to {requested.value}")
        edited = plan.model_copy(update=updates)
        self._plans.save_plan(edited)
        return edited

    def archive_plan(
        self, *, actor: Actor, plan_id: str, request_id: str | None = None, now: datetime | None = None
    ) -> TrainingPlan:
        """Archive (the reset path): terminal, history stays readable, nothing stays active."""
        plan = self._owned_plan(actor, plan_id, request_id)
        if plan.status is PlanStatus.ARCHIVED:
            raise InvalidTraining(f"plan {plan_id} is already archived")
        archived = plan.model_copy(update={"status": PlanStatus.ARCHIVED, "updated_at": now or _now()})
        self._plans.save_plan(archived)
        return archived

    # --- slots ------------------------------------------------------------------------------------

    def complete_session(
        self,
        *,
        actor: Actor,
        plan_id: str,
        day_index: int,
        request_id: str | None = None,
        now: datetime | None = None,
    ) -> TrainingSlot:
        """Mark one planned slot completed; the completion day is the plan timezone's local day."""
        plan = self._owned_plan(actor, plan_id, request_id)
        if plan.status is not PlanStatus.ACTIVE:
            raise InvalidTraining(f"plan {plan_id} is {plan.status.value}; completions need an active plan")
        slot = self._plans.get_slot(plan_id, day_index)
        if slot is None:
            raise InvalidTraining(f"plan {plan_id} has no slot {day_index}")
        if slot.status is not SlotStatus.PLANNED:
            raise InvalidTraining(f"slot {day_index} of plan {plan_id} is already {slot.status.value}")
        completed_at = now or _now()
        completed = slot.model_copy(
            update={
                "status": SlotStatus.COMPLETED,
                "completed_at": completed_at,
                "completed_date": completion_date(completed_at, plan.timezone),
            }
        )
        self._plans.save_slot(completed)
        return completed

    def skip_session(
        self, *, actor: Actor, plan_id: str, day_index: int, request_id: str | None = None
    ) -> TrainingSlot:
        """Skip one planned slot explicitly; this is a choice, never a penalty."""
        plan = self._owned_plan(actor, plan_id, request_id)
        if plan.status is not PlanStatus.ACTIVE:
            raise InvalidTraining(f"plan {plan_id} is {plan.status.value}; skips need an active plan")
        slot = self._plans.get_slot(plan_id, day_index)
        if slot is None:
            raise InvalidTraining(f"plan {plan_id} has no slot {day_index}")
        if slot.status is not SlotStatus.PLANNED:
            raise InvalidTraining(f"slot {day_index} of plan {plan_id} is already {slot.status.value}")
        skipped = slot.model_copy(update={"status": SlotStatus.SKIPPED})
        self._plans.save_slot(skipped)
        return skipped
