"""Text-PDF extraction with source bounding boxes (package F4-04, ADR 0024).

The tests pin:

- the PDF media type joining the closed binary set and the ADR 0022 binary path (dedup, no
  decode ladder),
- node-level bounding-box evidence: every PDF node carries `source_bbox` with a 1-based page and
  coordinates inside the page box, additively, without breaking older documents,
- the text-layer tiling discipline (single-byte newline separators) and determinism,
- the visible-heuristic heading rule (dominant font size >= 1.15x the document median),
- furniture detection (verbatim repeated top lines are skipped, never guessed away as content),
- the quality report: `page_count` and `ocr_candidate_pages` (pages with no extractable text),
- honest rejections: encrypted PDFs, not-a-PDF bytes, and the page cap.

Fixtures are hand-built minimal PDFs (raw syntax with a valid xref) so the suite stays hermetic
and deterministic — no fixture files, no second PDF library.

Run with: `PYTHONPATH=apps/api .venv/bin/python -m pytest apps/api/tests/test_pdf_ingestion.py -q`
"""

from __future__ import annotations

from itertools import pairwise

import pytest
from app.adapters.pdf_extractor import PdfExtractor, PdfLimits
from app.adapters.routing_extractor import BinaryRoutingExtractor
from app.domain.canonical import CanonicalDocument, SourceBbox
from app.domain.errors import InvalidValue
from app.domain.ingestion import (
    DOCX_CONTENT_TYPE,
    HTML_CONTENT_TYPE,
    MARKDOWN_CONTENT_TYPE,
    PDF_CONTENT_TYPE,
    TXT_CONTENT_TYPE,
    assert_ingestible_content_type,
    is_binary_content_type,
)
from test_ingestion import DOCUMENT, TENANT, IngestionWorld, _actor

HEADING_TEXT = "Informe de pruebas"
BODY_TEXT = "Primer pARRAFO con contenido suficiente para tokenizar."
PAGE_TWO_TEXT = "Segundo pARRAFO en la siguiente pAgina."
FURNITURE_TEXT = "Mi Libro"

PAGE_WIDTH = 612.0
PAGE_HEIGHT = 792.0


def _content_stream(lines: list[tuple[str, float]]) -> bytes:
    """One text operation per line, drawn top-down at a fixed left margin."""
    parts: list[str] = []
    y = 720.0
    for text, size in lines:
        escaped = text.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
        parts.append(f"BT /F1 {size} Tf 72 {y} Td ({escaped}) Tj ET")
        y -= size + 8.0
    return "\n".join(parts).encode()


def _pdf(pages: list[list[tuple[str, float]]], *, encrypt: bool = False) -> bytes:
    """A minimal valid PDF: catalog, pages, one Helvetica font, one content stream per page."""
    objects: dict[int, bytes] = {}
    count = len(pages)
    kids = " ".join(f"{5 + 2 * index} 0 R" for index in range(count))
    objects[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objects[2] = f"<< /Type /Pages /Kids [{kids}] /Count {count} >>".encode()
    objects[3] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    for index, lines in enumerate(pages):
        content = _content_stream(lines)
        objects[4 + 2 * index] = f"<< /Length {len(content)} >>\nstream\n".encode() + content + b"\nendstream"
        objects[5 + 2 * index] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PAGE_WIDTH} {PAGE_HEIGHT}] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {4 + 2 * index} 0 R >>"
        ).encode()
    trailer_extra = ""
    if encrypt:
        # A structural encryption dictionary with bogus keys: pdfminer refuses it honestly.
        objects[100] = (
            b"<< /Filter /Standard /V 1 /R 2 /O <0123456789ABCDEF0123456789ABCDEF01234567> "
            b"/U <0123456789ABCDEF0123456789ABCDEF> /P -1 >>"
        )
        trailer_extra = " /Encrypt 100 0 R /ID [<0123456789ABCDEF> <0123456789ABCDEF>]"
    out = bytearray(b"%PDF-1.4\n")
    offsets: dict[int, int] = {}
    for number in sorted(objects):
        offsets[number] = len(out)
        out += f"{number} 0 obj\n".encode() + objects[number] + b"\nendobj\n"
    xref_pos = len(out)
    max_number = max(objects)
    out += f"xref\n0 {max_number + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for number in sorted(objects):
        out += f"{offsets[number]:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {max_number + 1} /Root 1 0 R{trailer_extra} >>\nstartxref\n{xref_pos}\n%%EOF\n".encode()
    return bytes(out)


VALID_PDF = _pdf(
    [
        [(HEADING_TEXT, 18.0), (BODY_TEXT, 11.0)],
        [(PAGE_TWO_TEXT, 11.0)],
    ]
)
FURNITURE_PDF = _pdf(
    [
        [(FURNITURE_TEXT, 14.0), ("Primera pAgina con texto.", 11.0)],
        [(FURNITURE_TEXT, 14.0), ("Segunda pAgina con texto.", 11.0)],
        [(FURNITURE_TEXT, 14.0), ("Tercera pAgina con texto.", 11.0)],
    ]
)
EMPTY_PAGE_PDF = _pdf(
    [
        [(BODY_TEXT, 11.0)],
        [],  # no text operations at all: an image-only page in the wild
    ]
)
ENCRYPTED_PDF = _pdf([[(BODY_TEXT, 11.0)]], encrypt=True)


# --------------------------------------------------------------------------- gate + rejections


def test_pdf_joins_the_closed_binary_set() -> None:
    """The PDF media type is binary-ingestible; the other formats stay as they were."""
    assert assert_ingestible_content_type(PDF_CONTENT_TYPE) == PDF_CONTENT_TYPE
    assert is_binary_content_type(PDF_CONTENT_TYPE) is True
    assert is_binary_content_type(DOCX_CONTENT_TYPE) is True
    assert is_binary_content_type(TXT_CONTENT_TYPE) is False
    assert is_binary_content_type(MARKDOWN_CONTENT_TYPE) is False
    assert is_binary_content_type(HTML_CONTENT_TYPE) is False


def test_encrypted_pdf_is_rejected_honestly() -> None:
    """An encryption dictionary we cannot satisfy is a rejection, never a silent partial read."""
    with pytest.raises(InvalidValue, match="encrypt"):
        PdfExtractor().extract(ENCRYPTED_PDF)


def test_not_a_pdf_is_rejected() -> None:
    with pytest.raises(InvalidValue):
        PdfExtractor().extract(b"this is not a pdf at all")


def test_page_cap_is_enforced() -> None:
    """A container above the page cap is refused before any node is built."""
    with pytest.raises(InvalidValue, match="pages"):
        PdfExtractor(limits=PdfLimits(max_pages=1)).extract(VALID_PDF)


def test_deadline_trips_even_for_a_single_page() -> None:
    """Decision for finding 8 (round 3): the extraction deadline's enforcement granularity is
    the page — pdfminer parses a page atomically, so within-page interruption is not available.
    The per-page boundary check is the contract: an expired deadline refuses the archive."""
    with pytest.raises(InvalidValue, match="deadline"):
        PdfExtractor(limits=PdfLimits(deadline_seconds=0.0)).extract(VALID_PDF)


def test_total_chars_cap_is_enforced() -> None:
    """A container whose extracted characters exceed the cap is refused (finding 7, round 3)."""
    with pytest.raises(InvalidValue, match="extracted characters exceed the cap"):
        PdfExtractor(limits=PdfLimits(max_total_chars=50)).extract(VALID_PDF)


def test_char_cap_counts_block_text_not_layer_separators() -> None:
    """Decision for finding 12 (round 3): the cap bounds the sum of block texts; the newline
    separators the extractor appends between layer blocks are layout scaffolding, not content,
    so they are not counted. A cap exactly equal to the block-text total must be accepted — it
    would be refused if separators were part of the accounting."""
    document = PdfExtractor().extract(VALID_PDF).document
    total = sum(len(node.original_text) for node in document.nodes)
    assert total > 0
    assert PdfExtractor(limits=PdfLimits(max_total_chars=total)).extract(VALID_PDF).document is not None


def test_furniture_only_pages_are_ocr_candidates() -> None:
    """Decision for finding 13 (round 3): furniture is a text-layer classification; a page whose
    native text is entirely furniture keeps OCR candidacy — the raster page behind it may hold
    real content, and the OCR pass bounds the cost (budget, deadline, skip accounting)."""
    furniture_pdf = _pdf(
        [
            [(FURNITURE_TEXT, 11.0)],
            [(FURNITURE_TEXT, 11.0)],
        ]
    )
    result = PdfExtractor().extract(furniture_pdf)
    assert result.document.nodes == ()
    assert result.report.ocr_candidate_pages == (1, 2)


def test_binary_router_passes_configured_pdf_limits_to_the_pdf_route() -> None:
    """The router configures the PDF adapter like its siblings: a caller's PdfLimits is honored,
    not silently dropped in favor of adapter defaults (review finding R2/R3, F4-04)."""
    router = BinaryRoutingExtractor(pdf_limits=PdfLimits(max_pages=1))
    with pytest.raises(InvalidValue, match="pages"):
        router.extract(VALID_PDF, content_type=PDF_CONTENT_TYPE)


# ------------------------------------------------------------------------------ extraction map


def test_single_page_pdf_extracts_paragraphs_with_bbox_evidence() -> None:
    """Nodes carry source_bbox evidence: a 1-based page and coordinates inside the page box."""
    document = PdfExtractor().extract(VALID_PDF).document
    page_one_nodes = [node for node in document.nodes if node.source_bbox is not None and node.source_bbox.page == 1]
    texts = [node.original_text for node in page_one_nodes]
    assert any(HEADING_TEXT in text for text in texts)
    assert any(BODY_TEXT in text for text in texts)
    for node in page_one_nodes:
        assert node.source_bbox is not None
        assert 0 <= node.source_bbox.x0 <= node.source_bbox.x1 <= node.source_bbox.page_width
        assert 0 <= node.source_bbox.y0 <= node.source_bbox.y1 <= node.source_bbox.page_height
        assert node.source_bbox.page_width == PAGE_WIDTH
        assert node.source_bbox.page_height == PAGE_HEIGHT


def test_blocks_carry_their_page_and_reading_order() -> None:
    """Page one's blocks come before page two's, and each node knows its page."""
    document = PdfExtractor().extract(VALID_PDF).document
    pages = [node.source_bbox.page if node.source_bbox else 0 for node in document.nodes]
    assert pages == sorted(pages)
    assert 2 in pages
    assert any(PAGE_TWO_TEXT in node.original_text for node in document.nodes)


def test_larger_font_lines_render_as_headings() -> None:
    """The visible heuristic: a line >= 1.15x the median body size becomes a heading."""
    document = PdfExtractor().extract(VALID_PDF).document
    headings = [node for node in document.nodes if node.type.value == "heading"]
    assert len(headings) == 1
    assert headings[0].original_text == HEADING_TEXT
    assert headings[0].source_bbox is not None


def test_repeated_top_lines_are_furniture() -> None:
    """A verbatim top line repeated across pages is furniture: skipped, never kept as content."""
    result = PdfExtractor().extract(FURNITURE_PDF)
    assert all(FURNITURE_TEXT not in node.original_text for node in result.document.nodes)
    assert result.report.page_count == 3


def test_page_without_text_is_an_ocr_candidate() -> None:
    """A page with no extractable text is flagged for F4-05, never silently accepted."""
    result = PdfExtractor().extract(EMPTY_PAGE_PDF)
    assert result.report.page_count == 2
    assert result.report.ocr_candidate_pages == (2,)


def test_pdf_spans_tile_the_text_layer_and_extraction_is_deterministic() -> None:
    """Block spans tile the layer with single-byte newline separators; reruns are identical."""
    result = PdfExtractor().extract(VALID_PDF)
    spans = sorted((node.span.start, node.span.end) for node in result.document.nodes)
    for (_, end), (start, _) in pairwise(spans):
        assert start - end == 1
    second = PdfExtractor().extract(VALID_PDF)
    assert result.document.to_json_bytes() == second.document.to_json_bytes()


def test_older_documents_without_bbox_still_load() -> None:
    """The evidence field is additive: a document JSON without it loads with source_bbox None."""
    canonical = PdfExtractor().extract(VALID_PDF).document
    payload = canonical.model_dump(mode="json")
    for node in payload["nodes"]:
        node.pop("source_bbox", None)
    reloaded = CanonicalDocument.model_validate(payload)
    assert all(node.source_bbox is None for node in reloaded.nodes)


def test_source_bbox_model_rejects_out_of_box_coordinates() -> None:
    """The value model validates its own geometry: coordinates stay inside the page box."""
    with pytest.raises(ValueError):
        SourceBbox(page=1, x0=0.0, y0=0.0, x1=700.0, y1=10.0, page_width=PAGE_WIDTH, page_height=PAGE_HEIGHT)


# ---------------------------------------------------------------------------- binary service path


def test_pdf_ingestion_persists_the_canonical_version() -> None:
    """The shared binary path routes PDF bytes end-to-end: request, run, persist version one."""
    from app.domain.ingestion import DocumentProcessingStatus

    world = IngestionWorld(VALID_PDF, content_type=PDF_CONTENT_TYPE)
    requested = world.service.request_ingestion(actor=_actor(), document_id=DOCUMENT)
    world.jobs.claim(job_id=requested.job_id)
    outcome = world.service.run_ingestion(document_id=DOCUMENT, tenant_id=TENANT, job_id=requested.job_id)
    assert outcome.version == 1
    assert outcome.skipped_persisting is False
    row = world.processing.get(TENANT, DOCUMENT)
    assert row is not None and row.status is DocumentProcessingStatus.READY


def test_pdf_rerun_of_persisted_bytes_never_duplicates() -> None:
    """The dedup contract holds on the PDF binary path: a replay confirms, never re-persists."""
    world = IngestionWorld(VALID_PDF, content_type=PDF_CONTENT_TYPE)
    requested = world.service.request_ingestion(actor=_actor(), document_id=DOCUMENT)
    world.jobs.claim(job_id=requested.job_id)
    world.service.run_ingestion(document_id=DOCUMENT, tenant_id=TENANT, job_id=requested.job_id)
    outcome = world.service.run_ingestion(document_id=DOCUMENT, tenant_id=TENANT, job_id=requested.job_id)
    assert outcome.skipped_persisting is True
    assert len(world.canonical.saved) == 1
