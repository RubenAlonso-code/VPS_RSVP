"""The scheduler port and the srs-sm2-1 baseline adapter (F7-04, ADR 0042 D4/D5).

The port keeps scheduling replaceable: the state machine never computes intervals itself, and
every decision carries a frozen algorithm snapshot so scheduling history stays auditable. The
SM-2 simplified adapter holds all parameters in one frozen value object - tightening any of
them is a new algorithm version, never a silent edit.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from app.domain.errors import InvalidValue
from app.domain.flashcards import AlgorithmSnapshot, ReviewItem

ALGORITHM_NAME = "srs-sm2-1"
ALGORITHM_VERSION = 1

_GRADES = frozenset({"again", "hard", "good", "easy"})


@dataclass(frozen=True)
class Sm2Params:
    """All SM-2 simplified parameters in one frozen value; changing any is a new version (D5)."""

    initial_ease: float = 2.5
    initial_again_days: float = 1.0
    initial_good_days: float = 6.0
    again_ease_delta: float = -0.2
    hard_ease_delta: float = -0.15
    easy_ease_delta: float = 0.15
    hard_multiplier: float = 1.2
    easy_multiplier: float = 1.3
    min_ease: float = 1.3

    def as_dict(self) -> dict[str, float]:
        return {
            "initial_ease": self.initial_ease,
            "initial_again_days": self.initial_again_days,
            "initial_good_days": self.initial_good_days,
            "again_ease_delta": self.again_ease_delta,
            "hard_ease_delta": self.hard_ease_delta,
            "easy_ease_delta": self.easy_ease_delta,
            "hard_multiplier": self.hard_multiplier,
            "easy_multiplier": self.easy_multiplier,
            "min_ease": self.min_ease,
        }


@dataclass(frozen=True)
class SchedulingResult:
    """One scheduling decision: the numbers to store plus the algorithm identity behind them."""

    ease: float
    interval_days: float
    due_at: datetime
    algorithm: AlgorithmSnapshot


class SchedulerPort(Protocol):
    """Anything that can turn a grade into the next due date; adapters are swappable (D4)."""

    def schedule(self, item: ReviewItem, grade: str, now: datetime) -> SchedulingResult: ...


class Sm2Scheduler:
    """SM-2 simplified (`srs-sm2-1`): again resets, good scales by ease, easy pushes further."""

    def __init__(self, params: Sm2Params | None = None) -> None:
        self._params = params if params is not None else Sm2Params()

    def schedule(self, item: ReviewItem, grade: str, now: datetime) -> SchedulingResult:
        params = self._params
        if grade not in _GRADES:
            raise InvalidValue(f"unknown grade {grade!r}; expected one of {sorted(_GRADES)}")
        prior_ease = item.ease if item.ease is not None else params.initial_ease
        fresh = item.interval_days is None
        base = item.interval_days if item.interval_days is not None else params.initial_good_days
        if grade == "again":
            ease = max(params.min_ease, prior_ease + params.again_ease_delta)
            interval = params.initial_again_days
        elif grade == "hard":
            ease = max(params.min_ease, prior_ease + params.hard_ease_delta)
            interval = base if (fresh or base < params.initial_good_days) else base * params.hard_multiplier
        elif grade == "good":
            ease = prior_ease
            interval = base * ease if not fresh else base
        else:  # easy
            ease = prior_ease + params.easy_ease_delta
            interval = base * ease * params.easy_multiplier
        snapshot = AlgorithmSnapshot(name=ALGORITHM_NAME, version=ALGORITHM_VERSION, params=params.as_dict())
        return SchedulingResult(
            ease=ease,
            interval_days=interval,
            due_at=now + timedelta(days=interval),
            algorithm=snapshot,
        )
