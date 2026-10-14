"""The TXT extractor: the first format adapter behind the `TextExtractor` port (F2-03).

Deliberately thin: for plain text, paragraph structure *is* what the F2-02 pipeline infers from the
text itself, so the adapter is the pipeline. Its job is to make that fact explicit at the
composition boundary — future format adapters (Markdown, PDF) implement the same port with their own
structure rules and feed the same normalization/tokenization stage, so no format ever special-cases
the shared pipeline.
"""

from __future__ import annotations

from app.domain.pipeline import PipelineConfig, PipelineResult, build_document_from_text


class TxtExtractor:
    """Plain-text extraction: decoded text in, validated canonical document out."""

    def __init__(self, config: PipelineConfig | None = None) -> None:
        self._config = config if config is not None else PipelineConfig()

    def extract(self, text: str, content_type: str = "text/plain") -> PipelineResult:
        """Turn decoded plain text into a validated canonical document plus its pipeline report.

        The plain-text path ignores the declared type (the gate upstream already routed it here).
        """
        return build_document_from_text(text, self._config)
