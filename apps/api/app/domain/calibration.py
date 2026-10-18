"""The calibration domain (F5-01, ADR 0028): a server-driven protocol that estimates a useful speed
range by language and domain — product guidance, never diagnosis or a validated assessment.

The client cannot define the measurement: the server assigns the trial order (seeded, so the same
run always reproduces the same counterbalanced order), accepts one trial result per assigned speed,
and derives a profile that is either a range with recorded uncertainty or an honest refusal
(`insufficient`, no range). Staleness is computed on read; skipping and resetting are user rights.
"""

from __future__ import annotations

import random
import re
from collections.abc import Iterable
from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

CALIBRATION_POLICY_VERSION = "calibration-v1"
SPEED_LADDER = (250, 400, 600, 850)
COMPREHENSION_FLOOR = 70
MIN_USABLE_TRIALS = 2
STALE_AFTER_DAYS = 90

# Light BCP-47 shape validation, the same posture as the correction language (ADR 0026): shape only,
# not linguistic support.
_LANGUAGE_TAG = re.compile(r"^[A-Za-z]{2,8}(-[A-Za-z0-9]{1,8})*$")
MAX_DOMAIN_LENGTH = 64
DEFAULT_DOMAIN = "general"


class RunStatus(StrEnum):
    """The protocol state machine: one direction, no shortcuts back into progress."""

    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    ABANDONED = "abandoned"


class ProfileStatus(StrEnum):
    """What the profile claims; `stale` is derived at read time, never stored."""

    ACTIVE = "active"
    INSUFFICIENT = "insufficient"
    SKIPPED = "skipped"
    STALE = "stale"


class InvalidCalibration(ValueError):
    """A client error: malformed run, trial, or profile input."""


def normalize_language(value: str) -> str:
    if not _LANGUAGE_TAG.fullmatch(value or ""):
        raise InvalidCalibration(f"language {value!r} is not a BCP-47 language tag")
    return value


def normalize_domain(value: str | None) -> str:
    if value is None or value == "":
        return DEFAULT_DOMAIN
    label = value.strip().lower()
    if not label or len(label) > MAX_DOMAIN_LENGTH:
        raise InvalidCalibration(f"domain must be 1..{MAX_DOMAIN_LENGTH} characters")
    return label


def assign_trial_order(seed: str) -> tuple[int, ...]:
    """The counterbalanced order for one run: a seeded shuffle of the fixed speed ladder.

    The same seed always reproduces the same order (asserted by test), so a stored run is
    reproducible evidence, not a suggestion.
    """
    return tuple(random.Random(seed).sample(SPEED_LADDER, len(SPEED_LADDER)))


class TrialInput(BaseModel):
    """One trial's raw signals as the client reported them; all values are kept, none adjusted."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    target_wpm: int = Field(gt=0)
    effective_wpm: int = Field(gt=0)
    comprehension: int = Field(ge=0, le=100)
    confidence: int = Field(ge=0, le=100)
    effort: int = Field(ge=1, le=5)
    fatigue: int = Field(ge=1, le=5)


class CalibrationTrial(TrialInput):
    """A stored trial: the input signals plus where the trial sat in the assigned order."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    run_id: str
    trial_index: int = Field(ge=0)
    recorded_at: datetime


class CalibrationRun(BaseModel):
    """One protocol execution for one (user, language, domain) scope; single-active per scope."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    run_id: str
    tenant_id: str
    user_id: str
    language: str
    domain: str
    seed: str
    trial_wpm: tuple[int, ...]
    status: RunStatus
    policy_version: str = CALIBRATION_POLICY_VERSION
    created_at: datetime


class CalibrationProfile(BaseModel):
    """The derived guidance for one (user, language, domain) scope.

    `status` stored here is `active`, `insufficient`, or `skipped`; `stale` is derived on read from
    the evidence window (ADR 0028 D5) and never persisted.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    tenant_id: str = ""
    user_id: str = ""
    language: str = ""
    domain: str = ""
    policy_version: str = CALIBRATION_POLICY_VERSION
    status: ProfileStatus
    recommended_low: int | None = None
    recommended_high: int | None = None
    trials_count: int = 0
    usable_count: int = 0
    first_trial_at: datetime | None = None
    last_trial_at: datetime | None = None
    computed_at: datetime | None = None


def derive_profile(
    *,
    trials: Iterable[TrialInput],
    first_trial_at: datetime,
    last_trial_at: datetime,
) -> CalibrationProfile:
    """Derive the guidance from completed trials: a range over usable speeds, or an honest refusal.

    A speed is usable when its comprehension is at or above the floor; fewer than `MIN_USABLE_TRIALS`
    usable speeds produce an `insufficient` profile with **no range** — the UI shows the raw trials
    instead of a fabricated number.
    """
    ordered = tuple(trials)
    usable = sorted(trial.target_wpm for trial in ordered if trial.comprehension >= COMPREHENSION_FLOOR)
    if len(usable) >= MIN_USABLE_TRIALS:
        return CalibrationProfile(
            status=ProfileStatus.ACTIVE,
            recommended_low=usable[0],
            recommended_high=usable[-1],
            trials_count=len(ordered),
            usable_count=len(usable),
            first_trial_at=first_trial_at,
            last_trial_at=last_trial_at,
        )
    return CalibrationProfile(
        status=ProfileStatus.INSUFFICIENT,
        trials_count=len(ordered),
        usable_count=len(usable),
        first_trial_at=first_trial_at,
        last_trial_at=last_trial_at,
    )


def is_stale(profile: CalibrationProfile, *, now: datetime) -> bool:
    """A recalibration trigger: an evidence-bearing profile whose window closed too long ago.

    Profiles without evidence (skipped) are never stale — there is nothing to re-measure until the
    user chooses to calibrate.
    """
    if profile.last_trial_at is None:
        return False
    return (now - profile.last_trial_at).days >= STALE_AFTER_DAYS
