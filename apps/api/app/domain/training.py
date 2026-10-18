"""The training domain (F5-03, ADR 0030): plans and mode profiles with structural guardrails.

Plans never punish missed sessions — a missed slot simply stays `planned`, and there is no streak,
decay, or blocking anywhere in the vocabulary. A speed target must sit inside the user's active
calibration range when one exists. Mode profiles are descriptive defaults: no field can lock the
reader into a mode or forbid fixed/manual controls.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field

HORIZON_WEEKS = 4
MIN_WEEKLY_SESSIONS = 1
MAX_WEEKLY_SESSIONS = 7
MIN_SESSION_MINUTES = 5
MAX_SESSION_MINUTES = 120
MAX_TARGET_WPM = 1500

# Stored preference only (ADR 0030 D3): no scheduler exists in v1, delivery is future work.
_REMINDER_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class TrainingMode(StrEnum):
    """The four declared practice modes; all are guidance, none is enforcement."""

    STUDY = "study"
    SPEED = "speed"
    COMPREHENSION = "comprehension"
    LEARNING = "learning"


class TrainingModeProfile(BaseModel):
    """A mode's descriptive default. The field set is closed and contains no enforcement flag."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    mode: TrainingMode
    intent: str
    default_session_minutes: int
    supports_target_wpm: bool


MODE_PROFILES: dict[TrainingMode, TrainingModeProfile] = {
    TrainingMode.STUDY: TrainingModeProfile(
        mode=TrainingMode.STUDY,
        intent="Work through material methodically with generous session length.",
        default_session_minutes=25,
        supports_target_wpm=False,
    ),
    TrainingMode.SPEED: TrainingModeProfile(
        mode=TrainingMode.SPEED,
        intent="Practice faster speeds inside evidence-backed calibration bounds.",
        default_session_minutes=15,
        supports_target_wpm=True,
    ),
    TrainingMode.COMPREHENSION: TrainingModeProfile(
        mode=TrainingMode.COMPREHENSION,
        intent="Pair reading with scored comprehension questions.",
        default_session_minutes=20,
        supports_target_wpm=False,
    ),
    TrainingMode.LEARNING: TrainingModeProfile(
        mode=TrainingMode.LEARNING,
        intent="Alternate reading with review of earlier material.",
        default_session_minutes=30,
        supports_target_wpm=False,
    ),
}


class PlanStatus(StrEnum):
    """One active plan per user; archived is terminal history."""

    ACTIVE = "active"
    PAUSED = "paused"
    ARCHIVED = "archived"


class SlotStatus(StrEnum):
    """`planned` is the resting state of a slot — including a missed one, by design."""

    PLANNED = "planned"
    COMPLETED = "completed"
    SKIPPED = "skipped"


class InvalidTraining(ValueError):
    """A client error: malformed plan input, an out-of-range speed goal, or an illegal transition."""


def validate_timezone(value: str) -> str:
    """The plan's IANA timezone; unknown zones are a client error, not a silent UTC fallback."""
    try:
        ZoneInfo(value)
    except Exception as exc:  # ZoneInfo raises several concrete errors; one honest message.
        raise InvalidTraining(f"timezone {value!r} is not a known IANA zone") from exc
    return value


def validate_reminder_time(value: str | None) -> str | None:
    if value is None:
        return None
    if not _REMINDER_TIME.fullmatch(value):
        raise InvalidTraining("reminder_time must be HH:MM between 00:00 and 23:59")
    return value


def planned_dates(start: date, weekly_sessions: int, count: int) -> list[date]:
    """The slot dates: `weekly_sessions` per week, evenly spaced, deterministic from the start.

    With 7 sessions per week the slots are consecutive days; with 1 they are 7 days apart. A
    rounding collision (possible only for the tighter spacings) advances a day rather than merging.
    """
    dates: list[date] = []
    for index in range(count):
        offset = round(index * 7 / weekly_sessions)
        day = start + timedelta(days=offset)
        if dates and day <= dates[-1]:
            day = dates[-1] + timedelta(days=1)
        dates.append(day)
    return dates


def completion_date(completed_at: datetime, plan_timezone: str) -> date:
    """The local day a completion belongs to, in the plan's timezone."""
    return completed_at.astimezone(ZoneInfo(plan_timezone)).date()


def utc_now_naive_guard(now: datetime) -> datetime:
    if now.tzinfo is None:
        return now.replace(tzinfo=UTC)
    return now


class TrainingPlan(BaseModel):
    """One practice plan; exactly one may be active per user (creation supersedes)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    plan_id: str
    tenant_id: str
    user_id: str
    mode: TrainingMode
    weekly_sessions: int = Field(ge=MIN_WEEKLY_SESSIONS, le=MAX_WEEKLY_SESSIONS)
    session_minutes: int = Field(ge=MIN_SESSION_MINUTES, le=MAX_SESSION_MINUTES)
    target_wpm: int | None = Field(default=None, ge=1, le=MAX_TARGET_WPM)
    language: str | None = None
    timezone: str
    reminder_enabled: bool = False
    reminder_time: str | None = None
    status: PlanStatus
    start_date: date
    created_at: datetime
    updated_at: datetime


class TrainingSlot(BaseModel):
    """One planned session slot; a missed slot stays `planned` — that is the whole punishment."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    plan_id: str
    day_index: int = Field(ge=0)
    planned_date: date
    status: SlotStatus = SlotStatus.PLANNED
    completed_at: datetime | None = None
    completed_date: date | None = None
