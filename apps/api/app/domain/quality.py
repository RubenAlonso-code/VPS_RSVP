"""The derived per-version quality state (package F4-06, ADR 0026 D1).

The pipeline report already carries every raw signal — unsupported container parts, OCR candidate
pages, and the OCR pass accounting. This module turns them into one user-visible state plus a
stable enumerated reason set, so clients can render uncertainty without parsing prose.

`derive_quality` is a pure, total, deterministic function: the same report always yields the same
state. A known content gap (`ocr_failed_pages`) dominates every other signal — a document with
pages the OCR pass could not read is `degraded` no matter what else succeeded.
"""

from __future__ import annotations

from enum import StrEnum
from typing import NamedTuple

from app.domain.pipeline import PipelineReport


class QualityState(StrEnum):
    """The three user-visible quality states (ADR 0026 D1)."""

    OK = "ok"
    PARTIAL = "partial"
    DEGRADED = "degraded"


class DocumentQuality(NamedTuple):
    """One version's quality: the state plus the stable reasons that produced it."""

    state: QualityState
    reasons: tuple[str, ...]


def derive_quality(report: PipelineReport) -> DocumentQuality:
    """Map one extraction report to its user-visible quality (ADR 0026 D1)."""
    if report.ocr_failed_pages:
        return DocumentQuality(QualityState.DEGRADED, ("ocr_pages_failed",))
    # The unresolved signal is exclusive by construction: candidates that were attempted (used)
    # or refused (failed, budget-skipped) carry their own, more specific reason.
    unresolved = set(report.ocr_candidate_pages) - set(report.ocr_used_pages) - set(report.ocr_skipped_pages)
    reasons: list[str] = []
    if unresolved:
        reasons.append("ocr_pages_unresolved")
    if report.ocr_used_pages:
        reasons.append("ocr_pages_synthesized")
    if report.ocr_skipped_pages:
        reasons.append("ocr_pages_skipped")
    if report.unsupported_parts:
        reasons.append("unsupported_parts_present")
    if reasons:
        return DocumentQuality(QualityState.PARTIAL, tuple(reasons))
    return DocumentQuality(QualityState.OK, ())


__all__ = ["DocumentQuality", "QualityState", "derive_quality"]
