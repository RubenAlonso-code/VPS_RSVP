"""explain_decision tests (F8-03, ADR 0045 D1, S1)."""

from datetime import UTC, datetime

from app.domain.adaptation import DecisionAction, DecisionRecord, explain_decision

NOW = datetime(2026, 10, 19, 12, 0, 0, tzinfo=UTC)


def record(
    action: DecisionAction = DecisionAction.INCREASE,
    delta: float = 10.0,
    current: float = 600.0,
    reasons: tuple[str, ...] = ("human_accuracy",),
) -> DecisionRecord:
    return DecisionRecord(
        policy_id="adapt-v1",
        action=action,
        delta_wpm=delta,
        current_target_wpm=current,
        new_target_wpm=current + delta,
        reasons=reasons,
        evidence=(),
        at=NOW,
    )


class TestExplanation:
    def test_increase_explains_what_and_why_and_policy(self) -> None:
        text = explain_decision(record())
        assert "increased by 10 wpm" in text
        assert "600" in text and "610" in text
        assert "reader accuracy is above threshold" in text
        assert "adapt-v1" in text

    def test_decrease_uses_the_absolute_step(self) -> None:
        text = explain_decision(record(DecisionAction.DECREASE, delta=-20.0))
        assert "decreased by 20 wpm" in text
        assert "600" in text and "580" in text

    def test_hold_explains_the_state_without_a_change(self) -> None:
        text = explain_decision(record(DecisionAction.HOLD, delta=0.0, reasons=("cooldown",)))
        assert "held at 600 wpm" in text
        assert "the last change is too recent" in text

    def test_suspend_explains_the_state(self) -> None:
        text = explain_decision(record(DecisionAction.SUSPEND, delta=0.0, reasons=("device_degraded",)))
        assert "suspended" in text
        assert "playback health is degraded" in text

    def test_multiple_reasons_render_in_order(self) -> None:
        text = explain_decision(record(DecisionAction.HOLD, delta=0.0, reasons=("cooldown", "protected_context")))
        assert "the last change is too recent" in text
        assert "this section is protected" in text
        assert text.index("the last change is too recent") < text.index("this section is protected")

    def test_unknown_reasons_render_raw_never_dropped(self) -> None:
        text = explain_decision(record(DecisionAction.HOLD, delta=0.0, reasons=("brand_new_code",)))
        assert "brand_new_code" in text

    def test_identical_records_give_identical_explanations(self) -> None:
        assert explain_decision(record()) == explain_decision(record())
