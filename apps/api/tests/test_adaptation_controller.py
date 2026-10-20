"""AdaptationController tests (F8-02, ADR 0044 D1-D5, S1/S2/S4-S6)."""

from datetime import UTC, datetime, timedelta

import pytest
from app.application.adaptation import AdaptationController, DecisionStore
from app.domain.adaptation import (
    AdaptationMode,
    AdaptationPolicy,
    DecisionAction,
    DecisionInput,
    HumanSignal,
    SignalSnapshot,
)

NOW = datetime(2026, 10, 19, 12, 0, 0, tzinfo=UTC)
DAY = timedelta(days=1)
POLICY = AdaptationPolicy()


def controller(**kwargs: object) -> AdaptationController:
    return AdaptationController(DecisionStore(), POLICY, **kwargs)  # type: ignore[arg-type]


def human(at: datetime = NOW, **overrides: object) -> HumanSignal:
    kwargs: dict[str, object] = {"observed_at": at}
    kwargs.update(overrides)
    return HumanSignal(**kwargs)  # type: ignore[arg-type]


def evaluate(
    ctrl: AdaptationController,
    index: int,
    *,
    at: datetime = NOW,
    mode: AdaptationMode = AdaptationMode.ADAPTIVE,
    context: str = "free_reading",
    target: float = 600.0,
    snapshot: SignalSnapshot | None = None,
):
    return ctrl.evaluate(
        "reader-1",
        index,
        at,
        DecisionInput(mode=mode, context=context, current_target_wpm=target),
        snapshot if snapshot is not None else SignalSnapshot(human=human(accuracy=0.9)),
    )


class TestCheckpointGating:
    def test_first_checkpoint_evaluates(self) -> None:
        outcome = evaluate(controller(), 1)
        assert outcome is not None
        assert outcome.checkpoint_index == 1

    def test_increasing_checkpoints_evaluate(self) -> None:
        ctrl = controller()
        assert evaluate(ctrl, 1) is not None
        assert evaluate(ctrl, 2, at=NOW + DAY) is not None

    def test_duplicate_index_is_ignored(self) -> None:
        ctrl = controller()
        evaluate(ctrl, 1)
        assert evaluate(ctrl, 1) is None

    def test_out_of_order_index_is_ignored(self) -> None:
        ctrl = controller()
        evaluate(ctrl, 5)
        assert evaluate(ctrl, 3) is None

    def test_ignored_checkpoints_do_not_touch_the_store(self) -> None:
        ctrl = controller()
        evaluate(ctrl, 5, at=NOW)
        evaluate(ctrl, 3, at=NOW + DAY)  # ignored
        assert ctrl.store.last_checkpoint_index("reader-1") == 5


class TestStalenessFirewall:
    def test_fresh_signal_increases(self) -> None:
        outcome = evaluate(controller(), 1)
        assert outcome is not None
        assert outcome.record.action is DecisionAction.INCREASE

    def test_stale_signal_holds_and_cannot_increase(self) -> None:
        stale = human(at=NOW - timedelta(days=8))  # older than max_signal_age_days=7
        outcome = evaluate(controller(), 1, snapshot=SignalSnapshot(human=stale))
        assert outcome is not None
        assert outcome.record.action is DecisionAction.HOLD
        assert outcome.record.reasons == ("stale_signal",)

    def test_signal_at_the_age_limit_is_still_fresh(self) -> None:
        edge = human(at=NOW - timedelta(days=7), accuracy=0.9)
        outcome = evaluate(controller(), 1, snapshot=SignalSnapshot(human=edge))
        assert outcome is not None
        assert outcome.record.action is DecisionAction.INCREASE


class TestInvalidSignals:
    @pytest.mark.parametrize("accuracy", [1.5, -0.2])
    def test_out_of_range_accuracy_holds(self, accuracy: float) -> None:
        outcome = evaluate(controller(), 1, snapshot=SignalSnapshot(human=human(accuracy=accuracy)))
        assert outcome is not None
        assert outcome.record.action is DecisionAction.HOLD
        assert outcome.record.reasons == ("invalid_signal",)

    @pytest.mark.parametrize("field_name", ["measured_wpm", "target_wpm"])
    def test_absurd_wpm_holds(self, field_name: str) -> None:
        signal = human(**{field_name: -50.0})
        outcome = evaluate(controller(), 1, snapshot=SignalSnapshot(human=signal))
        assert outcome is not None
        assert outcome.record.reasons == ("invalid_signal",)

    def test_valid_signals_pass_through(self) -> None:
        signal = human(accuracy=0.9, measured_wpm=400.0, target_wpm=600.0)
        outcome = evaluate(controller(), 1, snapshot=SignalSnapshot(human=signal))
        assert outcome is not None
        assert outcome.record.action is DecisionAction.INCREASE


class TestCooldownInjection:
    def test_controller_uses_the_store_last_change_not_the_caller(self) -> None:
        ctrl = controller()
        evaluate(ctrl, 1, at=NOW)  # increase at NOW
        # Three days later the cooldown has elapsed -> the loop may change again.
        outcome = evaluate(ctrl, 2, at=NOW + 3 * DAY)
        assert outcome is not None
        assert outcome.record.action is DecisionAction.INCREASE

    def test_cooldown_still_gates_after_a_change(self) -> None:
        ctrl = controller()
        evaluate(ctrl, 1, at=NOW)  # increase
        outcome = evaluate(ctrl, 2, at=NOW + DAY)  # within cooldown
        assert outcome is not None
        assert outcome.record.action is DecisionAction.HOLD
        assert outcome.record.reasons == ("cooldown",)


class TestControlGate:
    def test_non_control_reader_applies(self) -> None:
        outcome = evaluate(controller(), 1)
        assert outcome is not None
        assert outcome.applies is True

    def test_control_reader_never_applies(self) -> None:
        ctrl = controller(control_readers={"reader-1"})
        outcome = evaluate(ctrl, 1)
        assert outcome is not None
        assert outcome.applies is False
        assert outcome.record.action is DecisionAction.INCREASE  # computed anyway
        assert len(ctrl.store.records_for("reader-1")) == 1  # and logged


class TestFixedModeRefusal:
    def test_fixed_mode_yields_a_hold_record_through_the_loop(self) -> None:
        outcome = evaluate(controller(), 1, mode=AdaptationMode.FIXED)
        assert outcome is not None
        assert outcome.record.reasons == ("adaptation_disabled",)
        assert outcome.applies is False  # a hold never applies
