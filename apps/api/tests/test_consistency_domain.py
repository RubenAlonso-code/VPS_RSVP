"""Consistency checker domain (F9-04 S4, ADR 0050 D5).

`classify_references` is a pure function over two mappings: what the database expects (storage key
→ recorded sha256, or None when no checksum is recorded) and what storage actually serves (key →
computed sha256). It reports three defects — missing (referenced, absent), orphan (present,
unreferenced), mismatch (both present, bytes differ from the recorded digest) — deterministically
sorted, so a report is diffable between runs.
"""

from __future__ import annotations

import unittest
from unittest import TestCase

from app.domain.consistency import classify_references

_SHA_A = "a" * 64
_SHA_B = "b" * 64


class ConsistencyClassification(TestCase):
    def test_clean_stack_reports_no_defects(self) -> None:
        report = classify_references(expected={"docs/x": _SHA_A}, present={"docs/x": _SHA_A})
        self.assertEqual((report.missing, report.orphans, report.mismatches), ([], [], []))

    def test_referenced_but_absent_is_missing(self) -> None:
        report = classify_references(expected={"docs/x": _SHA_A, "docs/y": _SHA_B}, present={"docs/y": _SHA_B})
        self.assertEqual(report.missing, ["docs/x"])
        self.assertEqual((report.orphans, report.mismatches), ([], []))

    def test_present_but_unreferenced_is_orphan(self) -> None:
        report = classify_references(expected={}, present={"stray": _SHA_A})
        self.assertEqual(report.orphans, ["stray"])
        self.assertEqual((report.missing, report.mismatches), ([], []))

    def test_present_with_different_digest_is_mismatch(self) -> None:
        report = classify_references(expected={"docs/x": _SHA_A}, present={"docs/x": _SHA_B})
        self.assertEqual(report.mismatches, ["docs/x"])
        self.assertEqual((report.missing, report.orphans), ([], []))

    def test_expected_without_recorded_digest_checks_presence_only(self) -> None:
        # Some references carry no recorded checksum (e.g. exports with a null digest): the key
        # being present in storage is consistency; its content is not verifiable here.
        report = classify_references(expected={"exports/e1": None}, present={"exports/e1": _SHA_A})
        self.assertEqual((report.missing, report.orphans, report.mismatches), ([], [], []))

    def test_defects_are_deterministically_sorted(self) -> None:
        report = classify_references(
            expected={"d/3": _SHA_A, "d/1": _SHA_A, "d/2": _SHA_A},
            present={"o/2": _SHA_A, "o/1": _SHA_A, "d/1": _SHA_B},
        )
        self.assertEqual(report.missing, ["d/2", "d/3"])
        self.assertEqual(report.orphans, ["o/1", "o/2"])
        self.assertEqual(report.mismatches, ["d/1"])


if __name__ == "__main__":
    unittest.main()
