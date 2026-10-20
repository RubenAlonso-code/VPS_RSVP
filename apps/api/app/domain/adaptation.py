"""The adaptation boundary: versioned policy, signals, and decision shapes (F8-01, ADR 0043).

Nothing here applies anything to a playback plan - that is F8-02's job (D9). This module
defines the versioned policy data (D1), the separated human/device signals (D2), and the
decision shapes; `decide` (T3) turns a snapshot into one bounded, reproducible record.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum


class AdaptationMode(StrEnum):
    FIXED = "fixed"
    ADAPTIVE = "adaptive"


class DecisionAction(StrEnum):
    HOLD = "hold"
    DECREASE = "decrease"
    INCREASE = "increase"
    SUSPEND = "suspend"


@dataclass(frozen=True)
class AdaptationPolicy:
    """Every threshold of the boundary as versioned named data; edits are new versions (D1)."""

    policy_id: str = "adapt-v1"
    max_decrease_wpm: float = 20.0
    max_increase_wpm: float = 10.0
    min_wpm: float = 150.0
    max_wpm: float = 900.0
    cooldown_days: float = 3.0
    accuracy_threshold: float = 0.7
    too_fast_window_days: float = 2.0
    frame_drop_threshold: float = 0.05
    retry_rate_threshold: float = 0.1
    protected_contexts: frozenset[str] = field(
        default_factory=lambda: frozenset({"calibration", "assessment", "training"})
    )


@dataclass(frozen=True)
class HumanSignal:
    """Reader performance evidence; every field may be missing (D2)."""

    observed_at: datetime
    accuracy: float | None = None
    measured_wpm: float | None = None
    target_wpm: float | None = None
    too_fast_reported: bool = False
    too_slow_reported: bool = False


@dataclass(frozen=True)
class DeviceSignal:
    """Playback health evidence; never merged with human signals (D2/D7)."""

    observed_at: datetime
    frame_drop_rate: float | None = None
    median_latency_ms: float | None = None
    retry_rate: float | None = None


@dataclass(frozen=True)
class SignalSnapshot:
    """One observation point: any signal may be absent (D2)."""

    human: HumanSignal | None = None
    device: DeviceSignal | None = None


@dataclass(frozen=True)
class DecisionInput:
    """The reader-side state a decision needs besides the signals (D3/D6)."""

    mode: AdaptationMode
    context: str
    current_target_wpm: float
    last_change_at: datetime | None = None


@dataclass(frozen=True)
class DecisionRecord:
    """One reproducible boundary decision: action, bounded delta, reasons, evidence (D3)."""

    policy_id: str
    action: DecisionAction
    delta_wpm: float
    current_target_wpm: float
    new_target_wpm: float
    reasons: tuple[str, ...]
    evidence: tuple[str, ...]
    at: datetime


def _clamp(policy: AdaptationPolicy, target: float) -> float:
    return min(policy.max_wpm, max(policy.min_wpm, target))


_REASON_COPY: dict[str, str] = {
    "adaptation_disabled": "adaptive mode is off",
    "protected_context": "this section is protected",
    "cooldown": "the last change is too recent",
    "device_degraded": "playback health is degraded",
    "missing_human_evidence": "no reader evidence yet",
    "insufficient_evidence": "not enough evidence to adapt",
    "too_fast_recent": "a recent too-fast report caps changes",
    "stale_signal": "the evidence is too old",
    "invalid_signal": "the evidence is out of range",
    "low_accuracy": "comprehension accuracy is below threshold",
    "too_slow_reported": "the reader reported it too slow",
    "human_accuracy": "reader accuracy is above threshold",
}


def explain_decision(record: DecisionRecord) -> str:
    """Render one deterministic reader-facing explanation from the record alone (ADR 0045 D1).

    What changed (action, signed step, from → to), why (fixed copy per reason code, unknown
    codes rendered raw, never dropped), and the policy version. Same record, same text.
    """
    step = f"{abs(record.delta_wpm):g}"
    span = f"{record.current_target_wpm:g} → {record.new_target_wpm:g}"
    if record.action is DecisionAction.INCREASE:
        what = f"Pacing target increased by {step} wpm ({span})."
    elif record.action is DecisionAction.DECREASE:
        what = f"Pacing target decreased by {step} wpm ({span})."
    elif record.action is DecisionAction.HOLD:
        what = f"Pacing target held at {record.current_target_wpm:g} wpm."
    else:
        what = "Adaptation suspended."
    reasons = "; ".join(_REASON_COPY.get(reason, reason) for reason in record.reasons)
    return f"{what} Reason: {reasons}. Policy {record.policy_id}."


def decide(
    policy: AdaptationPolicy,
    decision_input: DecisionInput,
    snapshot: SignalSnapshot,
    now: datetime,
) -> DecisionRecord:
    """Map signals to one bounded, reproducible decision (D3-D7); never applies anything (D9).

    Gate order is part of the contract: mode, protected context, cooldown, device firewall,
    human evidence. Every path returns a bounded delta or a hold/suspend.
    """

    def record(
        action: DecisionAction, delta: float, reasons: tuple[str, ...], evidence: tuple[str, ...]
    ) -> DecisionRecord:
        clamped = _clamp(policy, decision_input.current_target_wpm + delta)
        return DecisionRecord(
            policy_id=policy.policy_id,
            action=action,
            delta_wpm=clamped - decision_input.current_target_wpm,
            current_target_wpm=decision_input.current_target_wpm,
            new_target_wpm=clamped,
            reasons=reasons,
            evidence=evidence,
            at=now,
        )

    if decision_input.mode is not AdaptationMode.ADAPTIVE:
        return record(DecisionAction.HOLD, 0.0, ("adaptation_disabled",), ())
    if decision_input.context in policy.protected_contexts:
        return record(DecisionAction.HOLD, 0.0, ("protected_context",), ())
    if decision_input.last_change_at is not None and now - decision_input.last_change_at < timedelta(
        days=policy.cooldown_days
    ):
        return record(DecisionAction.HOLD, 0.0, ("cooldown",), ())

    device = snapshot.device
    if device is not None and (
        (device.frame_drop_rate is not None and device.frame_drop_rate >= policy.frame_drop_threshold)
        or (device.retry_rate is not None and device.retry_rate >= policy.retry_rate_threshold)
    ):
        return record(DecisionAction.SUSPEND, 0.0, ("device_degraded",), ("device",))

    human = snapshot.human
    if human is None:
        return record(DecisionAction.HOLD, 0.0, ("missing_human_evidence",), ())

    if human.too_fast_reported and now - human.observed_at <= timedelta(days=policy.too_fast_window_days):
        return record(DecisionAction.HOLD, 0.0, ("too_fast_recent",), ("human",))

    evidence: tuple[str, ...] = ("human",)
    if human.accuracy is not None:
        if human.accuracy < policy.accuracy_threshold:
            delta = -policy.max_decrease_wpm
            return record(DecisionAction.DECREASE, delta, ("low_accuracy",), evidence)
        delta = policy.max_increase_wpm
        return record(DecisionAction.INCREASE, delta, ("human_accuracy",), evidence)
    if human.too_slow_reported:
        return record(DecisionAction.DECREASE, -policy.max_decrease_wpm, ("too_slow_reported",), evidence)
    return record(DecisionAction.HOLD, 0.0, ("insufficient_evidence",), evidence)
