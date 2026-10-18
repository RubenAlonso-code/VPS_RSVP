"""F5-01 (ADR 0028): calibration sessions and profiles.

The protocol is server-driven: a run assigns one trial per speed from a fixed ladder in a seeded,
counterbalanced order; trials collect raw comprehension/confidence/effort/fatigue signals; the
profile is a range with recorded uncertainty or an honest refusal (never a fabricated number).
Staleness is a read-time recalibration trigger; skipping and resetting are user rights.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from app.adapters.memory.audit import RecordingAuditLog
from app.adapters.memory.calibration import InMemoryCalibrationRepository
from app.application.calibration import CalibrationService
from app.domain.authorization import Actor
from app.domain.calibration import (
    CALIBRATION_POLICY_VERSION,
    CalibrationProfile,
    InvalidCalibration,
    ProfileStatus,
    TrialInput,
    assign_trial_order,
    derive_profile,
)
from app.domain.errors import AuthorizationDenied
from app.domain.identity import Role

TENANT = "tenant-1"
USER = "user-1"

# A completed run whose evidence window closes on Jan 1st 2026; 91 days later the profile is stale.
SEEN_AT = (datetime(2026, 1, 1, 12, 0, tzinfo=UTC), datetime(2026, 1, 1, 12, 5, tzinfo=UTC))
FRESH_AT = SEEN_AT[1] + timedelta(days=91)


def _actor() -> Actor:
    return Actor(user_id=USER, tenant_id=TENANT, role=Role.MEMBER)


def _trial(speed: int, comprehension: int = 80) -> TrialInput:
    return TrialInput(
        target_wpm=speed,
        effective_wpm=speed,
        comprehension=comprehension,
        confidence=50,
        effort=2,
        fatigue=1,
    )


class CalibrationWorld:
    """The service over the in-memory repository; mirrors the runtime composition."""

    def __init__(self) -> None:
        self.repository = InMemoryCalibrationRepository()
        self.audit = RecordingAuditLog()
        self.service = CalibrationService(calibrations=self.repository, audit=self.audit)


@pytest.fixture()
def world() -> CalibrationWorld:
    return CalibrationWorld()


class TestTrialOrderAssignment:
    def test_order_is_a_permutation_of_the_fixed_ladder(self) -> None:
        order = assign_trial_order(seed="seed-1")
        assert sorted(order) == [250, 400, 600, 850]

    def test_same_seed_reproduces_the_same_order(self) -> None:
        assert assign_trial_order(seed="seed-1") == assign_trial_order(seed="seed-1")

    def test_different_seeds_counterbalance(self) -> None:
        orders = {assign_trial_order(seed=f"seed-{n}") for n in range(40)}
        assert len(orders) > 1


class TestDeriveProfile:
    def _trials(self, comprehension_by_speed: dict[int, int]) -> tuple[TrialInput, ...]:
        return tuple(
            TrialInput(
                target_wpm=speed,
                effective_wpm=speed,
                comprehension=comprehension_by_speed.get(speed, 80),
                confidence=50,
                effort=2,
                fatigue=1,
            )
            for speed in (250, 400, 600, 850)
        )

    def test_range_is_min_to_max_of_usable_speeds(self) -> None:
        profile = derive_profile(
            trials=self._trials({250: 50, 400: 85, 600: 80, 850: 40}),
            first_trial_at=SEEN_AT[0],
            last_trial_at=SEEN_AT[1],
        )
        assert (profile.recommended_low, profile.recommended_high) == (400, 600)
        assert profile.status == "active"
        assert profile.trials_count == 4
        assert profile.usable_count == 2

    def test_insufficient_evidence_produces_no_range(self) -> None:
        profile = derive_profile(
            trials=self._trials({250: 90, 400: 30, 600: 20, 850: 10}),
            first_trial_at=SEEN_AT[0],
            last_trial_at=SEEN_AT[1],
        )
        assert profile.status == "insufficient"
        assert profile.recommended_low is None
        assert profile.recommended_high is None
        assert profile.usable_count == 1

    def test_profile_records_policy_version_and_evidence_window(self) -> None:
        profile = derive_profile(
            trials=self._trials({}),
            first_trial_at=SEEN_AT[0],
            last_trial_at=SEEN_AT[1],
        )
        assert profile.policy_version == CALIBRATION_POLICY_VERSION
        assert profile.first_trial_at == SEEN_AT[0]
        assert profile.last_trial_at == SEEN_AT[1]


class TestStateMachine:
    def test_trial_requires_in_progress_run(self, world: CalibrationWorld) -> None:
        run = world.service.start_run(actor=_actor(), language="en", domain="general")
        world.service.abandon_run(actor=_actor(), run_id=run.run_id)
        with pytest.raises(InvalidCalibration):
            world.service.submit_trial(
                actor=_actor(),
                run_id=run.run_id,
                trial_index=0,
                trial=_trial(run.trial_wpm[0]),
            )

    def test_duplicate_trial_index_is_a_client_error(self, world: CalibrationWorld) -> None:
        run = world.service.start_run(actor=_actor(), language="en", domain="general")
        world.service.submit_trial(
            actor=_actor(),
            run_id=run.run_id,
            trial_index=0,
            trial=_trial(run.trial_wpm[0]),
        )
        with pytest.raises(InvalidCalibration):
            world.service.submit_trial(
                actor=_actor(),
                run_id=run.run_id,
                trial_index=0,
                trial=_trial(run.trial_wpm[0]),
            )

    def test_trial_target_wpm_must_match_the_assigned_speed(self, world: CalibrationWorld) -> None:
        run = world.service.start_run(actor=_actor(), language="en", domain="general")
        with pytest.raises(InvalidCalibration):
            world.service.submit_trial(
                actor=_actor(),
                run_id=run.run_id,
                trial_index=0,
                trial=_trial(999),
            )

    def test_complete_requires_every_trial(self, world: CalibrationWorld) -> None:
        run = world.service.start_run(actor=_actor(), language="en", domain="general")
        world.service.submit_trial(
            actor=_actor(),
            run_id=run.run_id,
            trial_index=0,
            trial=_trial(run.trial_wpm[0]),
        )
        with pytest.raises(InvalidCalibration):
            world.service.complete_run(actor=_actor(), run_id=run.run_id)

    def test_abandoned_run_produces_no_profile(self, world: CalibrationWorld) -> None:
        run = world.service.start_run(actor=_actor(), language="en", domain="general")
        world.service.abandon_run(actor=_actor(), run_id=run.run_id)
        assert world.service.get_profile(actor=_actor(), language="en", domain="general") is None

    def test_starting_a_new_run_supersedes_the_active_one(self, world: CalibrationWorld) -> None:
        first = world.service.start_run(actor=_actor(), language="en", domain="general")
        second = world.service.start_run(actor=_actor(), language="en", domain="general")
        assert first.run_id != second.run_id
        assert world.service.get_run(actor=_actor(), run_id=first.run_id).status == "abandoned"

    def test_completed_run_derives_the_profile(self, world: CalibrationWorld) -> None:
        run = world.service.start_run(actor=_actor(), language="en", domain="general")
        for index, speed in enumerate(run.trial_wpm):
            world.service.submit_trial(
                actor=_actor(),
                run_id=run.run_id,
                trial_index=index,
                trial=_trial(speed, comprehension=70 if speed <= 600 else 40),
                now=SEEN_AT[0],
            )
        profile = world.service.complete_run(actor=_actor(), run_id=run.run_id, now=SEEN_AT[1])
        assert (profile.recommended_low, profile.recommended_high) == (250, 600)
        assert profile.status == "active"
        assert profile.language == "en"
        assert profile.domain == "general"


class TestSkipStalenessReset:
    def test_skip_writes_an_evidence_free_profile(self, world: CalibrationWorld) -> None:
        world.service.skip_profile(actor=_actor(), language="en", domain="general")
        profile = world.service.get_profile(actor=_actor(), language="en", domain="general")
        assert profile is not None
        assert profile.status == "skipped"
        assert profile.trials_count == 0
        assert profile.recommended_low is None

    def test_skipped_profile_is_never_stale(self, world: CalibrationWorld) -> None:
        world.service.skip_profile(actor=_actor(), language="en", domain="general")
        profile = world.service.get_profile(
            actor=_actor(),
            language="en",
            domain="general",
            now=FRESH_AT + timedelta(days=365),
        )
        assert profile is not None
        assert profile.status == "skipped"

    def test_skip_refuses_to_overwrite_an_active_profile(self, world: CalibrationWorld) -> None:
        """R3-skip-overwrites-active-profile (cleanup P1 item 3): skipping is a decline of
        calibration, not a deletion of the user's real one -- reset is the explicit path."""
        world.repository.save_profile(
            CalibrationProfile(
                tenant_id=TENANT,
                user_id=USER,
                language="en",
                domain="general",
                status=ProfileStatus.ACTIVE,
                recommended_low=250,
                recommended_high=600,
                trials_count=2,
                usable_count=2,
                computed_at=SEEN_AT[1],
            )
        )
        with pytest.raises(InvalidCalibration, match="reset it before skipping"):
            world.service.skip_profile(actor=_actor(), language="en", domain="general")
        kept = world.service.get_profile(actor=_actor(), language="en", domain="general")
        assert kept is not None
        assert kept.status == "active"
        assert (kept.recommended_low, kept.recommended_high) == (250, 600)

    def test_reset_removes_profile_and_runs(self, world: CalibrationWorld) -> None:
        run = world.service.start_run(actor=_actor(), language="en", domain="general")
        world.service.submit_trial(
            actor=_actor(),
            run_id=run.run_id,
            trial_index=0,
            trial=_trial(run.trial_wpm[0]),
        )
        world.service.reset_profile(actor=_actor(), language="en", domain="general")
        assert world.service.get_profile(actor=_actor(), language="en", domain="general") is None
        # A deleted run is indistinguishable from a foreign one: the service denies without leaking
        # which (the same posture as ReadingService).
        with pytest.raises(AuthorizationDenied):
            world.service.get_run(actor=_actor(), run_id=run.run_id)

    def test_stale_profile_is_a_recalibration_trigger(self, world: CalibrationWorld) -> None:
        run = world.service.start_run(actor=_actor(), language="en", domain="general")
        for index, speed in enumerate(run.trial_wpm):
            world.service.submit_trial(
                actor=_actor(),
                run_id=run.run_id,
                trial_index=index,
                trial=_trial(speed),
                now=SEEN_AT[0],
            )
        world.service.complete_run(actor=_actor(), run_id=run.run_id, now=SEEN_AT[1])
        fresh = world.service.get_profile(
            actor=_actor(),
            language="en",
            domain="general",
            now=SEEN_AT[1] + timedelta(days=1),
        )
        assert fresh is not None
        assert fresh.status == "active"
        stale = world.service.get_profile(
            actor=_actor(),
            language="en",
            domain="general",
            now=FRESH_AT,
        )
        assert stale is not None
        assert stale.status == "stale"
