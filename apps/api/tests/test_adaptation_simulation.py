"""Simulation harness: noise, missing signals, oscillation, device drift (F8-01, ADR 0043 D4/D7, S7/S8).

Scenario simulations over the built boundary. Deterministic (seeded) - no randomness at
runtime anywhere in the policy. The properties pinned here: the target never leaves its
bounds, movement frequency is cooldown-capped, direction flips cannot outpace the cooldown,
and device drift freezes the target instead of masquerading as reading performance.
"""

import random
from datetime import UTC, datetime, timedelta
from itertools import pairwise

from app.domain.adaptation import (
    AdaptationMode,
    AdaptationPolicy,
    DecisionAction,
    DecisionInput,
    DeviceSignal,
    HumanSignal,
    SignalSnapshot,
    decide,
)

POLICY = AdaptationPolicy()
START = datetime(2026, 10, 1, 12, 0, 0, tzinfo=UTC)
DAY = timedelta(days=1)


def run_simulation(days: int, snapshot_for_day, start_target: float = 600.0):
    """Feed one snapshot per day; apply deltas like F8-02 will, honoring the cooldown bookkeeping."""
    target = start_target
    last_change: datetime | None = None
    history: list[tuple[datetime, object, float]] = []
    for day in range(days):
        now = START + day * DAY
        record = decide(
            POLICY,
            DecisionInput(
                mode=AdaptationMode.ADAPTIVE,
                context="free_reading",
                current_target_wpm=target,
                last_change_at=last_change,
            ),
            snapshot_for_day(day, now),
            now,
        )
        if record.action in (DecisionAction.INCREASE, DecisionAction.DECREASE):
            target = record.new_target_wpm
            last_change = now
        history.append((now, record.action, target))
    return history, target


def human_for_day(day: int, now: datetime, **overrides: object) -> HumanSignal:
    kwargs: dict[str, object] = {"observed_at": now}
    kwargs.update(overrides)
    return HumanSignal(**kwargs)  # type: ignore[arg-type]


class TestMissingSignals:
    def test_prolonged_missing_human_evidence_never_moves_the_target(self) -> None:
        history, target = run_simulation(
            30, lambda day, now: SignalSnapshot(human=None, device=DeviceSignal(observed_at=now))
        )
        assert target == 600.0
        assert all(action is DecisionAction.HOLD for _, action, _ in history)


class TestNoisySignals:
    def test_adversarial_noise_cannot_run_away_or_leave_the_bounds(self) -> None:
        rng = random.Random(42)  # deterministic seed: the simulation is reproducible

        def noisy(day: int, now: datetime) -> SignalSnapshot:
            accuracy = rng.uniform(0.3, 0.99)
            return SignalSnapshot(human=human_for_day(day, now, accuracy=accuracy))

        history, target = run_simulation(30, lambda day, now: noisy(day, now))
        moves = sum(1 for _, action, _ in history if action in (DecisionAction.INCREASE, DecisionAction.DECREASE))
        assert moves <= 30 / POLICY.cooldown_days  # cooldown caps reaction frequency
        assert POLICY.min_wpm <= target <= POLICY.max_wpm
        assert abs(target - 600.0) <= moves * POLICY.max_decrease_wpm  # no unbounded reaction


class TestOscillation:
    def test_alternating_accuracy_cannot_flip_direction_faster_than_the_cooldown(self) -> None:
        changes: list[tuple[datetime, DecisionAction]] = []
        last_direction: DecisionAction | None = None

        def alternating(day: int, now: datetime) -> SignalSnapshot:
            accuracy = 0.9 if day % 2 == 0 else 0.5
            return SignalSnapshot(human=human_for_day(day, now, accuracy=accuracy))

        history, _ = run_simulation(30, lambda day, now: alternating(day, now))
        for now, action, _ in history:
            if action not in (DecisionAction.INCREASE, DecisionAction.DECREASE):
                continue
            if last_direction is not None and action is not last_direction:
                changes.append((now, action))
            last_direction = action
        # Every recorded decision respects the cooldown: gaps between moves are >= cooldown_days.
        move_times = [now for now, action, _ in history if action in (DecisionAction.INCREASE, DecisionAction.DECREASE)]
        for earlier, later in pairwise(move_times):
            assert later - earlier >= timedelta(days=POLICY.cooldown_days)
        # And the direction flips that did happen stayed inside the bound.
        assert len(changes) <= 30 / POLICY.cooldown_days


class TestDeviceDrift:
    def test_drift_freezes_the_target_instead_of_masquerading_as_performance(self) -> None:
        def snapshot(day: int, now: datetime) -> SignalSnapshot:
            accuracy = 0.9  # human evidence keeps saying "faster is fine"
            frame_drop = 0.3 if 10 <= day < 20 else 0.0
            return SignalSnapshot(
                human=human_for_day(day, now, accuracy=accuracy),
                device=DeviceSignal(observed_at=now, frame_drop_rate=frame_drop),
            )

        history, _ = run_simulation(30, lambda day, now: snapshot(day, now))
        drift_slice = history[10:20]
        # The cooldown gate (last change on day 9) fires before the device firewall on days 10-11;
        # from day 12 the firewall suspends. Either way the target must stay frozen.
        assert all(action in (DecisionAction.HOLD, DecisionAction.SUSPEND) for _, action, _ in drift_slice)
        assert all(action is DecisionAction.SUSPEND for _, action, _ in history[12:20])
        drift_targets = {target for _, _, target in drift_slice}
        assert len(drift_targets) == 1  # frozen for the whole drift window
        # After the drift clears, the boundary resumes producing decisions (application decides).
        assert history[20][1] is DecisionAction.INCREASE

    def test_degradation_with_poor_accuracy_never_increases(self) -> None:
        def snapshot(day: int, now: datetime) -> SignalSnapshot:
            accuracy = 0.4
            frame_drop = 0.3 if day >= 5 else 0.0
            return SignalSnapshot(
                human=human_for_day(day, now, accuracy=accuracy),
                device=DeviceSignal(observed_at=now, frame_drop_rate=frame_drop),
            )

        history, _ = run_simulation(20, lambda day, now: snapshot(day, now))
        assert all(action is not DecisionAction.INCREASE for _, action, _ in history)
