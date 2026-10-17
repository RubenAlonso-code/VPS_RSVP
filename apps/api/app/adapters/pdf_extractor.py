"""Text-PDF extraction with source bounding boxes (package F4-04, ADR 0024).

One binary format adapter behind the `BinaryExtractor` port. pdfminer.six's layout analysis
(fixed LAParams for determinism) groups lines into text boxes in reading order; this adapter turns
those boxes into the shared block path:

- the text layer (ADR 0022 D1 discipline, ADR 0024 D4): per page, text boxes in reading order,
  block texts joined with single newline separators; spans index the layer exactly,
- `SourceBbox` evidence (D3): every node carries its 1-based page and the union of its lines'
  boxes, page-relative, in PDF user space (y-up) plus the page dimensions,
- the heading heuristic (D5): a block whose dominant font size is >= 1.15x the document's median
  line size and short — a visible heuristic, recorded as such, never a claim,
- furniture (D6): a short line whose text repeats verbatim at a page's top or bottom position on
  ≥ 2 pages is skipped — the cost of dropping real content outweighs keeping a header,
- the quality report (D7): `page_count` plus `ocr_candidate_pages` — pages with no kept text or
  above the unmapped-glyph (`(cid:…)`) threshold — the exact input F4-05 consumes,
- honest rejections: encrypted PDFs, unreadable bytes, the page cap, the extracted-character cap,
  and a wall-clock deadline checked per page.

Probabilistic semantics live here on purpose: the quality report exists because headings can be
wrong and pages can be poor — visible uncertainty, never silent acceptance.
"""

from __future__ import annotations

import io
import statistics
import time
from dataclasses import dataclass, field

from pdfminer.high_level import extract_pages
from pdfminer.layout import LAParams, LTChar, LTTextContainer, LTTextLine
from pdfminer.pdfdocument import PDFEncryptionError, PDFPasswordIncorrect
from pdfminer.pdfparser import PDFException

from app.domain.canonical import SourceBbox
from app.domain.errors import InvalidValue
from app.domain.ingestion import PDF_CONTENT_TYPE, assert_ingestible_content_type
from app.domain.pipeline import ExtractedBlock, PipelineConfig, PipelineResult, build_document_from_blocks

# A block above this length is never treated as a heading, whatever its font size says.
_HEADING_MAX_CHARS = 80
_HEADING_MIN_RATIO = 1.15
_HEADING_LEVEL_1_RATIO = 1.5
# Unmapped glyphs render as "(cid:…)": a page above this ratio is an OCR candidate, not content.
_CID_RATIO_FLOOR = 0.15
# Furniture candidates are short lines only: long repeated lines are content worth keeping.
_MAX_FURNITURE_CHARS = 100


@dataclass(frozen=True, slots=True)
class PdfLimits:
    """The resource envelope one PDF may consume (ADR 0024 D7; changing a default is a contract change)."""

    max_pages: int = 512
    max_total_chars: int = 2_000_000
    deadline_seconds: float = 10.0


@dataclass(slots=True)
class _Line:
    """One extracted text line: its cleaned text, dominant font size, and absolute box."""

    text: str
    size: float
    x0: float
    y0: float
    x1: float
    y1: float


@dataclass(slots=True)
class _Page:
    """One page's text boxes (each a list of its lines) plus its quality counters."""

    index: int
    x0: float
    y0: float
    width: float
    height: float
    boxes: list[list[_Line]] = field(default_factory=list)
    raw_chars: int = 0
    cid_chars: int = 0

    @property
    def lines(self) -> list[_Line]:
        return [line for box in self.boxes for line in box]

    @property
    def cid_ratio(self) -> float:
        return self.cid_chars / self.raw_chars if self.raw_chars else 0.0


def _collect_pages(data: bytes, limits: PdfLimits, deadline: float) -> list[_Page]:
    """Walk the PDF layout, page by page, under the page cap and the wall-clock deadline."""
    pages: list[_Page] = []
    laparams = LAParams(line_margin=0.3, char_margin=2.0, word_margin=0.1, boxes_flow=None)
    try:
        for layout in extract_pages(io.BytesIO(data), laparams=laparams):
            if len(pages) >= limits.max_pages:
                raise InvalidValue(
                    f"archive rejected: {limits.max_pages + 1}+ pages exceed the cap of {limits.max_pages}"
                )
            if time.monotonic() >= deadline:
                raise InvalidValue(f"archive rejected: extraction exceeded the {limits.deadline_seconds}s deadline")
            page = _Page(
                index=len(pages) + 1,
                x0=layout.bbox[0],
                y0=layout.bbox[1],
                width=layout.bbox[2] - layout.bbox[0],
                height=layout.bbox[3] - layout.bbox[1],
            )
            for element in layout:
                if not isinstance(element, LTTextContainer):
                    continue
                box: list[_Line] = []
                for line in element:
                    if not isinstance(line, LTTextLine):
                        continue
                    raw = line.get_text()
                    text = raw.strip()
                    if not text:
                        continue
                    size = max((char.size for char in line if isinstance(char, LTChar)), default=0.0)
                    box.append(
                        _Line(text=text, size=size, x0=line.bbox[0], y0=line.bbox[1], x1=line.bbox[2], y1=line.bbox[3])
                    )
                    page.raw_chars += len(raw)
                    page.cid_chars += raw.count("(cid:")
                if box:
                    page.boxes.append(box)
            pages.append(page)
    except (PDFPasswordIncorrect, PDFEncryptionError) as error:
        raise InvalidValue(f"archive rejected: an encrypted PDF is refused, not partially read ({error})") from error
    except PDFException as error:
        raise InvalidValue(f"archive rejected: not a readable PDF ({error})") from error
    return pages


def _furniture_texts(pages: list[_Page]) -> frozenset[str]:
    """Short texts repeating verbatim at a page's top or bottom line position on ≥ 2 pages (D6)."""
    counts: dict[str, int] = {}
    for page in pages:
        if not page.lines:
            continue
        top = max(page.lines, key=lambda line: line.y1)
        bottom = min(page.lines, key=lambda line: line.y0)
        # A single-line page has top == bottom: count the line once, never twice.
        for line in [top] if top is bottom else [top, bottom]:
            if len(line.text) <= _MAX_FURNITURE_CHARS:
                counts[line.text] = counts.get(line.text, 0) + 1
    return frozenset(text for text, count in counts.items() if count >= 2)


def _box_bbox(page: _Page, box: list[_Line]) -> SourceBbox:
    """One box's union box, clamped into the page box, page-relative (ADR 0024 D3)."""
    x0 = min(line.x0 for line in box)
    y0 = min(line.y0 for line in box)
    x1 = max(line.x1 for line in box)
    y1 = max(line.y1 for line in box)
    return SourceBbox(
        page=page.index,
        x0=max(0.0, min(x0 - page.x0, page.width)),
        y0=max(0.0, min(y0 - page.y0, page.height)),
        x1=max(0.0, min(x1 - page.x0, page.width)),
        y1=max(0.0, min(y1 - page.y0, page.height)),
        page_width=page.width,
        page_height=page.height,
    )


class PdfExtractor:
    """PDF container in, validated canonical document with bbox evidence out (ADR 0024)."""

    def __init__(self, config: PipelineConfig | None = None, limits: PdfLimits | None = None) -> None:
        self._config = config if config is not None else PipelineConfig()
        self._limits = limits if limits is not None else PdfLimits()

    def extract(self, data: bytes, content_type: str = PDF_CONTENT_TYPE) -> PipelineResult:
        """Extract one PDF into a validated canonical document plus its quality report."""
        normalized = assert_ingestible_content_type(content_type)
        if normalized != PDF_CONTENT_TYPE:
            raise InvalidValue(f"content type {content_type!r} is not the PDF media type")
        deadline = time.monotonic() + self._limits.deadline_seconds
        pages = _collect_pages(data, self._limits, deadline)

        all_sizes = [line.size for page in pages for line in page.lines]
        median_size = statistics.median(all_sizes) if all_sizes else 0.0
        furniture = _furniture_texts(pages)

        layer_parts: list[str] = []
        layer_bytes = 0
        blocks: list[ExtractedBlock] = []
        total_chars = 0
        ocr_candidates: list[int] = []

        for page in pages:
            kept_boxes = [[line for line in box if line.text not in furniture] for box in page.boxes]
            kept_boxes = [box for box in kept_boxes if box]
            if not kept_boxes or page.cid_ratio > _CID_RATIO_FLOOR:
                ocr_candidates.append(page.index)
            for box in kept_boxes:
                block_text = " ".join(line.text for line in box)
                total_chars += len(block_text)
            if total_chars > self._limits.max_total_chars:
                raise InvalidValue(
                    f"archive rejected: extracted characters exceed the cap of {self._limits.max_total_chars}"
                )
            for box in kept_boxes:
                block_text = " ".join(line.text for line in box)
                start = layer_bytes
                byte_length = len(block_text.encode("utf-8"))
                layer_parts.append(block_text)
                layer_parts.append("\n")
                layer_bytes += byte_length + 1
                dominant_size = max(line.size for line in box)
                ratio = dominant_size / median_size if median_size else 0.0
                if ratio >= _HEADING_MIN_RATIO and len(block_text) <= _HEADING_MAX_CHARS:
                    level = 1 if ratio >= _HEADING_LEVEL_1_RATIO else 2
                    blocks.append(
                        ExtractedBlock(
                            kind="heading",
                            text=block_text,
                            byte_span=(start, start + byte_length),
                            level=level,
                            source_bbox=_box_bbox(page, box),
                        )
                    )
                else:
                    blocks.append(
                        ExtractedBlock(
                            kind="paragraph",
                            text=block_text,
                            byte_span=(start, start + byte_length),
                            source_bbox=_box_bbox(page, box),
                        )
                    )
        return build_document_from_blocks(
            "".join(layer_parts),
            tuple(blocks),
            self._config,
            page_count=len(pages),
            ocr_candidate_pages=tuple(ocr_candidates),
        )


__all__ = ["PdfExtractor", "PdfLimits"]
