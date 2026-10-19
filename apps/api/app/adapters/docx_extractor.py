"""DOCX extraction (package F4-02, ADR 0022).

One binary format adapter behind the `BinaryExtractor` port. The container is verified and read
through the archive-safety library (ADR 0022 D3); `word/document.xml` is parsed by a hardened
stdlib event walk — no DOCTYPE, no entities, bounded depth — that derives the **text layer**
(ADR 0022 D1): the concatenation of the XML-unescaped character data of `w:t` elements in document
order, newline-separated per block. Every block's `byte_span` indexes that layer and slicing it
reproduces the block's text exactly, so the canonical span invariant holds without alignment
heuristics.

VS2 mapping (ADR 0022 D5), with the same degradation discipline as the Markdown/HTML adapters:

- `w:p` → paragraph; `w:pStyle` `Heading1..6` → heading with its level;
- numbered paragraphs degrade to plain text — digits are never fabricated;
- `w:tbl` → one paragraph per row, cells joined with `" · "` (the Markdown-table convention);
- hyperlinks contribute their anchor text (the canonical model carries no href);
- content-bearing parts this adapter does not ingest (footnotes, headers, footers, comments) are
  named in the report's `unsupported_parts` — counted, never silently dropped, never ingested;
- a macro part (`*vbaProject*`) is an honest rejection, not a silent strip (ADR 0022 D4).

Nested tables degrade: inner rows are not emitted as rows of their own; their text merges into the
containing cell's content. Documented VS2 limitation, consistent with "tables may lose layout".
"""

from __future__ import annotations

import io
import xml.etree.ElementTree as ET

from app.adapters.archive_safety import ArchiveLimits, safe_zip
from app.adapters.table_rows import end_table_row
from app.domain.errors import InvalidValue
from app.domain.ingestion import DOCX_CONTENT_TYPE, assert_ingestible_content_type
from app.domain.pipeline import ExtractedBlock, PipelineConfig, PipelineResult, build_document_from_blocks

_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"

# The XML reader's own envelope, independent of the container's: OOXML nesting is shallow, so
# anything this deep is adversarial, not a document.
_MAX_XML_DEPTH = 64

# Content-bearing parts outside the main document: named in the report when present.
_UNSUPPORTED_PART_PREFIXES = (
    "word/footnotes.xml",
    "word/endnotes.xml",
    "word/header",
    "word/footer",
    "word/comments",
)


def _w(tag: str) -> str:
    return f"{{{_W_NS}}}{tag}"


def _unsupported_parts(names: tuple[str, ...]) -> tuple[str, ...]:
    """The content-bearing parts present in the container but not ingested by this adapter."""
    return tuple(name for name in names if name.startswith(_UNSUPPORTED_PART_PREFIXES))


class _BodyWalker:
    """The hardened event walk over `word/document.xml`, building text-layer blocks.

    Depth is capped; a DOCTYPE is refused before parsing (entities and DTDs die at the front door,
    ADR 0022 D3); text is only ever read from `w:t` elements, so attributes and markup never
    become content.
    """

    def __init__(self) -> None:
        self._layer_parts: list[str] = []
        self._layer_bytes = 0
        self._blocks: list[ExtractedBlock] = []
        self._depth = 0
        # Per-paragraph state (paragraphs exist both at body and table-cell level).
        self._para_chars: list[str] = []
        self._style: str | None = None
        self._numbered = False
        # Table state: one block per row at the outermost table level (nested tables degrade).
        self._table_depth = 0
        self._cell_paras: list[str] = []
        self._row_cells: list[str] = []
        self._nested_rows_degraded = 0

    def parse(self, xml_bytes: bytes) -> None:
        # The pre-parse byte-scan is deliberately conservative: it cannot distinguish a real
        # DOCTYPE declaration from a "<!DOCTYPE" fragment inside text or CDATA, so it may
        # over-refuse — the right trade at the front door (round-3 finding 22: the message says
        # what was actually seen, not "declares").
        if b"<!DOCTYPE" in xml_bytes or b"<!doctype" in xml_bytes:
            raise InvalidValue(
                "archive rejected: word/document.xml contains a DOCTYPE byte sequence (conservative"
                " pre-parse scan); entities and DTDs are refused"
            )
        try:
            for event, elem in ET.iterparse(io.BytesIO(xml_bytes), events=("start", "end")):
                tag = elem.tag
                if event == "start":
                    self._depth += 1
                    if self._depth > _MAX_XML_DEPTH:
                        raise InvalidValue(f"archive rejected: word/document.xml nests deeper than {_MAX_XML_DEPTH}")
                    if tag == _w("p"):
                        self._para_chars = []
                        self._style = None
                        self._numbered = False
                    elif tag == _w("pStyle"):
                        self._style = elem.get(_w("val"))
                    elif tag == _w("numPr"):
                        self._numbered = True
                    elif tag == _w("tbl"):
                        self._table_depth += 1
                else:
                    self._depth -= 1
                    if tag == _w("t"):
                        self._para_chars.append(elem.text or "")
                    elif tag == _w("p"):
                        self._end_paragraph()
                    elif tag == _w("tc"):
                        self._end_cell()
                    elif tag == _w("tr"):
                        self._end_row()
                    elif tag == _w("tbl"):
                        self._table_depth -= 1
                    elem.clear()
        except ET.ParseError as error:
            raise InvalidValue(f"archive rejected: word/document.xml is not well-formed XML ({error})") from error

    @property
    def layer(self) -> str:
        return "".join(self._layer_parts)

    @property
    def blocks(self) -> tuple[ExtractedBlock, ...]:
        return tuple(self._blocks)

    @property
    def nested_table_rows_degraded(self) -> int:
        return self._nested_rows_degraded

    def _end_paragraph(self) -> None:
        text = "".join(self._para_chars)
        if self._table_depth > 0:
            self._cell_paras.append(text)
            return
        level = _heading_level(self._style)
        if level is not None:
            self._emit(text, kind="heading", level=level)
        else:
            # Numbered paragraphs keep their text only: the marker digits are never fabricated.
            self._emit(text, kind="paragraph")

    def _end_cell(self) -> None:
        cell_text = " ".join(text for text in self._cell_paras if text)
        self._row_cells.append(cell_text)
        self._cell_paras = []

    def _end_row(self) -> None:
        row = end_table_row(self._table_depth, self._row_cells)
        if row is None:
            # Finding 14 (round 3): nested rows degrade into the containing cell's content by
            # design; the degradation is recorded in the report, never silent.
            self._nested_rows_degraded += 1
            return
        self._row_cells = []
        self._emit(row, kind="paragraph")

    def _emit(self, text: str, *, kind: str, level: int | None = None) -> None:
        if not text or not text.strip():
            return
        start = self._layer_bytes
        byte_length = len(text.encode("utf-8"))
        self._layer_parts.append(text)
        self._layer_parts.append("\n")
        self._layer_bytes += byte_length + 1
        self._blocks.append(ExtractedBlock(kind=kind, text=text, byte_span=(start, start + byte_length), level=level))


def _heading_level(style: str | None) -> int | None:
    """Map the `HeadingN` paragraph style to a level; everything else is a paragraph."""
    if style is None:
        return None
    for candidate, level in ((f"Heading{number}", number) for number in range(1, 7)):
        if style == candidate:
            return level
    return None


class DocxExtractor:
    """DOCX container in, validated canonical document out — bounded at every step (ADR 0022)."""

    def __init__(self, config: PipelineConfig | None = None, limits: ArchiveLimits | None = None) -> None:
        self._config = config if config is not None else PipelineConfig()
        self._limits = limits

    def extract(self, data: bytes, content_type: str = DOCX_CONTENT_TYPE) -> PipelineResult:
        """Extract one DOCX container into a validated canonical document plus its pipeline report."""
        normalized = assert_ingestible_content_type(content_type)
        if normalized != DOCX_CONTENT_TYPE:
            raise InvalidValue(f"content type {content_type!r} is not the DOCX media type")
        archive = safe_zip(data, self._limits)
        names = archive.names()
        macros = [name for name in names if "vbaproject" in name.lower()]
        if macros:
            raise InvalidValue(
                f"archive rejected: macro part {macros[0]!r} present; a DOCX with macros is refused, not stripped"
            )
        unsupported = _unsupported_parts(names)
        if "word/document.xml" not in names:
            raise InvalidValue("archive rejected: the DOCX container has no word/document.xml part")
        walker = _BodyWalker()
        walker.parse(archive.read("word/document.xml"))
        return build_document_from_blocks(
            walker.layer,
            walker.blocks,
            self._config,
            unsupported_parts=unsupported,
            nested_table_rows_degraded=walker.nested_table_rows_degraded,
        )


__all__ = ["DocxExtractor"]
