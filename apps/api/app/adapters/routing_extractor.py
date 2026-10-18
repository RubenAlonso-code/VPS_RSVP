"""Format routing (package F4-01, ADR 0021).

One `TextExtractor` behind the port, many formats behind it: the router maps the upload's declared
media type to its adapter and refuses anything outside the closed set. The refusal is a domain
error in one place, so no endpoint can invent its own answer for an unknown type.
"""

from __future__ import annotations

from collections.abc import Callable

from app.adapters.archive_safety import ArchiveLimits
from app.adapters.docx_extractor import DocxExtractor
from app.adapters.epub_extractor import EpubExtractor
from app.adapters.html_extractor import HtmlExtractor
from app.adapters.markdown_extractor import MarkdownExtractor
from app.adapters.ocr_engine import OcrEngine, OcrOptions
from app.adapters.pdf_extractor import PdfExtractor, PdfLimits
from app.adapters.txt_extractor import TxtExtractor
from app.domain.errors import InvalidValue
from app.domain.ingestion import (
    BINARY_INGESTIBLE_CONTENT_TYPES,
    DOCX_CONTENT_TYPE,
    EPUB_CONTENT_TYPE,
    HTML_CONTENT_TYPE,
    MARKDOWN_CONTENT_TYPE,
    PDF_CONTENT_TYPE,
    TXT_CONTENT_TYPE,
    assert_ingestible_content_type,
)
from app.domain.pipeline import PipelineConfig, PipelineResult
from app.domain.tokenization import DetectedLanguage

_ExtractorFactory = Callable[[], object]


class RoutingExtractor:
    """Dispatch extraction by the declared media type (ADR 0021, scope decision 1)."""

    def __init__(self, config: PipelineConfig | None = None) -> None:
        self._config = config
        # Adapters are built lazily so the router costs nothing when a format never arrives.
        self._routes: dict[str, Callable[[], object]] = {
            TXT_CONTENT_TYPE: lambda: TxtExtractor(self._config),
            MARKDOWN_CONTENT_TYPE: lambda: MarkdownExtractor(self._config),
            HTML_CONTENT_TYPE: lambda: HtmlExtractor(self._config),
        }
        self._instances: dict[str, object] = {}

    def extract(self, text: str, content_type: str = TXT_CONTENT_TYPE) -> PipelineResult:
        """Extract one document with the adapter the declared content type selects."""
        normalized = assert_ingestible_content_type(content_type)
        extractor = self._instances.get(normalized)
        if extractor is None:
            extractor = self._routes[normalized]()
            self._instances[normalized] = extractor
        result = extractor.extract(text, content_type=normalized)  # type: ignore[attr-defined]
        if not isinstance(result, PipelineResult):
            # An explicit check, not an assert: production asserts vanish under python -O
            # (cleanup P1 item 10).
            raise InvalidValue(f"the {normalized!r} extractor did not produce a pipeline result")
        return result


class BinaryRoutingExtractor:
    """Dispatch extraction over container bytes by the declared media type (ADR 0022 D2).

    The binary twin of `RoutingExtractor`: the service hands it integrity-verified bytes and the
    declared media type, and it routes to the one adapter that format owns, refusing anything
    outside the closed binary set in one place.
    """

    def __init__(
        self,
        config: PipelineConfig | None = None,
        limits: ArchiveLimits | None = None,
        pdf_limits: PdfLimits | None = None,
        ocr_engine: OcrEngine | None = None,
        ocr_options: OcrOptions | None = None,
    ) -> None:
        self._config = config
        self._limits = limits
        self._pdf_limits = pdf_limits
        self._ocr_engine = ocr_engine
        self._ocr_options = ocr_options
        self._routes: dict[str, Callable[[], object]] = {
            DOCX_CONTENT_TYPE: lambda: DocxExtractor(self._config, self._limits),
            EPUB_CONTENT_TYPE: lambda: EpubExtractor(self._config, self._limits),
            PDF_CONTENT_TYPE: lambda: PdfExtractor(
                self._config,
                self._pdf_limits,
                ocr_engine=self._ocr_engine,
                ocr_options=self._ocr_options,
            ),
        }
        self._instances: dict[str, object] = {}

    def extract(self, data: bytes, content_type: str) -> PipelineResult:
        """Extract one container with the adapter the declared content type selects."""
        normalized = content_type.split(";", 1)[0].strip().lower()
        if normalized not in BINARY_INGESTIBLE_CONTENT_TYPES:
            accepted = ", ".join(BINARY_INGESTIBLE_CONTENT_TYPES)
            raise InvalidValue(f"content type {content_type!r} is not a binary-ingestible type; accepted: {accepted}")
        extractor = self._instances.get(normalized)
        if extractor is None:
            extractor = self._routes[normalized]()
            self._instances[normalized] = extractor
        result = extractor.extract(data, content_type=normalized)  # type: ignore[attr-defined]
        if not isinstance(result, PipelineResult):
            raise InvalidValue(f"the {normalized!r} extractor did not produce a pipeline result")
        return result


__all__ = ["BinaryRoutingExtractor", "DetectedLanguage", "RoutingExtractor"]
