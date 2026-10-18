"""The calibration service (F5-01, ADR 0028): run lifecycle, trial intake, and profile guidance.

Ownership is per user, not per document: an actor reads and writes only their own calibration data,
and every denied attempt is audited. The state machine lives here — trials require an in-progress
run and the exact assigned speed, completion requires every trial, and an abandoned or superseded
run never produces a profile.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import NoReturn

from app.application.ports import AuditLog, CalibrationRepository
from app.domain.authorization import Actor
from app.domain.calibration import (
    CALIBRATION_POLICY_VERSION,
    CalibrationProfile,
    CalibrationRun,
    CalibrationTrial,
    InvalidCalibration,
    ProfileStatus,
    RunStatus,
    TrialInput,
    assign_trial_order,
    derive_profile,
    is_stale,
    normalize_domain,
    normalize_language,
)
from app.domain.errors import AuthorizationDenied


def _now() -> datetime:
    return datetime.now(UTC)


class CalibrationService:
    """Application boundary for the calibration protocol."""

    def __init__(self, *, calibrations: CalibrationRepository, audit: AuditLog) -> None:
        self._calibrations = calibrations
        self._audit = audit

    # --- ownership --------------------------------------------------------------------------------

    def _deny(self, actor: Actor, action: str, resource_id: str, request_id: str | None) -> NoReturn:
        self._audit.record(
            action=action,
            outcome="denied",
            reason="calibration record is absent or not owned by the actor",
            actor_user_id=actor.user_id,
            tenant_id=actor.tenant_id,
            request_id=request_id,
            resource_type="calibration",
            resource_id=resource_id,
        )
        raise AuthorizationDenied()

    def _owned_run(self, actor: Actor, run_id: str, request_id: str | None) -> CalibrationRun:
        run = self._calibrations.get_run(run_id)
        if run is None or run.tenant_id != actor.tenant_id or run.user_id != actor.user_id:
            self._deny(actor, "calibrate", run_id, request_id)
        return run

    # --- runs -------------------------------------------------------------------------------------

    def start_run(
        self,
        *,
        actor: Actor,
        language: str,
        domain: str | None = None,
        request_id: str | None = None,
        now: datetime | None = None,
    ) -> CalibrationRun:
        """Start (or restart, superseding any active run) the protocol for one scope."""
        scope_language = normalize_language(language)
        scope_domain = normalize_domain(domain)
        self._calibrations.abandon_active_runs(
            tenant_id=actor.tenant_id,
            user_id=actor.user_id,
            language=scope_language,
            domain=scope_domain,
        )
        seed = uuid.uuid4().hex
        run = CalibrationRun(
            run_id=str(uuid.uuid4()),
            tenant_id=actor.tenant_id,
            user_id=actor.user_id,
            language=scope_language,
            domain=scope_domain,
            seed=seed,
            trial_wpm=assign_trial_order(seed),
            status=RunStatus.IN_PROGRESS,
            created_at=now or _now(),
        )
        self._calibrations.save_run(run)
        self._audit.record(
            action="calibrate",
            outcome="allowed",
            reason="calibration run started",
            actor_user_id=actor.user_id,
            tenant_id=actor.tenant_id,
            request_id=request_id,
            resource_type="calibration_run",
            resource_id=run.run_id,
        )
        return run

    def get_run(self, *, actor: Actor, run_id: str, request_id: str | None = None) -> CalibrationRun:
        """Return the run with its assigned order and recorded trials are fetched separately."""
        return self._owned_run(actor, run_id, request_id)

    def trials_of(self, *, actor: Actor, run_id: str, request_id: str | None = None) -> list[CalibrationTrial]:
        """The recorded trials of an owned run, in assigned order."""
        self._owned_run(actor, run_id, request_id)
        return self._calibrations.trials_of_run(run_id)

    # --- trials -----------------------------------------------------------------------------------

    def submit_trial(
        self,
        *,
        actor: Actor,
        run_id: str,
        trial_index: int,
        trial: TrialInput,
        request_id: str | None = None,
        now: datetime | None = None,
    ) -> CalibrationTrial:
        """Record one trial result against its assigned position in the protocol."""
        run = self._owned_run(actor, run_id, request_id)
        if run.status != RunStatus.IN_PROGRESS:
            raise InvalidCalibration(f"run {run_id} is {run.status.value}, not in progress")
        if not 0 <= trial_index < len(run.trial_wpm):
            raise InvalidCalibration(f"trial_index {trial_index} is outside the protocol")
        if trial.target_wpm != run.trial_wpm[trial_index]:
            raise InvalidCalibration(
                f"trial {trial_index} was assigned {run.trial_wpm[trial_index]} WPM, not {trial.target_wpm} WPM"
            )
        stored = CalibrationTrial(
            run_id=run_id,
            trial_index=trial_index,
            target_wpm=trial.target_wpm,
            effective_wpm=trial.effective_wpm,
            comprehension=trial.comprehension,
            confidence=trial.confidence,
            effort=trial.effort,
            fatigue=trial.fatigue,
            recorded_at=now or _now(),
        )
        if not self._calibrations.add_trial(stored):
            raise InvalidCalibration(f"trial {trial_index} of run {run_id} is already recorded")
        return stored

    # --- completion --------------------------------------------------------------------------------

    def complete_run(
        self,
        *,
        actor: Actor,
        run_id: str,
        request_id: str | None = None,
        now: datetime | None = None,
    ) -> CalibrationProfile:
        """Finish the protocol: derive the profile from the recorded trials or refuse."""
        run = self._owned_run(actor, run_id, request_id)
        if run.status != RunStatus.IN_PROGRESS:
            raise InvalidCalibration(f"run {run_id} is {run.status.value}, not in progress")
        trials = self._calibrations.trials_of_run(run_id)
        if len(trials) != len(run.trial_wpm):
            raise InvalidCalibration(f"run {run_id} has {len(trials)} of {len(run.trial_wpm)} trials recorded")
        completed = run.model_copy(update={"status": RunStatus.COMPLETED})
        self._calibrations.save_run(completed)
        profile = derive_profile(
            trials=trials,
            first_trial_at=trials[0].recorded_at,
            last_trial_at=trials[-1].recorded_at,
        ).model_copy(
            update={
                "tenant_id": actor.tenant_id,
                "user_id": actor.user_id,
                "language": run.language,
                "domain": run.domain,
                "computed_at": now or _now(),
            }
        )
        self._calibrations.save_profile(profile)
        return profile

    def abandon_run(self, *, actor: Actor, run_id: str, request_id: str | None = None) -> CalibrationRun:
        """Abandon an in-progress run; abandoned calibration produces no profile (ADR 0028 D4)."""
        run = self._owned_run(actor, run_id, request_id)
        if run.status == RunStatus.COMPLETED:
            raise InvalidCalibration(f"run {run_id} is already completed")
        abandoned = run.model_copy(update={"status": RunStatus.ABANDONED})
        self._calibrations.save_run(abandoned)
        return abandoned

    # --- profiles ---------------------------------------------------------------------------------

    def get_profile(
        self,
        *,
        actor: Actor,
        language: str,
        domain: str | None = None,
        request_id: str | None = None,
        now: datetime | None = None,
    ) -> CalibrationProfile | None:
        """The scope's guidance, with staleness derived on read — or None (honest empty)."""
        scope_language = normalize_language(language)
        scope_domain = normalize_domain(domain)
        profile = self._calibrations.get_profile(
            tenant_id=actor.tenant_id,
            user_id=actor.user_id,
            language=scope_language,
            domain=scope_domain,
        )
        if profile is None:
            return None
        if profile.status == ProfileStatus.ACTIVE and is_stale(profile, now=now or _now()):
            return profile.model_copy(update={"status": ProfileStatus.STALE})
        return profile

    def skip_profile(
        self,
        *,
        actor: Actor,
        language: str,
        domain: str | None = None,
        request_id: str | None = None,
        now: datetime | None = None,
    ) -> CalibrationProfile:
        """Record that the user declines calibration for this scope; never stale, never nagged.

        A skip declines calibration; it must not destroy an active profile -- reset is the
        explicit deletion path (cleanup P1 item 3).
        """
        scope_language = normalize_language(language)
        scope_domain = normalize_domain(domain)
        existing = self._calibrations.get_profile(
            tenant_id=actor.tenant_id,
            user_id=actor.user_id,
            language=scope_language,
            domain=scope_domain,
        )
        if existing is not None and existing.status is ProfileStatus.ACTIVE:
            raise InvalidCalibration("an active profile exists; reset it before skipping")
        profile = CalibrationProfile(
            tenant_id=actor.tenant_id,
            user_id=actor.user_id,
            language=scope_language,
            domain=scope_domain,
            policy_version=CALIBRATION_POLICY_VERSION,
            status=ProfileStatus.SKIPPED,
            computed_at=now or _now(),
        )
        self._calibrations.save_profile(profile)
        return profile

    def reset_profile(
        self,
        *,
        actor: Actor,
        language: str,
        domain: str | None = None,
        request_id: str | None = None,
    ) -> None:
        """Forget calibration for this scope: profile and run history go away (ADR 0028 D5)."""
        scope_language = normalize_language(language)
        scope_domain = normalize_domain(domain)
        self._calibrations.delete_profile(
            tenant_id=actor.tenant_id,
            user_id=actor.user_id,
            language=scope_language,
            domain=scope_domain,
        )
        self._calibrations.delete_runs(
            tenant_id=actor.tenant_id,
            user_id=actor.user_id,
            language=scope_language,
            domain=scope_domain,
        )
