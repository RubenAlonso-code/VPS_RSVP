"""The training API (F5-03, ADR 0030): plans, mode profiles, and session slots.

Every route is owner-scoped. The guardrails are visible in the contract itself: goal edits and
targets are validated (422 when a speed target leaves the calibrated range), lifecycle transitions
are explicit, and nothing in the vocabulary punishes a missed session — untouched slots simply
stay planned.
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field

from app.api.reading import request_id_of
from app.api.security import ActorDep, WriterDep
from app.application.training import TrainingService
from app.domain.errors import AuthorizationDenied
from app.domain.training import (
    InvalidTraining,
    TrainingPlan,
    TrainingSlot,
)

router = APIRouter()

_FORBIDDEN_DETAIL = "forbidden"


def _service(request: Request) -> TrainingService:
    service = getattr(request.app.state, "training_service", None)
    if service is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="training service unavailable")
    return service


class ModeProfileView(BaseModel):
    """A mode's descriptive default; the vocabulary has no enforcement field."""

    model_config = ConfigDict(extra="forbid")

    mode: str
    intent: str
    default_session_minutes: int
    supports_target_wpm: bool


class PlanCreated(BaseModel):
    """A new plan with its full materialized slot horizon."""

    model_config = ConfigDict(extra="forbid")

    plan_id: str
    mode: str
    weekly_sessions: int
    session_minutes: int
    target_wpm: int | None
    language: str | None
    timezone: str
    reminder_enabled: bool
    reminder_time: str | None
    status: str
    start_date: str
    slot_count: int


class PlanView(BaseModel):
    """The plan's current goals and lifecycle state."""

    model_config = ConfigDict(extra="forbid")

    plan_id: str
    mode: str
    weekly_sessions: int
    session_minutes: int
    target_wpm: int | None
    language: str | None
    timezone: str
    reminder_enabled: bool
    reminder_time: str | None
    status: str
    start_date: str


class SlotView(BaseModel):
    """One day slot; a missed slot stays planned — that is the whole punishment."""

    model_config = ConfigDict(extra="forbid")

    day_index: int
    planned_date: str
    status: str
    completed_at: str | None
    completed_date: str | None


class CreatePlanRequest(BaseModel):
    """Conservative goals: bounded session length, optional evidence-checked speed target."""

    model_config = ConfigDict(extra="forbid")

    mode: str = Field(description="'study', 'speed', 'comprehension', or 'learning'.")
    weekly_sessions: int = Field(ge=1, le=7)
    session_minutes: int = Field(ge=5, le=120)
    timezone: str = Field(description="IANA timezone; planned dates are local days.")
    target_wpm: int | None = Field(default=None, ge=1, description="Speed mode only.")
    language: str | None = Field(default=None, description="Language for the calibration guardrail.")
    reminder_enabled: bool = False
    reminder_time: str | None = Field(default=None, description="HH:MM, stored; no scheduler in v1.")
    start_date: date | None = None


class EditPlanRequest(BaseModel):
    """Goal edit or lifecycle move; omitted fields are left untouched."""

    model_config = ConfigDict(extra="forbid")

    status: str | None = Field(default=None, description="'paused' or 'active' (resume).")
    session_minutes: int | None = Field(default=None, ge=5, le=120)
    target_wpm: int | None = Field(default=None, ge=1)
    language: str | None = None
    reminder_enabled: bool | None = None
    reminder_time: str | None = None


def _plan_view(plan: TrainingPlan) -> PlanView:
    return PlanView(
        plan_id=plan.plan_id,
        mode=plan.mode.value,
        weekly_sessions=plan.weekly_sessions,
        session_minutes=plan.session_minutes,
        target_wpm=plan.target_wpm,
        language=plan.language,
        timezone=plan.timezone,
        reminder_enabled=plan.reminder_enabled,
        reminder_time=plan.reminder_time,
        status=plan.status.value,
        start_date=plan.start_date.isoformat(),
    )


def _slot_view(slot: TrainingSlot) -> SlotView:
    return SlotView(
        day_index=slot.day_index,
        planned_date=slot.planned_date.isoformat(),
        status=slot.status.value,
        completed_at=slot.completed_at.isoformat() if slot.completed_at else None,
        completed_date=slot.completed_date.isoformat() if slot.completed_date else None,
    )


@router.get(
    "/api/v1/training/profile",
    response_model=list[ModeProfileView],
    summary="The declared mode profiles",
)
def mode_profiles(context: ActorDep, request: Request) -> list[ModeProfileView]:
    """Static, descriptive defaults — reading them needs no ownership."""
    return [
        ModeProfileView(
            mode=profile.mode.value,
            intent=profile.intent,
            default_session_minutes=profile.default_session_minutes,
            supports_target_wpm=profile.supports_target_wpm,
        )
        for profile in _service(request).mode_profiles()
    ]


@router.post(
    "/api/v1/training/plans",
    response_model=PlanCreated,
    status_code=status.HTTP_201_CREATED,
    summary="Create a training plan",
)
def create_plan(body: CreatePlanRequest, context: WriterDep, request: Request) -> PlanCreated:
    """Supersedes any active plan (archived, never deleted); slots materialize for the horizon."""
    try:
        plan = _service(request).create_plan(
            actor=context.actor,
            mode=body.mode,
            weekly_sessions=body.weekly_sessions,
            session_minutes=body.session_minutes,
            timezone=body.timezone,
            target_wpm=body.target_wpm,
            language=body.language,
            reminder_enabled=body.reminder_enabled,
            reminder_time=body.reminder_time,
            start_date=body.start_date,
            request_id=request_id_of(request),
        )
    except AuthorizationDenied:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_FORBIDDEN_DETAIL) from None
    except InvalidTraining as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from None
    slots = _service(request).list_sessions(
        actor=context.actor, plan_id=plan.plan_id, request_id=request_id_of(request)
    )
    view = _plan_view(plan)
    return PlanCreated(
        **view.model_dump(),
        slot_count=len(slots),
    )


@router.get(
    "/api/v1/training/plans/active",
    response_model=PlanView,
    summary="The user's active plan",
)
def active_plan(context: ActorDep, request: Request) -> PlanView:
    """The single active plan, or 404 when none exists (honest empty)."""
    plan = _service(request).active_plan(actor=context.actor, request_id=request_id_of(request))
    if plan is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="no active training plan")
    return _plan_view(plan)


@router.get(
    "/api/v1/training/plans/{plan_id}/sessions",
    response_model=list[SlotView],
    summary="List the plan's day slots",
)
def list_sessions(plan_id: str, context: ActorDep, request: Request) -> list[SlotView]:
    """Every slot in day order, whatever its status."""
    try:
        slots = _service(request).list_sessions(actor=context.actor, plan_id=plan_id, request_id=request_id_of(request))
    except AuthorizationDenied:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_FORBIDDEN_DETAIL) from None
    except InvalidTraining as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from None
    return [_slot_view(slot) for slot in slots]


@router.patch(
    "/api/v1/training/plans/{plan_id}",
    response_model=PlanView,
    summary="Edit goals or lifecycle state",
)
def edit_plan(plan_id: str, body: EditPlanRequest, context: WriterDep, request: Request) -> PlanView:
    """Goal edits re-run the speed guardrail; archived plans are immutable.

    Only the fields the client actually sent reach the service (``exclude_unset``): an omitted
    reminder is not the same as explicitly clearing one.
    """
    try:
        plan = _service(request).edit_plan(
            actor=context.actor,
            plan_id=plan_id,
            request_id=request_id_of(request),
            **body.model_dump(exclude_unset=True),
        )
    except AuthorizationDenied:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_FORBIDDEN_DETAIL) from None
    except InvalidTraining as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from None
    return _plan_view(plan)


@router.delete(
    "/api/v1/training/plans/{plan_id}",
    response_model=PlanView,
    summary="Archive a training plan",
)
def archive_plan(plan_id: str, context: WriterDep, request: Request) -> PlanView:
    """Terminal reset: history stays readable, nothing stays active."""
    try:
        plan = _service(request).archive_plan(actor=context.actor, plan_id=plan_id, request_id=request_id_of(request))
    except AuthorizationDenied:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_FORBIDDEN_DETAIL) from None
    except InvalidTraining as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from None
    return _plan_view(plan)


def _day_index(day_index: int) -> int:
    if day_index < 0:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="negative day index")
    return day_index


@router.post(
    "/api/v1/training/plans/{plan_id}/sessions/{day_index}/complete",
    response_model=SlotView,
    summary="Complete one planned session",
)
def complete_session(plan_id: str, day_index: int, context: WriterDep, request: Request) -> SlotView:
    """The completion day is the plan timezone's local day; only planned slots complete."""
    try:
        slot = _service(request).complete_session(
            actor=context.actor,
            plan_id=plan_id,
            day_index=_day_index(day_index),
            request_id=request_id_of(request),
        )
    except AuthorizationDenied:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_FORBIDDEN_DETAIL) from None
    except InvalidTraining as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from None
    return _slot_view(slot)


@router.post(
    "/api/v1/training/plans/{plan_id}/sessions/{day_index}/skip",
    response_model=SlotView,
    summary="Skip one planned session",
)
def skip_session(plan_id: str, day_index: int, context: WriterDep, request: Request) -> SlotView:
    """An explicit choice, never a penalty; only planned slots skip."""
    try:
        slot = _service(request).skip_session(
            actor=context.actor,
            plan_id=plan_id,
            day_index=_day_index(day_index),
            request_id=request_id_of(request),
        )
    except AuthorizationDenied:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_FORBIDDEN_DETAIL) from None
    except InvalidTraining as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from None
    return _slot_view(slot)
