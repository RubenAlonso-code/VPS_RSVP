"""In-process metrics counters (F9-02, ADR 0048 D4).

Process-local counters behind `/api/metricsz`, a sibling of `/api/healthz`. The same allowlist
discipline as the structured log applies: unknown counter names are refused loudly, so a typo in
an instrumentation call is a loud failure, not a silently missing metric. Honest scope: counters
reset on restart and are per-process; a shared metrics store is an operator pending.
"""

from __future__ import annotations

COUNTERS = frozenset(
    {
        "requests_2xx",
        "requests_4xx",
        "requests_5xx",
        "rate_limited_total",
        "auth_success_total",
        "auth_failure_total",
    }
)

STATUS_CLASS_COUNTERS = frozenset({"requests_2xx", "requests_4xx", "requests_5xx"})


class MetricsRegistry:
    """Fixed-vocabulary counters; every instance owns its process's snapshot."""

    def __init__(self) -> None:
        self._counters: dict[str, int] = dict.fromkeys(sorted(COUNTERS), 0)

    def increment(self, name: str) -> None:
        """Consume one unit of `name`; unknown counters raise instead of dropping."""
        if name not in COUNTERS:
            raise ValueError(
                f"metrics counters are allowlisted; refused: {name!r}. "
                "Adding a counter is a contract change — extend COUNTERS deliberately."
            )
        self._counters[name] += 1

    def snapshot(self) -> dict[str, int]:
        """Return a copy of the full counter set, zeros included."""
        return dict(self._counters)
