"""Control-loop scenarios: replay, concurrent arrival, extreme fuzzing (F8-02, ADR 0044 D1/D3/D6, S7-S9).

Scenario tests over the built loop. Deterministic (seeded). Pinned properties: replay is
byte-identical, concurrent/out-of-order checkpoint arrival is safe, and no extreme signal
crashes the loop or produces an unbounded delta or an increase from stale data.
"""

import random
from datetime import UTC, datetime, timedelta

from app.application.adaptation import AdaptationController, DecisionStore
from app.domain.adaptation import (
    AdaptationMode,
    AdaptationPolicy,
    DecisionAction,
    DecisionInput,
    DecisionRecord,
    DeviceSignal,
    HumanSignal,
    SignalSnapshot,
)

NOW = datetime(2026, 10, 19, 12, 0, 0, tzinfo=UTC)
DAY = timedelta(days=1)
POLICY = AdaptationPolicy()


def run_session(rng: random.Random, steps: int, reader_key: str = "reader-1"):
    """Feed a deterministic fuzzed session; returns the accepted (index, record) history."""
    ctrl = AdaptationController(DecisionStore(), POLICY)
    history: list[tuple[int, DecisionRecord]] = []
    target = 600.0
    for step in range(steps):
        now = NOW + step * DAY
        human = HumanSignal(
            observed_at=now - timedelta(days=rng.uniform(-1.0, 12.0)),
            accuracy=rng.uniform(-0.5, 1.5) if rng.random() < 0.8 else None,
            measured_wpm=rng.uniform(-500.0, 3000.0) if rng.random() < 0.5 else None,
            target_wpm=600.0 if rng.random() < 0.5 else None,
            too_fast_reported=rng.random() < 0.15,
            too_slow_reported=rng.random() < 0.15,
        )
        device = DeviceSignal(
            observed_at=now,
            frame_drop_rate=rng.uniform(-0.2, 1.2) if rng.random() < 0.4 else None,
            retry_rate=rng.uniform(-0.1, 1.1) if rng.random() < 0.3 else None,
        )
        outcome = ctrl.evaluate(
            reader_key,
            step + 1,
            now,
            DecisionInput(mode=AdaptationMode.ADAPTIVE, context="free_reading", current_target_wpm=target),
            SignalSnapshot(human=human, device=device),
        )
        if outcome is not None:
            history.append((outcome.checkpoint_index, outcome.record))
            if outcome.record.action in (DecisionAction.INCREASE, DecisionAction.DECREASE):
                target = outcome.record.new_target_wpm
    return ctrl, history, target


class TestReplay:
    def test_replaying_the_same_inputs_reproduces_identical_records(self) -> None:
        rng = random.Random(7)
        _, first_history, first_target = run_session(rng, 30)
        rng = random.Random(7)  # same seed: the inputs replay identically
        _, second_history, second_target = run_session(rng, 30)
        assert first_history == second_history
        assert first_target == second_target


class TestConcurrentArrival:
    def test_out_of_order_and_duplicate_checkpoints_are_safe_no_ops(self) -> None:
        ctrl = AdaptationController(DecisionStore(), POLICY)
        arrival = [5, 2, 7, 2, 1, 6, 7, 3]  # concurrent, duplicated, out of order
        accepted = 0
        for index in arrival:
            outcome = ctrl.evaluate(
                "reader-1",
                index,
                NOW + index * DAY,
                DecisionInput(mode=AdaptationMode.ADAPTIVE, context="free_reading", current_target_wpm=600.0),
                SignalSnapshot(human=HumanSignal(observed_at=NOW + index * DAY, accuracy=0.9)),
            )
            if outcome is not None:
                accepted += 1
        # Only strictly increasing arrivals evaluate: 5, then 7; everything else is a no-op.
        assert accepted == 2
        assert ctrl.store.last_checkpoint_index("reader-1") == 7
        assert len(ctrl.store.records_for("reader-1")) == accepted


class TestExtremeFuzzing:
    def test_fuzzed_sessions_never_crash_or_unbound_or_increase_on_stale(self) -> None:
        rng = random.Random(1234)
        for session in range(5):
            _ctrl, history, target = run_session(rng, 60, reader_key=f"reader-{session}")
            for _, record in history:
                assert record.action in tuple(DecisionAction)
                assert abs(record.delta_wpm) <= POLICY.max_decrease_wpm
                assert POLICY.min_wpm <= record.new_target_wpm <= POLICY.max_wpm
                assert record.reasons  # every record explains itself
                if record.action is DecisionAction.INCREASE:
                    # An increase can only come from decide() with evidence the guards let through.
                    assert record.reasons != ("stale_signal",)
                    assert record.reasons != ("invalid_signal",)
            assert POLICY.min_wpm <= target <= POLICY.max_wpm


class TestNoIncreaseFromStale:
    def test_stale_accuracy_never_produces_an_increase_anywhere_in_the_session(self) -> None:
        rng = random.Random(99)
        _, history, _ = run_session(rng, 40, reader_key="stale-check")
        increases = [record for _, record in history if record.action is DecisionAction.INCREASE]
        for record in increases:
            # The only path to increase is decide() with evidence the guard let through.
            assert "stale_signal" not in record.reasons
            assert "invalid_signal" not in record.reasons
