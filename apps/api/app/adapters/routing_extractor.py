"""Format routing (package F4-01, ADR 0021).

One `TextExtractor` behind the port, many formats behind it: the router maps the upload's declared
media type to its adapter and refuses anything outside the closed set. The refusal is a domain
error in one place, so no endpoint can invent its own answer for an unknown type.
"""

from __future__ import annotations

from collections.abc import Callable

from app.adapters.html_extractor import HtmlExtractor
from app.adapters.markdown_extractor import MarkdownExtractor
from app.adapters.txt_extractor import TxtExtractor
from app.domain.ingestion import (
    HTML_CONTENT_TYPE,
    MARKDOWN_CONTENT_TYPE,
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
        assert isinstance(result, PipelineResult)
        return result


__all__ = ["DetectedLanguage", "RoutingExtractor"]
