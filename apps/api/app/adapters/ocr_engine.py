"""The OCR port and its typed failure surface (package F4-05, ADR 0025 D2).

OCR is an additive second pass over PDF pages the F4-04 quality report flagged as candidates. The
port is deliberately narrow: one page image in, recognized text plus the provider's mean confidence
out. Everything else — selection, budgets, merge — lives in the PDF orchestrator, so an engine
replacement (local Tesseract today, a managed adapter later) changes nothing else.

Every failure is typed and counted per page by the orchestrator, never raised past ingestion: the
plan's contract is that OCR is optional and a usable core survives engine failures (ADR 0025 D6).
`OcrPolicyDenied` is the reserved seam for a managed adapter whose consent/policy layer refuses a
transfer; no managed provider ships with VS2.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from app.domain.errors import InvalidValue


@dataclass(frozen=True, slots=True)
class OcrPageResult:
    """One page's recognized text plus the provider's mean confidence in [0.0, 1.0]."""

    text: str
    confidence: float

    def __post_init__(self) -> None:
        if not 0.0 <= self.confidence <= 1.0:
            raise InvalidValue(f"OCR confidence {self.confidence} is outside [0.0, 1.0]")


class OcrEngine(Protocol):
    """One page image in, recognized text plus confidence out."""

    def recognize_page(self, page_image: bytes, language: str) -> OcrPageResult:
        """Recognize one rendered page image; raise one of the typed failures on any problem."""
        ...


class OcrUnavailable(InvalidValue):
    """Base class for OCR failures the orchestrator counts per page and never re-raises."""


class OcrEngineUnavailable(OcrUnavailable):
    """The engine's binary is missing or cannot start (honest degradation, ADR 0025 D3)."""


class OcrTimeout(OcrUnavailable):
    """One page's recognition or rasterization exceeded its wall-clock budget."""


class OcrPolicyDenied(OcrUnavailable):
    """A managed adapter's consent/policy layer refused this recognition (reserved seam)."""


class OcrFailed(OcrUnavailable):
    """The engine ran and failed: non-zero exit, unreadable output."""


@dataclass(frozen=True, slots=True)
class OcrOptions:
    """The OCR pass envelope (ADR 0025 D4 defaults, pinned by tests; changing one is a contract change)."""

    enabled: bool = False
    language: str = "eng"
    page_budget: int = 16
    deadline_seconds: float = 60.0


__all__ = [
    "OcrEngine",
    "OcrEngineUnavailable",
    "OcrFailed",
    "OcrOptions",
    "OcrPageResult",
    "OcrPolicyDenied",
    "OcrTimeout",
    "OcrUnavailable",
]
