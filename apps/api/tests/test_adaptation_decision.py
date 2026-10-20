"""Decision unit vectors for the adaptation boundary (F8-01, ADR 0043 D3-D7, S3-S7)."""

from datetime import UTC, datetime, timedelta

import pytest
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

NOW = datetime(2026, 10, 19, 12, 0, 0, tzinfo=UTC)
POLICY = AdaptationPolicy()


def human(**overrides: object) -> HumanSignal:
    kwargs: dict[str, object] = {"observed_at": NOW}
    kwargs.update(overrides)
    return HumanSignal(**kwargs)  # type: ignore[arg-type]


def device(**overrides: object) -> DeviceSignal:
    kwargs: dict[str, object] = {"observed_at": NOW}
    kwargs.update(overrides)
    return DeviceSignal(**kwargs)  # type: ignore[arg-type]


def decide_now(
    *,
    mode: AdaptationMode = AdaptationMode.ADAPTIVE,
    context: str = "free_reading",
    target: float = 600.0,
    last_change: datetime | None = None,
    snapshot: SignalSnapshot | None = None,
    policy: AdaptationPolicy = POLICY,
    now: datetime = NOW,
):
    return decide(
        policy,
        DecisionInput(mode=mode, context=context, current_target_wpm=target, last_change_at=last_change),
        snapshot if snapshot is not None else SignalSnapshot(human=human(accuracy=0.9)),
        now,
    )


class TestModeAndContextGates:
    def test_fixed_mode_refuses_with_adaptation_disabled(self) -> None:
        record = decide_now(mode=AdaptationMode.FIXED)
        assert record.action is DecisionAction.HOLD
        assert record.delta_wpm == 0.0
        assert record.reasons == ("adaptation_disabled",)

    def test_protected_context_never_adapts(self) -> None:
        for context in ("calibration", "assessment", "training"):
            record = decide_now(context=context)
            assert record.action is DecisionAction.HOLD
            assert record.reasons == ("protected_context",)

    def test_cooldown_holds_before_the_window_elapses(self) -> None:
        record = decide_now(last_change=NOW - timedelta(days=1))
        assert record.action is DecisionAction.HOLD
        assert record.reasons == ("cooldown",)

    def test_cooldown_expired_allows_the_decision(self) -> None:
        record = decide_now(last_change=NOW - timedelta(days=4))
        assert record.action is DecisionAction.INCREASE


class TestEvidenceRules:
    def test_missing_human_evidence_holds(self) -> None:
        record = decide_now(snapshot=SignalSnapshot())
        assert record.action is DecisionAction.HOLD
        assert record.reasons == ("missing_human_evidence",)

    def test_human_without_actionable_evidence_holds(self) -> None:
        record = decide_now(snapshot=SignalSnapshot(human=human()))
        assert record.action is DecisionAction.HOLD
        assert record.reasons == ("insufficient_evidence",)

    def test_recent_too_fast_report_caps_at_hold_despite_good_accuracy(self) -> None:
        snapshot = SignalSnapshot(human=human(accuracy=0.95, too_fast_reported=True))
        record = decide_now(snapshot=snapshot)
        assert record.action is DecisionAction.HOLD
        assert record.reasons == ("too_fast_recent",)

    def test_old_too_fast_report_no_longer_caps(self) -> None:
        snapshot = SignalSnapshot(
            human=human(accuracy=0.95, too_fast_reported=True, observed_at=NOW - timedelta(days=5))
        )
        record = decide_now(snapshot=snapshot)
        assert record.action is DecisionAction.INCREASE

    def test_low_accuracy_decreases_by_the_bounded_step(self) -> None:
        record = decide_now(snapshot=SignalSnapshot(human=human(accuracy=0.5)))
        assert record.action is DecisionAction.DECREASE
        assert record.delta_wpm == pytest.approx(-POLICY.max_decrease_wpm)
        assert record.new_target_wpm == pytest.approx(580.0)

    def test_too_slow_report_decreases(self) -> None:
        record = decide_now(snapshot=SignalSnapshot(human=human(too_slow_reported=True)))
        assert record.action is DecisionAction.DECREASE
        assert record.reasons == ("too_slow_reported",)

    def test_good_accuracy_increases_by_the_bounded_step(self) -> None:
        record = decide_now()
        assert record.action is DecisionAction.INCREASE
        assert record.delta_wpm == pytest.approx(POLICY.max_increase_wpm)
        assert record.reasons == ("human_accuracy",)


class TestBoundsAndFirewall:
    def test_increase_clamps_at_the_ceiling(self) -> None:
        record = decide_now(target=895.0)
        assert record.new_target_wpm == pytest.approx(POLICY.max_wpm)
        assert record.delta_wpm == pytest.approx(5.0)

    def test_decrease_clamps_at_the_floor(self) -> None:
        record = decide_now(target=160.0, snapshot=SignalSnapshot(human=human(accuracy=0.5)))
        assert record.new_target_wpm == pytest.approx(POLICY.min_wpm)
        assert record.delta_wpm == pytest.approx(-10.0)

    def test_degraded_device_suspends_even_with_great_human_evidence(self) -> None:
        snapshot = SignalSnapshot(
            human=human(accuracy=0.95),
            device=device(frame_drop_rate=0.2),
        )
        record = decide_now(snapshot=snapshot)
        assert record.action is DecisionAction.SUSPEND
        assert record.reasons == ("device_degraded",)

    def test_high_retry_rate_is_degradation_too(self) -> None:
        snapshot = SignalSnapshot(human=human(accuracy=0.95), device=device(retry_rate=0.5))
        assert decide_now(snapshot=snapshot).action is DecisionAction.SUSPEND

    def test_healthy_device_never_blocks_a_human_decision(self) -> None:
        snapshot = SignalSnapshot(human=human(accuracy=0.95), device=device(frame_drop_rate=0.0, retry_rate=0.0))
        assert decide_now(snapshot=snapshot).action is DecisionAction.INCREASE


class TestReproducibility:
    def test_same_inputs_produce_identical_records(self) -> None:
        first = decide_now(last_change=NOW - timedelta(days=4))
        second = decide_now(last_change=NOW - timedelta(days=4))
        assert first == second
        assert first.policy_id == POLICY.policy_id
        assert first.at == NOW
