"""The in-memory `CalibrationRepository` (F5-01): hermetic tests mirror the SQL semantics exactly.

Same uniqueness keys (`(run_id, trial_index)` for trials, `(tenant, user, language, domain)` for
profiles), same single-active-run supersede, same deletion coverage for reset — so a hermetic
failure is a real contract failure, not fake-versus-SQL drift.
"""

from __future__ import annotations

from app.domain.calibration import (
    CalibrationProfile,
    CalibrationRun,
    CalibrationTrial,
    RunStatus,
)


class InMemoryCalibrationRepository:
    """The whole calibration store in dictionaries, ordered like the SQL implementation."""

    def __init__(self) -> None:
        self._runs: dict[str, CalibrationRun] = {}
        self._trials: dict[tuple[str, int], CalibrationTrial] = {}
        self._profiles: dict[tuple[str, str, str, str], CalibrationProfile] = {}

    # --- runs -------------------------------------------------------------------------------------

    def save_run(self, run: CalibrationRun) -> None:
        self._runs[run.run_id] = run

    def get_run(self, run_id: str) -> CalibrationRun | None:
        return self._runs.get(run_id)

    def abandon_active_runs(self, *, tenant_id: str, user_id: str, language: str, domain: str) -> int:
        """Supersede every in-progress run of the scope; calibration is single-active."""
        count = 0
        for index, run in self._runs.items():
            if (
                run.tenant_id == tenant_id
                and run.user_id == user_id
                and run.language == language
                and run.domain == domain
                and run.status == RunStatus.IN_PROGRESS
            ):
                superseded = run.model_copy(update={"status": RunStatus.ABANDONED})
                self._runs[index] = superseded
                count += 1
        return count

    def delete_runs(self, *, tenant_id: str, user_id: str, language: str, domain: str) -> int:
        orphans = [
            run_id
            for run_id, run in self._runs.items()
            if run.tenant_id == tenant_id
            and run.user_id == user_id
            and run.language == language
            and run.domain == domain
        ]
        for run_id in orphans:
            del self._runs[run_id]
        for key in [key for key in self._trials if key[0] in orphans]:
            del self._trials[key]
        return len(orphans)

    def delete_for_user(self, tenant_id: str, user_id: str) -> int:
        """Remove every run, trial, and profile of the user (F5-06 wipe); return the count."""
        run_ids = [
            run_id for run_id, run in self._runs.items() if run.tenant_id == tenant_id and run.user_id == user_id
        ]
        for run_id in run_ids:
            del self._runs[run_id]
        trial_keys = [key for key in self._trials if key[0] in run_ids]
        for tkey in trial_keys:
            del self._trials[tkey]
        profile_keys = [
            key
            for key, profile in self._profiles.items()
            if profile.tenant_id == tenant_id and profile.user_id == user_id
        ]
        for pkey in profile_keys:
            del self._profiles[pkey]
        return len(run_ids) + len(trial_keys) + len(profile_keys)

    def runs_for_user(self, tenant_id: str, user_id: str) -> list[CalibrationRun]:
        """The user's runs across scopes, oldest first (the export source, F5-06)."""
        runs = [run for run in self._runs.values() if run.tenant_id == tenant_id and run.user_id == user_id]
        return sorted(runs, key=lambda run: run.created_at)

    def profiles_for_user(self, tenant_id: str, user_id: str) -> list[CalibrationProfile]:
        """The user's profiles across scopes (the export source, F5-06)."""
        return [
            profile
            for profile in self._profiles.values()
            if profile.tenant_id == tenant_id and profile.user_id == user_id
        ]

    # --- trials -----------------------------------------------------------------------------------

    def add_trial(self, trial: CalibrationTrial) -> bool:
        """Insert the trial unless its index is already taken; False means a duplicate."""
        key = (trial.run_id, trial.trial_index)
        if key in self._trials:
            return False
        self._trials[key] = trial
        return True

    def trials_of_run(self, run_id: str) -> list[CalibrationTrial]:
        return sorted(
            (trial for trial in self._trials.values() if trial.run_id == run_id),
            key=lambda trial: trial.trial_index,
        )

    # --- profiles ---------------------------------------------------------------------------------

    def save_profile(self, profile: CalibrationProfile) -> None:
        key = (profile.tenant_id, profile.user_id, profile.language, profile.domain)
        self._profiles[key] = profile

    def get_profile(self, *, tenant_id: str, user_id: str, language: str, domain: str) -> CalibrationProfile | None:
        return self._profiles.get((tenant_id, user_id, language, domain))

    def delete_profile(self, *, tenant_id: str, user_id: str, language: str, domain: str) -> bool:
        key = (tenant_id, user_id, language, domain)
        if key in self._profiles:
            del self._profiles[key]
            return True
        return False
