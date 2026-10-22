"""Load report aggregation (F9-05 S1, ADR 0051 D2).

`summarize` is the pure core of the load generator's report: latencies in, percentiles out.
Percentiles use the nearest-rank definition (ceil(p/100·n)-th smallest, 1-indexed), so a report is
deterministic and reproducible — the known-limits doc quotes exactly these numbers from exactly
these runs.
"""

from __future__ import annotations

import sys
import unittest
from dataclasses import FrozenInstanceError
from pathlib import Path
from unittest import TestCase

_REPO_ROOT = str(Path(__file__).resolve().parents[3])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from infra.loadgen.report import LoadSummary, summarize  # noqa: E402  (sys.path bootstrap above)


class Summarize(TestCase):
    def test_empty_run_is_all_zeros(self) -> None:
        summary = summarize([], errors=0, duration_seconds=10.0)
        self.assertEqual(
            (summary.requests, summary.errors, summary.error_rate, summary.p50_ms, summary.p95_ms, summary.max_ms),
            (0, 0, 0.0, 0.0, 0.0, 0.0),
        )

    def test_percentiles_use_nearest_rank(self) -> None:
        latencies = [10.0, 20.0, 30.0, 40.0, 100.0, 200.0, 300.0, 400.0, 1000.0, 2000.0]
        summary = summarize(latencies, errors=0, duration_seconds=10.0)
        # n=10: p50 -> 5th smallest (100.0); p95 -> ceil(9.5)=10th (2000.0); max 2000.0.
        self.assertEqual(summary.p50_ms, 100.0)
        self.assertEqual(summary.p95_ms, 2000.0)
        self.assertEqual(summary.max_ms, 2000.0)
        self.assertEqual(summary.requests, 10)

    def test_error_rate_is_requests_that_failed_over_all_attempts(self) -> None:
        summary = summarize([5.0, 6.0, 7.0], errors=1, duration_seconds=2.0)
        self.assertEqual(summary.error_rate, 0.25)  # 1 error / (3 ok + 1 failed)

    def test_rps_is_requests_over_wall_clock(self) -> None:
        summary = summarize([5.0] * 20, errors=0, duration_seconds=4.0)
        self.assertEqual(summary.rps, 5.0)

    def test_summary_is_a_frozen_value(self) -> None:
        summary = summarize([1.0], errors=0, duration_seconds=1.0)
        self.assertIsInstance(summary, LoadSummary)
        with self.assertRaises(FrozenInstanceError):
            summary.p50_ms = 99.0  # type: ignore[misc]


if __name__ == "__main__":
    unittest.main()
