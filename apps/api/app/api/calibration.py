"""The calibration API (F5-01, ADR 0028): protocol runs, trials, and derived profiles.

Every route is owner-scoped to the actor's own calibration data. The protocol is server-driven:
`POST /runs` assigns the counterbalanced order, the client submits one trial per assigned speed,
and the profile is either a range with recorded uncertainty or an honest refusal (422 on protocol
violations, 403 on foreign records, 404 for an honestly empty profile).
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field

from app.api.reading import request_id_of
from app.api.security import ActorDep, WriterDep
from app.application.calibration import CalibrationService
from app.domain.calibration import (
    CALIBRATION_POLICY_VERSION,
    CalibrationProfile,
    CalibrationRun,
    CalibrationTrial,
    InvalidCalibration,
    TrialInput,
)
from app.domain.calibration_passages import has_passages, passages_for
from app.domain.errors import AuthorizationDenied

router = APIRouter()

_FORBIDDEN_DETAIL = "forbidden"


def _service(request: Request) -> CalibrationService:
    service = getattr(request.app.state, "calibration_service", None)
    if service is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="calibration service unavailable")
    return service


class RunCreated(BaseModel):
    """A new protocol run with its assigned (seeded, reproducible) trial order."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    language: str
    domain: str
    trial_wpm: list[int] = Field(description="One target WPM per trial, in assigned order.")
    status: str
    policy_version: str
    created_at: str


class TrialView(BaseModel):
    """One recorded trial's raw signals."""

    model_config = ConfigDict(extra="forbid")

    trial_index: int
    target_wpm: int
    effective_wpm: int
    comprehension: int
    confidence: int
    effort: int
    fatigue: int
    recorded_at: str


class RunView(BaseModel):
    """A run with its assigned order, recorded trials, and current protocol state."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    language: str
    domain: str
    trial_wpm: list[int]
    status: str
    policy_version: str
    created_at: str
    trials: list[TrialView]


class StartRunRequest(BaseModel):
    """The scope to calibrate: a BCP-47 language and an optional domain label."""

    model_config = ConfigDict(extra="forbid")

    language: str = Field(min_length=2, max_length=35, description="BCP-47 language tag.")
    domain: str | None = Field(default=None, max_length=64, description="Content domain label.")


class SubmitTrialRequest(BaseModel):
    """One trial's raw signals, submitted against its assigned index."""

    model_config = ConfigDict(extra="forbid")

    trial_index: int = Field(ge=0)
    target_wpm: int = Field(gt=0)
    effective_wpm: int = Field(gt=0)
    comprehension: int = Field(ge=0, le=100)
    confidence: int = Field(ge=0, le=100)
    effort: int = Field(ge=1, le=5)
    fatigue: int = Field(ge=1, le=5)


class ProfileView(BaseModel):
    """The derived guidance: a range with recorded evidence, or an honest refusal."""

    model_config = ConfigDict(extra="forbid")

    language: str
    domain: str
    status: str = Field(description="'active', 'insufficient', 'skipped', or 'stale' (recalibration trigger).")
    recommended_low: int | None
    recommended_high: int | None
    trials_count: int
    usable_count: int
    first_trial_at: str | None
    last_trial_at: str | None
    policy_version: str = CALIBRATION_POLICY_VERSION
    computed_at: str | None


class PassageView(BaseModel):
    """One synthetic calibration passage the client renders for a trial."""

    model_config = ConfigDict(extra="forbid")

    passage_id: str
    language: str
    title: str
    text: str


class PassageSetView(BaseModel):
    """The passage set for a language, with the honest fallback flag."""

    model_config = ConfigDict(extra="forbid")

    language: str
    fallback: bool = Field(description="True when the language has no set and English was returned.")
    passages: list[PassageView]


def _profile_view(profile: CalibrationProfile) -> ProfileView:
    return ProfileView(
        language=profile.language,
        domain=profile.domain,
        status=profile.status.value,
        recommended_low=profile.recommended_low,
        recommended_high=profile.recommended_high,
        trials_count=profile.trials_count,
        usable_count=profile.usable_count,
        first_trial_at=profile.first_trial_at.isoformat() if profile.first_trial_at else None,
        last_trial_at=profile.last_trial_at.isoformat() if profile.last_trial_at else None,
        policy_version=profile.policy_version,
        computed_at=profile.computed_at.isoformat() if profile.computed_at else None,
    )


def _run_view(run: CalibrationRun, trials: list[CalibrationTrial]) -> RunView:
    return RunView(
        run_id=run.run_id,
        language=run.language,
        domain=run.domain,
        trial_wpm=list(run.trial_wpm),
        status=run.status.value,
        policy_version=run.policy_version,
        created_at=run.created_at.isoformat(),
        trials=[
            TrialView(
                trial_index=trial.trial_index,
                target_wpm=trial.target_wpm,
                effective_wpm=trial.effective_wpm,
                comprehension=trial.comprehension,
                confidence=trial.confidence,
                effort=trial.effort,
                fatigue=trial.fatigue,
                recorded_at=trial.recorded_at.isoformat(),
            )
            for trial in trials
        ],
    )


@router.post(
    "/api/v1/calibration/runs",
    response_model=RunCreated,
    status_code=status.HTTP_201_CREATED,
    summary="Start a calibration run",
)
def start_run(body: StartRunRequest, context: WriterDep, request: Request) -> RunCreated:
    """Start (or restart, superseding any active run) the protocol for one scope."""
    try:
        run = _service(request).start_run(
            actor=context.actor,
            language=body.language,
            domain=body.domain,
            request_id=request_id_of(request),
        )
    except AuthorizationDenied:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_FORBIDDEN_DETAIL) from None
    except InvalidCalibration as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from None
    return RunCreated(
        run_id=run.run_id,
        language=run.language,
        domain=run.domain,
        trial_wpm=list(run.trial_wpm),
        status=run.status.value,
        policy_version=run.policy_version,
        created_at=run.created_at.isoformat(),
    )


@router.get(
    "/api/v1/calibration/runs/{run_id}",
    response_model=RunView,
    summary="Inspect a calibration run",
)
def get_run(run_id: str, context: ActorDep, request: Request) -> RunView:
    """The run with its assigned order and recorded trials; foreign runs are 403, not 404."""
    try:
        run = _service(request).get_run(actor=context.actor, run_id=run_id, request_id=request_id_of(request))
        trials = _service(request).trials_of(actor=context.actor, run_id=run_id, request_id=request_id_of(request))
    except AuthorizationDenied:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_FORBIDDEN_DETAIL) from None
    except InvalidCalibration as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from None
    return _run_view(run, trials)


@router.post(
    "/api/v1/calibration/runs/{run_id}/trials",
    response_model=TrialView,
    status_code=status.HTTP_201_CREATED,
    summary="Submit one trial result",
)
def submit_trial(run_id: str, body: SubmitTrialRequest, context: WriterDep, request: Request) -> TrialView:
    """The trial must match its assigned speed and index; duplicates are a client error."""
    try:
        trial = _service(request).submit_trial(
            actor=context.actor,
            run_id=run_id,
            trial_index=body.trial_index,
            trial=TrialInput(
                target_wpm=body.target_wpm,
                effective_wpm=body.effective_wpm,
                comprehension=body.comprehension,
                confidence=body.confidence,
                effort=body.effort,
                fatigue=body.fatigue,
            ),
            request_id=request_id_of(request),
        )
    except AuthorizationDenied:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_FORBIDDEN_DETAIL) from None
    except InvalidCalibration as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from None
    return TrialView(
        trial_index=trial.trial_index,
        target_wpm=trial.target_wpm,
        effective_wpm=trial.effective_wpm,
        comprehension=trial.comprehension,
        confidence=trial.confidence,
        effort=trial.effort,
        fatigue=trial.fatigue,
        recorded_at=trial.recorded_at.isoformat(),
    )


@router.post(
    "/api/v1/calibration/runs/{run_id}/complete",
    response_model=ProfileView,
    summary="Complete the protocol and derive the profile",
)
def complete_run(run_id: str, context: WriterDep, request: Request) -> ProfileView:
    """Every trial must be recorded; the derivation is a range or an honest refusal."""
    try:
        profile = _service(request).complete_run(actor=context.actor, run_id=run_id, request_id=request_id_of(request))
    except AuthorizationDenied:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_FORBIDDEN_DETAIL) from None
    except InvalidCalibration as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from None
    return _profile_view(profile)


@router.post(
    "/api/v1/calibration/runs/{run_id}/abandon",
    response_model=RunView,
    summary="Abandon a calibration run",
)
def abandon_run(run_id: str, context: WriterDep, request: Request) -> RunView:
    """Abandoned calibration produces no profile; this is a normal outcome, not an error."""
    try:
        run = _service(request).abandon_run(actor=context.actor, run_id=run_id, request_id=request_id_of(request))
        trials = _service(request).trials_of(actor=context.actor, run_id=run_id, request_id=request_id_of(request))
    except AuthorizationDenied:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_FORBIDDEN_DETAIL) from None
    except InvalidCalibration as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from None
    return _run_view(run, trials)


@router.get(
    "/api/v1/calibration/profile",
    response_model=ProfileView,
    summary="Read the calibration profile",
)
def get_profile(language: str, context: ActorDep, request: Request, domain: str | None = None) -> ProfileView:
    """The scope's guidance with read-time staleness, or 404 when none exists (honest empty)."""
    try:
        profile = _service(request).get_profile(
            actor=context.actor, language=language, domain=domain, request_id=request_id_of(request)
        )
    except AuthorizationDenied:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_FORBIDDEN_DETAIL) from None
    except InvalidCalibration as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from None
    if profile is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="no calibration profile")
    return _profile_view(profile)


@router.post(
    "/api/v1/calibration/profile/skip",
    response_model=ProfileView,
    summary="Decline calibration for a scope",
)
def skip_profile(body: StartRunRequest, context: WriterDep, request: Request) -> ProfileView:
    """A skipped profile carries no evidence, is never stale, and the UI must not nag."""
    try:
        profile = _service(request).skip_profile(
            actor=context.actor,
            language=body.language,
            domain=body.domain,
            request_id=request_id_of(request),
        )
    except AuthorizationDenied:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_FORBIDDEN_DETAIL) from None
    except InvalidCalibration as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from None
    return _profile_view(profile)


@router.delete(
    "/api/v1/calibration/profile",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Reset calibration for a scope",
)
def reset_profile(language: str, context: WriterDep, request: Request, domain: str | None = None) -> None:
    """Forget the profile and the run history for this scope."""
    try:
        _service(request).reset_profile(
            actor=context.actor, language=language, domain=domain, request_id=request_id_of(request)
        )
    except AuthorizationDenied:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_FORBIDDEN_DETAIL) from None
    except InvalidCalibration as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from None


@router.get(
    "/api/v1/calibration/passages",
    response_model=PassageSetView,
    summary="The synthetic passage set for a language",
)
def get_passages(language: str, context: ActorDep, request: Request) -> PassageSetView:
    """Platform passages for calibration trials; unsupported languages get the English fallback."""
    return PassageSetView(
        language=language,
        fallback=not has_passages(language),
        passages=[
            PassageView(
                passage_id=passage.passage_id,
                language=passage.language,
                title=passage.title,
                text=passage.text,
            )
            for passage in passages_for(language)
        ],
    )
