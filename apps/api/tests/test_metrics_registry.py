"""The metrics registry's allowlist contract (F9-02, ADR 0048 D1/D4).

The same allowlist-first discipline as the structured log, applied to counters: unknown counter
names are refused loudly instead of silently dropped, so a typo in an instrumentation call is a
test failure, not a missing metric.
"""

from __future__ import annotations

import pytest
from app.adapters.observability.metrics import MetricsRegistry


class TestRegistryAllowlist:
    def test_known_counters_increment_and_snapshot(self) -> None:
        registry = MetricsRegistry()
        registry.increment("requests_2xx")
        registry.increment("requests_2xx")
        registry.increment("rate_limited_total")
        snapshot = registry.snapshot()
        # The full fixed vocabulary ships, zeros included — dashboards should not have to guess
        # which counters exist.
        assert len(snapshot) == 6
        assert snapshot["requests_2xx"] == 2
        assert snapshot["rate_limited_total"] == 1
        assert snapshot["requests_4xx"] == 0

    def test_unknown_counters_are_refused_not_dropped(self) -> None:
        registry = MetricsRegistry()
        with pytest.raises(ValueError, match="requests_typo"):
            registry.increment("requests_typo")

    def test_snapshot_is_a_copy(self) -> None:
        registry = MetricsRegistry()
        registry.increment("requests_4xx")
        snapshot = registry.snapshot()
        snapshot["requests_4xx"] = 99
        assert registry.snapshot()["requests_4xx"] == 1
