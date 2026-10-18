"""The format matrix regression suite (package F4-06, ADR 0026 D5).

One test per supported format (plain text, Markdown, HTML, DOCX, EPUB, text-PDF), each pinning:

- extraction determinism: two independent extraction runs are byte-identical,
- the derived quality state: exact per format, computed from the real pipeline report.

Fixtures are imported from the per-format suites, so the matrix stays hermetic and adds no
fixture farm of its own.

Run with: `PYTHONPATH=apps/api .venv/bin/python -m pytest apps/api/tests/test_format_matrix.py -q`
"""

from __future__ import annotations

import pytest
from app.adapters.docx_extractor import DocxExtractor
from app.adapters.epub_extractor import EpubExtractor
from app.adapters.html_extractor import HtmlExtractor
from app.adapters.markdown_extractor import MarkdownExtractor
from app.adapters.pdf_extractor import PdfExtractor
from app.adapters.txt_extractor import TxtExtractor
from app.domain.quality import QualityState, derive_quality
from test_docx_ingestion import _document_xml, _docx, _paragraph
from test_epub_ingestion import VALID_EPUB
from test_pdf_ingestion import VALID_PDF

MARKDOWN = "# T\u00edtulo\n\nP\u00e1rrafo de prueba con contenido suficiente.\n"
HTML = "<html><body><h1>T\u00edtulo</h1><p>P\u00e1rrafo de prueba con contenido suficiente.</p></body></html>"
PLAIN = "P\u00e1rrafo de prueba con contenido suficiente.\n"
# A DOCX with a footnotes part exercises the unsupported-parts signal: partial, not ok.
DOCX_WITH_FOOTNOTES = _docx(
    _document_xml(_paragraph("P\u00e1rrafo de prueba con contenido suficiente.")),
    extra_entries={"word/footnotes.xml": b"<w:footnotes/>"},
)


def _cases() -> dict[str, tuple[QualityState, object, str]]:
    """Format -> (expected quality state, extractor, payload) — the matrix itself."""
    return {
        "text/plain": (QualityState.OK, TxtExtractor(), PLAIN),
        "text/markdown": (QualityState.OK, MarkdownExtractor(), MARKDOWN),
        "text/html": (QualityState.OK, HtmlExtractor(), HTML),
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document": (
            QualityState.PARTIAL,
            DocxExtractor(),
            DOCX_WITH_FOOTNOTES,
        ),
        "application/epub+zip": (QualityState.OK, EpubExtractor(), VALID_EPUB),
        "application/pdf": (QualityState.OK, PdfExtractor(), VALID_PDF),
    }


@pytest.mark.parametrize("content_type", sorted(_cases()), ids=lambda ct: ct.split("/")[-1])
def test_every_format_extracts_deterministically_with_a_pinned_quality_state(content_type: str) -> None:
    """S6: two runs are byte-identical and the quality state is pinned per format."""
    expected_state, extractor, payload = _cases()[content_type]
    first = extractor.extract(payload, content_type=content_type)
    second = extractor.extract(payload, content_type=content_type)
    assert first.document.to_json_bytes() == second.document.to_json_bytes()
    assert derive_quality(first.report) == (expected_state, derive_quality(first.report)[1])
