"""EPUB extraction (package F4-03, ADR 0023).

One binary format adapter behind the `BinaryExtractor` port, built on the DOCX pattern
(ADR 0022): the container is verified and read through the shared archive-safety library
(ADR 0023 D2), the package structure is parsed by hardened XML walks — no DOCTYPE, no
entities, bounded depth — and **spine order is authoritative** (ADR 0023 D3): manifest
order, navigation documents, and metadata never reorder content.

Chapter text layer (ADR 0023 D4) follows the ADR 0022 D1 discipline across the whole book:
one global text layer — chapters concatenated in spine order, newline-separated per block —
where every block's `byte_span` slices the layer exactly to its `original_text`, so the
canonical span invariant holds without alignment heuristics. Mapping keeps the established
VS2 degradations (ADR 0021/0022 D5): `h1..h6` → headings with level, `p`/`li`/`dt`/`dd`/
`blockquote` → paragraphs (list markers never fabricated), `pre` → code, table rows → cells
joined `" · "` (nested tables degrade into the containing cell, the DOCX convention),
hyperlinks → anchor text, `img` → alt text, `br` → space; `script`/`style`/`head`/`svg`/
`iframe`/`object`/`template`/`noscript` subtrees are machinery, never content. Markup is
never stored, so no active content survives; remote references are never fetched (no
network during ingestion, ever).

Broken items are safe partial states, not failures (ADR 0023 D5): a spine item missing from
the manifest, a manifest href that names no verified container entry (which containment-safe
by construction — verified entry names never contain traversal, ADR 0023 D7), a chapter that
is not XHTML, or one whose XML is malformed or declaring a DOCTYPE with an internal subset
(a subset is where entities would be declared; a subset-free `<!DOCTYPE html>` is inert and
stripped) is skipped and named in the
report's `unsupported_parts` — counted, never silently dropped. Container-level hostility
(zip bombs, traversal entry names, encryption) remains an honest whole-document rejection,
and DRM (`META-INF/encryption.xml`) is refused by name (ADR 0023 D6).

Real-world named character references (`&nbsp;`, `&eacute;`, …) are resolved to their
characters before parsing — a strict XML parser rejects them without a DTD, and the DTD
door is closed; the five predefined XML references stay for the parser, and unknown names
keep failing the chapter honestly (a partial state, not a guess).

Recorded VS2 limitation: text outside block elements (stray body text) is not emitted, and
text/html (non-XML) chapters are counted unsupported, never guessed at.
"""

from __future__ import annotations

import html.entities
import io
import posixpath
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from typing import Literal
from urllib.parse import unquote

from app.adapters.archive_safety import ArchiveLimits, SafeZipArchive, safe_zip
from app.adapters.table_rows import end_table_row
from app.domain.errors import InvalidValue
from app.domain.ingestion import EPUB_CONTENT_TYPE, assert_ingestible_content_type
from app.domain.pipeline import ExtractedBlock, PipelineConfig, PipelineResult, build_document_from_blocks

_CONTAINER_PATH = "META-INF/container.xml"
_ENCRYPTION_PATH = "META-INF/encryption.xml"
_XHTML_MEDIA_TYPE = "application/xhtml+xml"

# The XML reader's own envelope, independent of the container's (the DOCX convention).
_MAX_XML_DEPTH = 64

# Subtrees whose entire content is machinery, not document: their text never becomes a block.
_SKIP_SUBTREES = frozenset({"script", "style", "head", "svg", "iframe", "object", "template", "noscript"})

# Elements whose end closes one emitted block (ADR 0023 D4 mapping).
_BLOCK_TAGS = frozenset({"p", "li", "blockquote", "pre", "dt", "dd", "h1", "h2", "h3", "h4", "h5", "h6"})
_CELL_TAGS = frozenset({"td", "th"})

# The five references the XML parser resolves itself; every other named one is substituted.
_XML_PREDEFINED_ENTITIES = frozenset({"amp", "lt", "gt", "quot", "apos"})
_NAMED_ENTITY = re.compile(rb"&([a-zA-Z][a-zA-Z0-9]*);")

_HrefKind = Literal["entry", "remote", "empty"]

# A DOCTYPE with no internal subset (`<!DOCTYPE html>`, the EPUB 2 XHTML 1.1 PUBLIC form) cannot
# declare entities or a DTD: it is inert decoration, stripped before parsing. Any DOCTYPE whose
# declaration contains `[` — where the internal subset, and with it entity declarations, would
# live — never matches and keeps the whole part rejected (ADR 0023, hardening exception). The
# `>` bound keeps a quoted SYSTEM/PUBLIC identifier's contents out of the match.
_INERT_DOCTYPE = re.compile(rb"<!DOCTYPE[^>\[\]]*>", re.IGNORECASE)


def _local(tag: str) -> str:
    """The local name of a possibly namespaced tag."""
    return tag.rsplit("}", 1)[-1]


def _resolve_named_entities(xml_bytes: bytes) -> bytes:
    """Substitute named character references the strict parser would reject without a DTD."""

    def _replace(match: re.Match[bytes]) -> bytes:
        name = match.group(1).decode("ascii", "replace")
        if name in _XML_PREDEFINED_ENTITIES or name not in html.entities.entitydefs:
            return match.group(0)
        return f"&#{ord(html.entities.entitydefs[name])};".encode("ascii")

    return _NAMED_ENTITY.sub(_replace, xml_bytes)


def _hardened_iterparse(xml_bytes: bytes, label: str) -> Iterator[tuple[str, ET.Element]]:
    """Iterate one XML part with the reader's own hardening: entities resolved, entity-declaring
    DOCTYPEs refused, depth capped, parse errors typed."""
    prepared = _INERT_DOCTYPE.sub(b"", _resolve_named_entities(xml_bytes))
    if b"<!DOCTYPE" in prepared or b"<!doctype" in prepared:
        raise InvalidValue(
            f"archive rejected: {label} declares a DOCTYPE with an internal subset; "
            "entities and DTDs are refused"
        )
    depth = 0
    try:
        for event, elem in ET.iterparse(io.BytesIO(prepared), events=("start", "end")):
            if event == "start":
                depth += 1
                if depth > _MAX_XML_DEPTH:
                    raise InvalidValue(f"archive rejected: {label} nests deeper than {_MAX_XML_DEPTH}")
            else:
                depth -= 1
            yield event, elem
    except ET.ParseError as error:
        raise InvalidValue(f"archive rejected: {label} is not well-formed XML ({error})") from error


def _text_content(elem: ET.Element) -> str:
    """The character data of one element subtree, machinery subtrees excluded.

    Emitted child blocks were cleared at their own end event, so they contribute nothing here
    (no duplication); inline children contribute their text, `br` a space, `img` its alt.
    """
    parts = [elem.text or ""]
    for child in elem:
        tag = child.tag
        if isinstance(tag, str):
            local = _local(tag)
            if local in _SKIP_SUBTREES:
                pass
            elif local == "br":
                parts.append(" ")
            elif local == "img":
                parts.append(child.get("alt") or "")
            else:
                parts.append(_text_content(child))
        parts.append(child.tail or "")
    return "".join(parts)


def _resolve_href(base_dir: str, href: str) -> tuple[_HrefKind, str | None]:
    """Classify one manifest href: a container entry name, a remote reference, or empty.

    Traversal-shaped relative hrefs normalize into the container's namespace; they can never
    name a verified entry outside it because verified entry names never contain `..`
    (ADR 0023 D7 — containment by construction).
    """
    text = href.strip()
    if not text:
        return "empty", None
    if "://" in text or text.startswith("data:") or text.startswith("/"):
        return "remote", text
    decoded = unquote(text).split("#", 1)[0]
    if not decoded:
        return "empty", None
    joined = posixpath.normpath(posixpath.join(base_dir, decoded) if base_dir else decoded)
    return "entry", joined


class _LayerBuilder:
    """The single global text layer (ADR 0023 D4): blocks appended in emission order, spans exact."""

    def __init__(self) -> None:
        self._parts: list[str] = []
        self._bytes = 0
        self.blocks: list[ExtractedBlock] = []

    @property
    def text(self) -> str:
        return "".join(self._parts)

    def emit(self, text: str, *, kind: str, level: int | None = None) -> None:
        text = text.strip()
        if not text:
            return
        start = self._bytes
        byte_length = len(text.encode("utf-8"))
        self._parts.append(text)
        self._parts.append("\n")
        self._bytes += byte_length + 1
        self.blocks.append(ExtractedBlock(kind=kind, text=text, byte_span=(start, start + byte_length), level=level))


class _ChapterWalker:
    """The hardened event walk over one spine XHTML chapter, feeding the shared layer."""

    def __init__(self, layer: _LayerBuilder) -> None:
        self._layer = layer
        self._skip = 0
        # Table state (the DOCX convention): one block per outermost row, cells joined.
        self._table_depth = 0
        self._cell_paras: list[str] = []
        self._row_cells: list[str] = []

    def parse(self, xml_bytes: bytes, label: str) -> None:
        for event, elem in _hardened_iterparse(xml_bytes, label):
            # The default XML parser drops comments and PIs, so elem.tag is always a str here.
            local = _local(elem.tag)
            if event == "start":
                if local in _SKIP_SUBTREES:
                    self._skip += 1
                elif self._skip == 0 and local == "table":
                    self._table_depth += 1
                continue
            if local in _SKIP_SUBTREES:
                self._skip -= 1
                elem.clear()
                continue
            if self._skip > 0:
                continue
            if local == "table":
                self._table_depth -= 1
            elif local in _CELL_TAGS:
                self._end_cell()
            elif local == "tr":
                self._end_row()
            elif local in _BLOCK_TAGS:
                self._end_block(local, elem)
                elem.clear()

    def _end_block(self, local: str, elem: ET.Element) -> None:
        text = _text_content(elem)
        if self._table_depth > 0:
            if text.strip():
                self._cell_paras.append(text.strip())
            return
        if local.startswith("h") and local[1:].isdigit():
            self._layer.emit(text, kind="heading", level=int(local[1]))
        elif local == "pre":
            self._layer.emit(text, kind="code")
        else:
            self._layer.emit(text, kind="paragraph")

    def _end_cell(self) -> None:
        self._row_cells.append(" ".join(self._cell_paras))
        self._cell_paras = []

    def _end_row(self) -> None:
        row = end_table_row(self._table_depth, self._row_cells)
        if row is None:
            return  # nested-table rows degrade into the containing cell's content (shared convention)
        self._row_cells = []
        self._layer.emit(row, kind="paragraph")


def _package_document(archive: SafeZipArchive) -> str:
    """Locate the OPF package document through `META-INF/container.xml` (the fixed entry point)."""
    if _CONTAINER_PATH not in archive.names():
        raise InvalidValue(f"archive rejected: the EPUB container has no {_CONTAINER_PATH}")
    opf_path: str | None = None
    for event, elem in _hardened_iterparse(archive.read(_CONTAINER_PATH), _CONTAINER_PATH):
        if event == "end" and isinstance(elem.tag, str) and _local(elem.tag) == "rootfile":
            full_path = elem.get("full-path")
            if full_path and opf_path is None:
                opf_path = full_path
    if opf_path is None:
        raise InvalidValue("archive rejected: META-INF/container.xml names no rootfile")
    if opf_path not in archive.names():
        raise InvalidValue(f"archive rejected: package document {opf_path!r} not found in the container")
    return opf_path


def _manifest_and_spine(archive: SafeZipArchive, opf_path: str) -> tuple[dict[str, tuple[str, str]], list[str]]:
    """The package's item map (id → href, media-type) and the authoritative spine order."""
    manifest: dict[str, tuple[str, str]] = {}
    spine: list[str] = []
    for event, elem in _hardened_iterparse(archive.read(opf_path), opf_path):
        if event != "end" or not isinstance(elem.tag, str):
            continue
        local = _local(elem.tag)
        if local == "item" and elem.get("id") and elem.get("href") is not None:
            manifest[elem.get("id", "")] = (elem.get("href", ""), elem.get("media-type") or "")
        elif local == "itemref" and elem.get("idref"):
            spine.append(elem.get("idref", ""))
    return manifest, spine


class EpubExtractor:
    """EPUB container in, validated canonical document out — bounded at every step (ADR 0023)."""

    def __init__(self, config: PipelineConfig | None = None, limits: ArchiveLimits | None = None) -> None:
        self._config = config if config is not None else PipelineConfig()
        self._limits = limits

    def extract(self, data: bytes, content_type: str = EPUB_CONTENT_TYPE) -> PipelineResult:
        """Extract one EPUB container into a validated canonical document plus its pipeline report."""
        normalized = assert_ingestible_content_type(content_type)
        if normalized != EPUB_CONTENT_TYPE:
            raise InvalidValue(f"content type {content_type!r} is not the EPUB media type")
        archive = safe_zip(data, self._limits)
        names = archive.names()
        if _ENCRYPTION_PATH in names:
            raise InvalidValue(
                f"archive rejected: {_ENCRYPTION_PATH} present; DRM-protected content is refused, not partially read"
            )
        opf_path = _package_document(archive)
        manifest, spine = _manifest_and_spine(archive, opf_path)
        base_dir = posixpath.dirname(opf_path)
        layer = _LayerBuilder()
        unsupported: list[str] = []
        broken_chapters: list[int] = []
        for idref in spine:
            self._ingest_spine_item(archive, idref, manifest.get(idref), base_dir, layer, unsupported, broken_chapters)
        return build_document_from_blocks(
            layer.text,
            layer.blocks,
            self._config,
            unsupported_parts=tuple(unsupported),
            broken_chapters=len(broken_chapters),
        )

    def _ingest_spine_item(
        self,
        archive: SafeZipArchive,
        idref: str,
        item: tuple[str, str] | None,
        base_dir: str,
        layer: _LayerBuilder,
        unsupported: list[str],
        broken_chapters: list[int],
    ) -> None:
        """One spine item in: ingest it as XHTML or record the safe partial state (ADR 0023 D5)."""
        if item is None:
            unsupported.append(f"spine:{idref}")
            return
        href, media_type = item
        kind, name = _resolve_href(base_dir, href)
        if kind == "remote":
            unsupported.append(href.strip())  # never fetched: recorded where it pointed, nothing more
            return
        if kind == "empty" or name is None:
            unsupported.append(f"spine:{idref}")
            return
        if name not in archive.names():
            unsupported.append(name)
            return
        if media_type != _XHTML_MEDIA_TYPE:
            unsupported.append(name)
            return
        try:
            _ChapterWalker(layer).parse(archive.read(name), name)
        except InvalidValue:
            # Finding 15 (round 3): a broken chapter is its own reported outcome (the report
            # counts it) — never just another unsupported part while the book continues.
            unsupported.append(name)  # safe partial state, the book continues
            broken_chapters.append(1)


__all__ = ["EpubExtractor"]
