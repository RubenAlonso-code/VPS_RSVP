"""Pure report aggregation for the load generator (F9-05 S1, ADR 0051 D2).

Percentiles use the nearest-rank definition (ceil(p/100·n)-th smallest, 1-indexed) so a report is
deterministic: the known-limits doc quotes exactly these numbers from exactly these runs, and two
runs over the same measurements produce the same summary. Nothing here touches the network.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass


def _nearest_rank(sorted_values: Sequence[float], percentile: float) -> float:
    """The ceil(p/100·n)-th smallest value (1-indexed); 0.0 for an empty sample."""
    if not sorted_values:
        return 0.0
    rank = max(1, math.ceil(percentile / 100 * len(sorted_values)))
    return sorted_values[min(rank, len(sorted_values)) - 1]


@dataclass(frozen=True)
class LoadSummary:
    """One scenario's report. Frozen so a quoted number cannot drift after the fact."""

    requests: int
    errors: int
    error_rate: float
    p50_ms: float
    p95_ms: float
    max_ms: float
    duration_seconds: float
    rps: float


def summarize(latencies_ms: Sequence[float], *, errors: int, duration_seconds: float) -> LoadSummary:
    """Aggregate successful request latencies plus the failed-attempt count into a summary.

    `errors` counts failed attempts that produced no latency sample; the error rate is over all
    attempts (successful + failed), which is the number an operator compares against alerts.
    """
    ordered = sorted(latencies_ms)
    attempts = len(ordered) + errors
    error_rate = errors / attempts if attempts else 0.0
    rps = len(ordered) / duration_seconds if duration_seconds > 0 else 0.0
    return LoadSummary(
        requests=len(ordered),
        errors=errors,
        error_rate=error_rate,
        p50_ms=_nearest_rank(ordered, 50),
        p95_ms=_nearest_rank(ordered, 95),
        max_ms=ordered[-1] if ordered else 0.0,
        duration_seconds=duration_seconds,
        rps=rps,
    )
