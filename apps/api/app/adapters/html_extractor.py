"""Sanitized-HTML extraction (package F4-01, ADR 0021).

Two independent passes over the original, in this order:

1. **Sanitize** — nh3 with a strict allowlist. This pass decides what HTML *may* exist; its output
   is not stored. A sanitizer-verdict pass exists so that a malformed or hostile document fails
   loudly at ingestion time instead of producing surprising text later.
2. **Walk** — a stdlib `HTMLParser` over the *original*, collecting one block per readable element
   with a per-character map to the original bytes. Tags, attributes, script/style bodies, and
   entities are never content: every stored character points at the source bytes it stands for,
   and token spans land on the words a reader actually reads.

The walker tracks its own byte cursor instead of the parser's reported positions: it consumes the
exact source width of every construct (tags via ``get_starttag_text()``, references via their
literal form, data via the chunk's UTF-8 length), so provenance stays monotonic and exact for
well-formed input — and still a valid, clamped map for malformed input.
"""

from __future__ import annotations

import html as html_module
from html.parser import HTMLParser

import nh3

from app.domain.ingestion import HTML_CONTENT_TYPE, TXT_CONTENT_TYPE
from app.domain.normalization import NormalizedText, normalize
from app.domain.pipeline import ExtractedBlock, PipelineConfig, PipelineResult, build_document_from_blocks

# Subtrees whose entire content is machinery, not document: their text never becomes a block.
_SKIPPED_SUBTREES = frozenset({"script", "style", "head", "iframe", "object", "svg", "template", "noscript"})

# Elements that open a readable block. Inline elements (a, em, strong, span) flow into the block
# their text lands in; block closes flush the buffer (ADR 0021: structure beyond headings flattens).
_BLOCK_TAGS = frozenset(
    {"p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote", "pre", "td", "th", "figcaption", "dd", "dt"}
)

# Sanitizer allowlist (ADR 0021 decision 3): text-bearing tags, minimal attributes, http(s) URLs.
_SANITIZE_TAGS = frozenset(
    {
        "p",
        "br",
        "hr",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "em",
        "strong",
        "span",
        "blockquote",
        "ul",
        "ol",
        "li",
        "code",
        "pre",
        "table",
        "thead",
        "tbody",
        "tr",
        "td",
        "th",
        "a",
        "img",
        "figure",
        "figcaption",
        "dl",
        "dt",
        "dd",
    }
)
_SANITIZE_ATTRIBUTES = {"a": {"href", "title"}, "img": {"src", "alt"}, "td": {"colspan", "rowspan"}}
_SANITIZE_URL_SCHEMES = frozenset({"http", "https"})

_Heading = tuple  # (tag, text, char_sources, start, end)


class _SpanWalker(HTMLParser):
    """Walk the original HTML, collecting one extracted block per readable element (ADR 0021).

    The walker is deliberately separate from the sanitizer: the sanitizer decides what *may* exist,
    the walker decides where it *was*. Its output is per-character provenance over the original; any
    active content it meets is dropped by the skip list, never stored.
    """

    def __init__(self, original_length: int, source_bytes: bytes) -> None:
        super().__init__(convert_charrefs=False)
        self._original_length = original_length
        self._source_bytes = source_bytes
        self._cursor = 0  # next unconsumed byte offset in the original
        self.blocks: list[_Heading] = []  # (tag, text, char sources, start, end)
        self._skip_depth = 0
        self._buffer: list[str] = []
        self._char_sources: list[tuple[int, int]] = []
        self._block_start: int | None = None
        self._current_tag = ""

    # -- buffer helpers ---------------------------------------------------------------

    def _consume(self, source_width: int) -> None:
        self._cursor = min(self._original_length, self._cursor + max(source_width, 0))

    def _append(self, text: str, source_start: int, source_end: int) -> None:
        """Append text whose whole original material is [source_start, source_end).

        The output may shrink the source (a decoded reference) or pass it through literally (an
        unknown reference). Either way every output character gets a disjoint slice of the source
        span, so per-character provenance stays monotonic and non-overlapping — the invariant the
        shared tokenizer's NormalizedText enforces.
        """
        if self._skip_depth > 0 or not text:
            return
        self._buffer.append(text)
        count = len(text)
        width = max(source_end - source_start, count)
        step = width / count
        for index in range(count):
            begin = source_start + int(index * step)
            finish = source_start + int((index + 1) * step)
            self._char_sources.append((begin, max(finish, begin + 1)))

    def _append_data(self, data: str, start: int) -> None:
        """Append a raw data chunk, giving every character its own contiguous byte range."""
        if self._skip_depth > 0 or not data:
            return
        self._buffer.append(data)
        cursor = start
        for char in data:
            length = len(char.encode("utf-8"))
            self._char_sources.append((cursor, cursor + length))
            cursor += length

    def _flush_block(self) -> None:
        text = "".join(self._buffer)
        sources = list(self._char_sources)
        stripped = text.strip()
        if self._block_start is not None and stripped and sources:
            lead = len(text) - len(text.lstrip())
            trail = len(text) - len(text.rstrip())
            trimmed = sources[lead : len(sources) - trail] if trail else sources[lead:]
            end = max(stop for _, stop in trimmed)
            self.blocks.append((self._current_tag, stripped, trimmed, trimmed[0][0], end))
        self._buffer, self._char_sources, self._block_start, self._current_tag = [], [], None, ""

    # -- parser hooks -----------------------------------------------------------------

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIPPED_SUBTREES:
            self._skip_depth += 1
        if self._skip_depth == 0 and tag in _BLOCK_TAGS and self._block_start is None:
            self._block_start = self._cursor
            self._current_tag = tag
        raw = self.get_starttag_text() or f"<{tag}>"
        self._consume(len(raw.encode("utf-8")))
        if tag == "br" and self._skip_depth == 0:
            self._append(" ", self._cursor - len(raw.encode("utf-8")), self._cursor)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        raw = self.get_starttag_text() or f"<{tag}/>"
        if self._skip_depth == 0 and tag in _BLOCK_TAGS and self._block_start is None:
            self._block_start = self._cursor
            self._current_tag = tag
        if tag == "br" and self._skip_depth == 0:
            self._append(" ", self._cursor, self._cursor + len(raw.encode("utf-8")))
        self._consume(len(raw.encode("utf-8")))

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIPPED_SUBTREES:
            self._skip_depth = max(0, self._skip_depth - 1)
        if self._skip_depth == 0 and tag in _BLOCK_TAGS and self._block_start is not None:
            self._flush_block()
        # Consume the tag's actual width, not the constructed one: whitespace variants like
        # `</h1 >` would drift the cursor and every later provenance offset (cleanup P2 item 14).
        try:
            end = self._source_bytes.index(b">", self._cursor) + 1
        except ValueError:
            end = self._cursor + len(f"</{tag}>".encode())
        self._consume(end - self._cursor)

    def handle_data(self, data: str) -> None:
        self._append_data(data, self._cursor)
        self._consume(len(data.encode("utf-8")))

    def handle_entityref(self, name: str) -> None:
        start = self._cursor
        self._append(html_module.unescape(f"&{name};"), start, start + len(f"&{name};"))
        self._consume(len(f"&{name};"))

    def handle_charref(self, name: str) -> None:
        start = self._cursor
        self._append(html_module.unescape(f"&#{name};"), start, start + len(f"&#{name};"))
        self._consume(len(f"&#{name};"))

    def handle_comment(self, data: str) -> None:
        self._consume(len(f"<!--{data}-->".encode()))

    def handle_decl(self, decl: str) -> None:
        self._consume(len(f"<!{decl}>".encode()))

    def handle_pi(self, data: str) -> None:
        self._consume(len(f"<?{data}>".encode()))

    def unknown_decl(self, data: str) -> None:
        self._consume(len(f"<![CDATA[{data}]]>".encode()))


def _char_byte_index(block_text: str) -> list[int]:
    """Byte offset of every character in the block text (cumulative UTF-8 lengths)."""
    offsets: list[int] = []
    total = 0
    for char in block_text:
        offsets.append(total)
        total += len(char.encode("utf-8"))
    return offsets


def _provenance(text: str, char_sources: list[tuple[int, int]]) -> NormalizedText:
    """Build a NormalizedText whose provenance points into the ORIGINAL, per character.

    The normalization pass works on the block text (its own ranges index that buffer); this maps
    each normalized character through the walker's per-character source ranges, which are already
    absolute offsets into the original — ready for the shared tokenizer.
    """
    normalized, _ = normalize(text)
    char_offsets = _char_byte_index(text)

    def char_index_of(byte_offset: int) -> int:
        # The character that owns a byte offset: the last one starting at or before it.
        index = 0
        for position, offset in enumerate(char_offsets):
            if offset <= byte_offset:
                index = position
            else:
                break
        return index

    starts: list[int] = []
    ends: list[int] = []
    for begin, finish in zip(normalized.byte_starts, normalized.byte_ends, strict=True):
        first = char_sources[char_index_of(begin)]
        last = char_sources[char_index_of(max(begin, finish - 1))]
        starts.append(first[0])
        ends.append(max(first[1], last[1]))
    return NormalizedText(
        text=normalized.text,
        byte_starts=tuple(starts),
        byte_ends=tuple(ends),
        original_byte_length=max((end for _, end in char_sources), default=0),
    )


class HtmlExtractor:
    """Sanitized-HTML extraction: HTML text in, validated canonical document out (ADR 0021)."""

    def __init__(self, config: PipelineConfig | None = None) -> None:
        self._config = config if config is not None else PipelineConfig()

    def extract(self, text: str, content_type: str = TXT_CONTENT_TYPE) -> PipelineResult:
        """Turn declared HTML into a validated canonical document; anything else is refused."""
        normalized_type = content_type.split(";", 1)[0].strip().lower()
        if normalized_type != HTML_CONTENT_TYPE:
            raise ValueError(f"the HTML extractor accepts content type text/html only (declared {content_type!r})")

        # The sanitizer verdict comes first: what it refuses is refused, everywhere. The Cleaner
        # strips disallowed tags (script/style content entirely) and protocol-filters URLs; its
        # output is not stored — the walk below reads the original — but a configuration mismatch
        # between the two passes must fail loudly here, before anything reaches a node.
        nh3.Cleaner(
            tags=_SANITIZE_TAGS,
            attributes=_SANITIZE_ATTRIBUTES,
            url_schemes=_SANITIZE_URL_SCHEMES,
            clean_content_tags=frozenset({"script", "style"}),
        ).clean(text)

        walker = _SpanWalker(len(text.encode("utf-8")), text.encode("utf-8"))
        walker.feed(text)
        walker.close()

        blocks: list[ExtractedBlock] = []
        sources: dict[int, NormalizedText] = {}
        heading_levels = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}
        for tag, block_text, char_sources, block_start, block_end in walker.blocks:
            level = heading_levels.get(tag)
            blocks.append(
                ExtractedBlock(
                    kind="heading" if level else "paragraph",
                    text=block_text,
                    byte_span=(block_start, block_end),
                    level=level,
                )
            )
            sources[len(blocks) - 1] = _provenance(block_text, char_sources)

        return build_document_from_blocks(
            text,
            blocks,
            self._config,
            paragraph_sources=sources,
        )
