"""Adaptation policy schema and signal tests (F8-01, ADR 0043 D1/D2/D6, S1/S2/S5)."""

import dataclasses
from datetime import UTC, datetime

import pytest
from app.domain.adaptation import (
    AdaptationMode,
    AdaptationPolicy,
    DecisionAction,
    DecisionRecord,
    DeviceSignal,
    HumanSignal,
    SignalSnapshot,
)

OBSERVED = datetime(2026, 10, 19, 12, 0, 0, tzinfo=UTC)


class TestPolicySchema:
    def test_policy_id_is_versioned(self) -> None:
        assert AdaptationPolicy().policy_id == "adapt-v1"

    def test_policy_exposes_all_thresholds_as_named_fields(self) -> None:
        policy = AdaptationPolicy()
        assert policy.max_decrease_wpm == pytest.approx(20.0)
        assert policy.max_increase_wpm == pytest.approx(10.0)
        assert policy.max_decrease_wpm > policy.max_increase_wpm  # conservative asymmetry
        assert policy.min_wpm < policy.max_wpm
        assert policy.cooldown_days > 0
        assert policy.too_fast_window_days > 0
        assert 0.0 < policy.accuracy_threshold < 1.0

    def test_protected_contexts_are_declared_in_the_policy(self) -> None:
        policy = AdaptationPolicy()
        assert {"calibration", "assessment", "training"} <= policy.protected_contexts

    def test_policy_is_frozen(self) -> None:
        policy = AdaptationPolicy()
        with pytest.raises(dataclasses.FrozenInstanceError):
            policy.max_increase_wpm = 50.0  # type: ignore[misc]


class TestSignals:
    def test_human_signal_defaults_to_missing_evidence(self) -> None:
        signal = HumanSignal(observed_at=OBSERVED)
        assert signal.accuracy is None
        assert signal.measured_wpm is None
        assert signal.target_wpm is None
        assert signal.too_fast_reported is False
        assert signal.too_slow_reported is False

    def test_device_signal_defaults_to_missing_health(self) -> None:
        signal = DeviceSignal(observed_at=OBSERVED)
        assert signal.frame_drop_rate is None
        assert signal.median_latency_ms is None
        assert signal.retry_rate is None

    def test_snapshot_allows_missing_signals(self) -> None:
        snapshot = SignalSnapshot()
        assert snapshot.human is None
        assert snapshot.device is None

    def test_snapshot_is_frozen(self) -> None:
        snapshot = SignalSnapshot(human=HumanSignal(observed_at=OBSERVED))
        with pytest.raises(dataclasses.FrozenInstanceError):
            snapshot.human = None  # type: ignore[misc]

    def test_signals_never_merge_into_one_number(self) -> None:
        snapshot = SignalSnapshot(human=HumanSignal(observed_at=OBSERVED), device=DeviceSignal(observed_at=OBSERVED))
        assert type(snapshot.human) is HumanSignal
        assert type(snapshot.device) is DeviceSignal


class TestDecisionShapes:
    def test_decision_actions(self) -> None:
        assert {action.value for action in DecisionAction} == {"hold", "decrease", "increase", "suspend"}

    def test_adaptation_modes(self) -> None:
        assert {mode.value for mode in AdaptationMode} == {"fixed", "adaptive"}

    def test_decision_record_is_frozen_and_cites_the_policy(self) -> None:
        record = DecisionRecord(
            policy_id="adapt-v1",
            action=DecisionAction.HOLD,
            delta_wpm=0.0,
            current_target_wpm=600.0,
            new_target_wpm=600.0,
            reasons=("cooldown",),
            evidence=(),
            at=OBSERVED,
        )
        assert record.policy_id == "adapt-v1"
        with pytest.raises(dataclasses.FrozenInstanceError):
            record.action = DecisionAction.INCREASE  # type: ignore[misc]
