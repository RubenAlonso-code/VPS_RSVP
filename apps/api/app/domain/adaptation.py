"""The adaptation boundary: versioned policy, signals, and decision shapes (F8-01, ADR 0043).

Nothing here applies anything to a playback plan - that is F8-02's job (D9). This module
defines the versioned policy data (D1), the separated human/device signals (D2), and the
decision shapes; `decide` (T3) turns a snapshot into one bounded, reproducible record.
"""

from dataclasses import dataclass, field
from datetime import datetime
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
