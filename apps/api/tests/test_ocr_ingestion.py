"""Selective OCR fallback (package F4-05, ADR 0025).

The tests pin:

- opt-in identity (S1): with no engine wired, extraction output matches F4-04 exactly and the
  engine is never invoked; only `ocr_candidate_pages` are ever sent to the engine,
- honest failures (S2): unavailable binary, timeout, and policy denial count per page
  (`ocr_failed_pages`) and never fail ingestion — the usable core stays readable,
- merge rules (S3): empty pages gain one OCR paragraph block with page-level bbox; cid-degraded
  pages have their native blocks replaced; OCR text participates in the text layer tiling,
- budgets (S4): candidates beyond the page budget or the deadline land in `ocr_skipped_pages`,
- report (S5): `ocr_used_pages` / `ocr_failed_pages` / `ocr_skipped_pages` /
  `ocr_min_confidence` are additive and confidence is preserved,
- adapter honesty (S6): without the tesseract binary the engine raises `OcrEngineUnavailable` at
  call time; the pdftoppm rasterizer really renders a page (it is installed on this host).

Fixtures reuse the hand-built PDF builders from the F4-04 suite, so everything stays hermetic.

Run with: `PYTHONPATH=apps/api .venv/bin/python -m pytest apps/api/tests/test_ocr_ingestion.py -q`
"""

from __future__ import annotations

import shutil
from types import SimpleNamespace
from typing import Any

import pytest
from app.adapters import tesseract_ocr_engine
from app.adapters.ocr_engine import (
    OcrEngine,
    OcrEngineUnavailable,
    OcrFailed,
    OcrPageResult,
    OcrPolicyDenied,
    OcrTimeout,
)
from app.adapters.pdf_extractor import OcrOptions, PdfExtractor
from app.adapters.tesseract_ocr_engine import PdfRasterizer, TesseractCliOcrEngine
from app.domain.ingestion import PDF_CONTENT_TYPE
from app.domain.pipeline import build_document_from_text
from test_pdf_ingestion import EMPTY_PAGE_PDF, VALID_PDF, _pdf

HEADING_TEXT = "Informe de pruebas"
BODY_TEXT = "Primer pARRAFO con contenido suficiente para tokenizar."
OCR_TEXT = "Scanned body line from the image-only page."
SECOND_OCR_TEXT = "Second scanned page body."

# A one-page PDF with no text operators at all: pdfminer yields zero lines, so the page is an
# OCR candidate (F4-04 quality report), and OCR is the only way to read it.
IMAGE_ONLY_PDF = _pdf([[]])

# A two-page PDF with no text on either page: exercises the page budget skip.
TWO_EMPTY_PAGES_PDF = _pdf([[], []])


def _cid_pdf() -> bytes:
    """A one-page PDF whose only text is bytes undefined in StandardEncoding.

    pdfminer renders every glyph as `(cid:...)`: the page reads as garbage, which is exactly the
    cid-degraded candidate shape the replace-merge rule (ADR 0025 D5) exists for.
    """
    page_w, page_h = 612.0, 792.0
    objects: dict[int, bytes] = {}
    objects[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objects[2] = b"<< /Type /Pages /Kids [5 0 R] /Count 1 >>"
    objects[3] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    content = b"BT /F1 11 Tf 72 720 Td (\x81\x81\x81\x81\x81\x81) Tj ET"
    objects[4] = f"<< /Length {len(content)} >>\nstream\n".encode() + content + b"\nendstream"
    objects[5] = (
        f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {page_w} {page_h}] "
        f"/Resources << /Font << /F1 3 0 R >> >> /Contents 4 0 R >>"
    ).encode()
    out = bytearray(b"%PDF-1.4\n")
    offsets: dict[int, int] = {}
    for number in sorted(objects):
        offsets[number] = len(out)
        out += f"{number} 0 obj\n".encode() + objects[number] + b"\nendobj\n"
    xref_pos = len(out)
    out += f"xref\n0 {max(objects) + 1}\n".encode() + b"0000000000 65535 f \n"
    for number in sorted(objects):
        out += f"{offsets[number]:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {max(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode()
    return bytes(out)


CID_PDF = _cid_pdf()


class FakeEngine:
    """A scripted OcrEngine: per-call results, recorded calls, optional raised error."""

    def __init__(self, results: list[OcrPageResult] | None = None, error: Exception | None = None) -> None:
        self._results = list(results or [])
        self._error = error
        self.calls: list[bytes] = []

    def recognize_page(self, page_image: bytes, language: str) -> OcrPageResult:
        self.calls.append(page_image)
        if self._error is not None:
            raise self._error
        return self._results.pop(0)


# ------------------------------------------------------------------------------ opt-in identity


def test_ocr_off_by_default_leaves_f4_04_output_unchanged() -> None:
    """No engine wired: F4-04 behavior is byte-identical and no OCR fields light up (S1)."""
    engine = FakeEngine(results=[OcrPageResult(text=OCR_TEXT, confidence=0.9)])
    result = PdfExtractor(ocr_engine=engine, ocr_options=OcrOptions(enabled=False)).extract(
        IMAGE_ONLY_PDF, content_type=PDF_CONTENT_TYPE
    )
    assert result.document.nodes == ()
    assert result.report.ocr_candidate_pages == (1,)
    assert result.report.ocr_used_pages == ()
    assert result.report.ocr_failed_pages == ()
    assert result.report.ocr_skipped_pages == ()
    assert result.report.ocr_min_confidence is None
    assert engine.calls == []


def test_only_candidate_pages_are_sent_to_the_engine() -> None:
    """A page with readable native text is never reprocessed (S1)."""
    engine = FakeEngine(results=[OcrPageResult(text=OCR_TEXT, confidence=0.8)])
    PdfExtractor(ocr_engine=engine, ocr_options=OcrOptions(enabled=True)).extract(
        EMPTY_PAGE_PDF, content_type=PDF_CONTENT_TYPE
    )
    assert len(engine.calls) == 1  # page 2 only; page 1 carries native text


# ------------------------------------------------------------------------------ merge and report


def test_image_only_page_gains_one_ocr_paragraph_block() -> None:
    """An empty page gains one OCR paragraph block with page-level bbox evidence (S3)."""
    engine = FakeEngine(results=[OcrPageResult(text=OCR_TEXT, confidence=0.87)])
    result = PdfExtractor(ocr_engine=engine, ocr_options=OcrOptions(enabled=True)).extract(
        IMAGE_ONLY_PDF, content_type=PDF_CONTENT_TYPE
    )
    nodes = result.document.nodes
    assert len(nodes) == 1
    node = nodes[0]
    assert node.type.value == "paragraph"
    assert node.original_text == OCR_TEXT
    assert node.source_bbox is not None
    assert node.source_bbox.page == 1
    assert result.report.ocr_used_pages == (1,)
    assert result.report.ocr_min_confidence == pytest.approx(0.87)


def test_low_confidence_reading_still_replaces_and_is_surfaced() -> None:
    """Finding 10 (round 3) decision: the replace-merge ignores the reading's confidence
    deliberately — a candidate page has no usable native text to fall back to, so any reading
    beats none, and the confidence is surfaced downstream in the report for quality review
    instead of gating the merge here."""
    engine = FakeEngine(results=[OcrPageResult(text=OCR_TEXT, confidence=0.05)])
    result = PdfExtractor(ocr_engine=engine, ocr_options=OcrOptions(enabled=True)).extract(
        IMAGE_ONLY_PDF, content_type=PDF_CONTENT_TYPE
    )
    assert result.report.ocr_used_pages == (1,)
    assert any(OCR_TEXT in node.original_text for node in result.document.nodes)
    assert result.report.ocr_min_confidence == pytest.approx(0.05)


def test_ocr_text_tiles_the_text_layer() -> None:
    """OCR text participates in the layer tiling: adjacent byte spans, deterministic reruns (S3)."""
    engine = FakeEngine(results=[OcrPageResult(text=OCR_TEXT, confidence=0.8)])
    result = PdfExtractor(ocr_engine=engine, ocr_options=OcrOptions(enabled=True)).extract(
        IMAGE_ONLY_PDF, content_type=PDF_CONTENT_TYPE
    )
    node = result.document.nodes[0]
    assert (node.span.start, node.span.end) == (0, len(OCR_TEXT.encode("utf-8")))
    second = PdfExtractor(
        ocr_engine=FakeEngine(results=[OcrPageResult(text=OCR_TEXT, confidence=0.8)]),
        ocr_options=OcrOptions(enabled=True),
    ).extract(IMAGE_ONLY_PDF, content_type=PDF_CONTENT_TYPE)
    assert result.document.to_json_bytes() == second.document.to_json_bytes()


def test_cid_degraded_page_replaces_native_blocks() -> None:
    """A cid-degraded page's native blocks are replaced by the OCR reading (S3, ADR 0025 D5)."""
    engine = FakeEngine(results=[OcrPageResult(text=OCR_TEXT, confidence=0.75)])
    result = PdfExtractor(ocr_engine=engine, ocr_options=OcrOptions(enabled=True)).extract(
        CID_PDF, content_type=PDF_CONTENT_TYPE
    )
    texts = [node.original_text for node in result.document.nodes]
    assert any("(cid:" not in text for text in texts)
    assert OCR_TEXT in texts
    assert result.report.ocr_used_pages == (1,)


# ------------------------------------------------------------------------------ honest failures


def test_unavailable_engine_counts_failures_and_keeps_document_usable() -> None:
    """OcrEngineUnavailable: the page keeps its F4-04 state and lands in ocr_failed_pages (S2)."""
    engine = FakeEngine(error=OcrEngineUnavailable("tesseract binary not found"))
    result = PdfExtractor(ocr_engine=engine, ocr_options=OcrOptions(enabled=True)).extract(
        EMPTY_PAGE_PDF, content_type=PDF_CONTENT_TYPE
    )
    assert result.report.ocr_failed_pages == (2,)
    assert result.report.ocr_used_pages == ()
    assert [node for node in result.document.nodes if node.source_bbox and node.source_bbox.page == 2] == []


def test_timeout_counts_as_failure() -> None:
    """OcrTimeout is counted per page, never raised past ingestion (S2)."""
    engine = FakeEngine(error=OcrTimeout("page 2 exceeded the per-page budget"))
    result = PdfExtractor(ocr_engine=engine, ocr_options=OcrOptions(enabled=True)).extract(
        EMPTY_PAGE_PDF, content_type=PDF_CONTENT_TYPE
    )
    assert result.report.ocr_failed_pages == (2,)
    assert result.report.ocr_used_pages == ()


def test_policy_denial_counts_as_failure() -> None:
    """OcrPolicyDenied (managed-adapter refusal) is a counted failure, not an exception (S2)."""
    engine = FakeEngine(error=OcrPolicyDenied("managed OCR transfer denied by policy"))
    result = PdfExtractor(ocr_engine=engine, ocr_options=OcrOptions(enabled=True)).extract(
        EMPTY_PAGE_PDF, content_type=PDF_CONTENT_TYPE
    )
    assert result.report.ocr_failed_pages == (2,)
    assert result.report.ocr_used_pages == ()


# ------------------------------------------------------------------------------ budgets


def test_page_budget_skips_beyond_budget() -> None:
    """Candidates beyond ocr_page_budget are counted as skipped, not silently dropped (S4)."""
    engine = FakeEngine(results=[OcrPageResult(text=OCR_TEXT, confidence=0.8)])
    result = PdfExtractor(ocr_engine=engine, ocr_options=OcrOptions(enabled=True, page_budget=1)).extract(
        TWO_EMPTY_PAGES_PDF, content_type=PDF_CONTENT_TYPE
    )
    assert result.report.ocr_used_pages == (1,)
    assert result.report.ocr_skipped_pages == (2,)
    assert len(engine.calls) == 1


def test_exhausted_ocr_deadline_skips_remaining_candidates() -> None:
    """A deadline already spent skips every candidate into ocr_skipped_pages (S4)."""
    engine = FakeEngine(results=[OcrPageResult(text=OCR_TEXT, confidence=0.8)])
    result = PdfExtractor(ocr_engine=engine, ocr_options=OcrOptions(enabled=True, deadline_seconds=0.0)).extract(
        TWO_EMPTY_PAGES_PDF, content_type=PDF_CONTENT_TYPE
    )
    assert result.report.ocr_used_pages == ()
    assert result.report.ocr_skipped_pages == (1, 2)
    assert engine.calls == []


# ------------------------------------------------------------------------------ local adapter


def test_tesseract_engine_is_honest_without_the_binary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without tesseract on PATH the engine fails honestly at call time (S6)."""
    monkeypatch.setattr(shutil, "which", lambda name: None)
    engine = TesseractCliOcrEngine(language="eng")
    with pytest.raises(OcrEngineUnavailable):
        engine.recognize_page(b"fake png", "eng")


def test_run_maps_unexpected_engine_failures_to_the_typed_family(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failure outside the caught subprocess families still lands in the typed OCR family
    (cleanup round 3, P1 item 5): no raw engine error escapes ingestion."""
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/tesseract")

    def explode(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("library exploded")

    monkeypatch.setattr(tesseract_ocr_engine.subprocess, "run", explode)
    with pytest.raises(OcrFailed):
        tesseract_ocr_engine._run(["tesseract", "x"], binary="tesseract")


def test_pdftoppm_rasterizer_renders_a_real_page() -> None:
    """The local rasterizer renders page 1 of a hand-built PDF into a real PNG (S6)."""
    png = PdfRasterizer().render_page(VALID_PDF, page=1)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    assert len(png) > 1000


def test_report_fields_are_additive_for_older_callers() -> None:
    """The plain-text path leaves the OCR accounting empty: fields default for older callers (S5)."""
    result = build_document_from_text("Plain text body.")
    assert result.report.ocr_used_pages == ()
    assert result.report.ocr_failed_pages == ()
    assert result.report.ocr_skipped_pages == ()
    assert result.report.ocr_min_confidence is None


# ------------------------------------------------------------------------------ fixtures


def _unused(*args: Any, **kwargs: Any) -> None:  # pragma: no cover - typing helper only
    """Placeholder keeping OcrEngine imported for isinstance checks in future adapters."""
    _ = (OcrEngine, args, kwargs)


# ------------------------------------------------------------------------ TSV parse contract


def _tsv_row(level: str, block: int, par: int, line: int, conf: str, word: str) -> str:
    """One 12-column TSV data row: conf at index 10, the word at index 11."""
    return f"{level}\t1\t{block}\t{par}\t{line}\t0\t0\t10\t10\t0\t{conf}\t{word}"


def _tsv_bytes(rows: list[str]) -> bytes:
    header = "\t".join(
        [
            "level",
            "page_num",
            "block_num",
            "par_num",
            "line_num",
            "left",
            "top",
            "width",
            "height",
            "extra",
            "conf",
            "text",
        ]
    )
    return ("\n".join([header, *rows]) + "\n").encode()


def _stubbed_tsv_engine(monkeypatch: pytest.MonkeyPatch, rows: list[str]) -> TesseractCliOcrEngine:
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/tesseract")
    monkeypatch.setattr(
        tesseract_ocr_engine.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(stdout=_tsv_bytes(rows)),
    )
    return TesseractCliOcrEngine()


def test_zero_confidence_words_count_in_the_page_mean(monkeypatch: pytest.MonkeyPatch) -> None:
    """Finding 9 (round 3): a word the engine emitted with zero confidence is still content;
    excluding it from the mean skews the page confidence upward. The mean covers every
    non-empty emitted word, zero confidence included."""
    engine = _stubbed_tsv_engine(
        monkeypatch,
        [
            _tsv_row("5", 1, 1, 1, "80.0", "hola"),
            _tsv_row("5", 1, 1, 1, "0.0", "mundo"),
        ],
    )
    reading = engine.recognize_page(b"fake png", "eng")
    assert reading.text == "hola mundo"
    assert reading.confidence == pytest.approx(0.4)


def test_tsv_rows_violating_the_parse_contract_are_skipped_whole(monkeypatch: pytest.MonkeyPatch) -> None:
    """Finding 9 (round 3): a row is usable only at word level 5 with 12 columns and a numeric
    confidence; violating rows are dropped whole — words included, never half-parsed."""
    bad_eleven_columns = "\t".join(["5", "1", "1", "1", "1", "0", "0", "10", "10", "0", "70.0"])
    engine = _stubbed_tsv_engine(
        monkeypatch,
        [
            bad_eleven_columns,
            _tsv_row("4", 1, 1, 1, "70.0", "nolevel"),
            _tsv_row("5", 1, 1, 1, "not-a-number", "mala"),
            _tsv_row("5", 1, 1, 1, "90.0", "buena"),
        ],
    )
    reading = engine.recognize_page(b"fake png", "eng")
    assert reading.text == "buena"
    assert reading.confidence == pytest.approx(0.9)
