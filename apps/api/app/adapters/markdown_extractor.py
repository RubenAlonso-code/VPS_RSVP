"""Markdown extraction (package F4-01, ADR 0021).

`markdown-it-py` parses CommonMark with GFM tables; `html: false` keeps raw HTML in the source as
visible text, never as markup the pipeline stores. Block tokens carry line maps, and a line→byte
table over the original turns them into byte spans. Structural containers (lists, quotes, tables)
flatten to paragraphs — the reading experience needs tokens, and the original bytes stay reachable
through the span. Inline markup degrades to its text: a link contributes its anchor text, an image
its alt text (both recorded VS2 limitations; the canonical model has no inline vocabulary).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from markdown_it import MarkdownIt
from markdown_it.token import Token

from app.domain.ingestion import TXT_CONTENT_TYPE
from app.domain.pipeline import ExtractedBlock, PipelineConfig, PipelineResult, build_document_from_blocks

_MARKDOWN_CONTENT_TYPE = "text/markdown"

_HEADING_TAGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}


def _byte_line_starts(text: str) -> list[int]:
    """Byte offset where each line starts; index i is line i, and one extra entry ends the document."""
    starts = [0]
    position = 0
    for character in text:
        position += len(character.encode("utf-8"))
        if character == "\n":
            starts.append(position)
    return starts


def _inline_text(children: Sequence[Token]) -> str:
    """Flatten inline tokens to their reading text (links → anchor text, images → alt text)."""
    parts: list[str] = []
    for token in children or []:
        if token.type in {"text", "code_inline", "html_inline"}:
            parts.append(token.content)
        elif token.type in {"softbreak", "hardbreak"}:
            parts.append(" ")
        elif token.type == "image":
            # VS2 limitation: the canonical model has no image node; the alt text is the content.
            parts.append(_inline_text(token.children or []))
        elif token.children is not None:
            parts.append(_inline_text(token.children))
    return "".join(parts)


class MarkdownExtractor:
    """CommonMark extraction: markdown text in, validated canonical document out (ADR 0021)."""

    def __init__(self, config: PipelineConfig | None = None) -> None:
        self._config = config if config is not None else PipelineConfig()
        # gfm-like enables tables and strikethrough; html:false keeps raw markup as visible text;
        # typographer/linkify stay off: no smart quotes, no URL rewriting, no network decisions.
        self._parser = MarkdownIt("gfm-like", {"html": False, "typographer": False, "linkify": False})

    def extract(self, text: str, content_type: str = TXT_CONTENT_TYPE) -> PipelineResult:
        """Turn markdown text into a validated canonical document plus its pipeline report."""
        if content_type.split(";", 1)[0].strip().lower() != _MARKDOWN_CONTENT_TYPE:
            raise ValueError(f"the markdown path accepts content type {_MARKDOWN_CONTENT_TYPE} only")
        return build_document_from_blocks(text, self._blocks(text), self._config)

    # ------------------------------------------------------------------ token walk

    def _blocks(self, text: str) -> list[ExtractedBlock]:
        starts = _byte_line_starts(text)
        total = len(text.encode("utf-8"))
        tokens = self._parser.parse(text)

        def span(token: Token) -> tuple[int, int]:
            if token.map is None:
                return (0, 0)
            begin, end = token.map  # lines, begin-inclusive / end-exclusive
            start = starts[min(begin, len(starts) - 1)]
            stop = starts[end] if end < len(starts) else total
            return (min(start, stop), max(start, stop))

        blocks: list[ExtractedBlock] = []
        index = 0
        while index < len(tokens):
            token = tokens[index]
            if token.type in {"heading_open", "paragraph_open"}:
                # markdown-it always emits the inline child right after an opening block token.
                inline = tokens[index + 1] if index + 1 < len(tokens) and tokens[index + 1].type == "inline" else None
                kind = "heading" if token.type == "heading_open" else "paragraph"
                blocks.append(
                    ExtractedBlock(
                        kind=kind,
                        text=_inline_text(inline.children or []).strip() if inline else "",
                        byte_span=span(token),
                        level=_HEADING_TAGS.get(token.tag, 6) if kind == "heading" else 0,
                    )
                )
                index += 3 if inline is not None else 1
                continue
            if token.type in {"bullet_list_open", "ordered_list_open"}:
                index = self._consume_list(tokens, index, span, blocks)
                continue
            if token.type == "blockquote_open":
                index = self._consume_container(tokens, index, "blockquote", span, blocks)
                continue
            if token.type == "table_open":
                index = self._consume_table(tokens, index, span, blocks)
                continue
            if token.type in {"fence", "code_block"}:
                blocks.append(
                    ExtractedBlock(
                        kind="code",
                        text=token.content.rstrip("\n"),
                        byte_span=span(token),
                        language=(token.info.strip() or None) if token.type == "fence" else None,
                    )
                )
                index += 1
                continue
            if token.type == "hr":
                blocks.append(ExtractedBlock(kind="page_break", text="", byte_span=span(token)))
                index += 1
                continue
            if token.type == "html_block":
                # html:false: the raw markup is literal text (escaped at render), never stored markup.
                blocks.append(ExtractedBlock(kind="paragraph", text=token.content.strip(), byte_span=span(token)))
                index += 1
                continue
            index += 1
        return blocks

    def _consume_list(
        self,
        tokens: list[Token],
        index: int,
        span: Callable[[Token], tuple[int, int]],
        blocks: list[ExtractedBlock],
    ) -> int:
        """Flatten one list to one paragraph per item (ADR 0021); returns the index past the list.

        A nested list is part of the item that contains it: item depth counts `list_item` pairs,
        and the walk ends at the matching `*_list_close` at depth zero.
        """
        item_opens = 0
        walk = index
        item_texts: list[str] = []
        item_span: tuple[int, int] | None = None
        while walk < len(tokens):
            token = tokens[walk]
            if token.type == "list_item_open":
                if item_opens == 0:
                    item_span = span(token)
                item_opens += 1
            elif token.type == "list_item_close":
                item_opens -= 1
                if item_opens == 0 and item_span is not None:
                    blocks.append(
                        ExtractedBlock(
                            kind="paragraph",
                            text=" ".join(part.strip() for part in item_texts if part.strip()),
                            byte_span=item_span,
                        )
                    )
                    item_texts = []
                    item_span = None
            elif token.type == "inline" and item_opens >= 1:
                item_texts.append(_inline_text(token.children or []))
            elif token.type in {"bullet_list_close", "ordered_list_close"} and item_opens == 0:
                return walk + 1
            walk += 1
        return walk

    def _consume_container(
        self,
        tokens: list[Token],
        index: int,
        open_type: str,
        span: Callable[[Token], tuple[int, int]],
        blocks: list[ExtractedBlock],
    ) -> int:
        """Flatten one container's inline content to a single paragraph; returns the index past it."""
        open_type = open_type if open_type.endswith("_open") else open_type + "_open"
        close_type = open_type.replace("_open", "_close")
        depth = 0
        walk = index
        close = len(tokens) - 1
        while walk < len(tokens):
            if tokens[walk].type == open_type:
                depth += 1
            elif tokens[walk].type == close_type:
                depth -= 1
                if depth == 0:
                    close = walk
                    break
            walk += 1
        text: list[str] = []
        for token in tokens[index + 1 : close]:
            if token.type == "inline":
                text.append(_inline_text(token.children or []))
        blocks.append(
            ExtractedBlock(
                kind="paragraph",
                text=" ".join(part.strip() for part in text if part.strip()),
                byte_span=span(tokens[index]),
            )
        )
        return close + 1

    def _consume_table(
        self,
        tokens: list[Token],
        index: int,
        span: Callable[[Token], tuple[int, int]],
        blocks: list[ExtractedBlock],
    ) -> int:
        """Flatten one table to one paragraph per row, cells joined with a separator (ADR 0021)."""
        walk = index
        close = len(tokens) - 1
        while walk < len(tokens):
            if tokens[walk].type == "table_close":
                close = walk
                break
            walk += 1
        current_row: list[str] = []
        row_span: tuple[int, int] | None = None
        for token in tokens[index + 1 : close]:
            if token.type == "tr_open":
                row_span = span(token)
            elif token.type == "tr_close" and row_span is not None:
                blocks.append(
                    ExtractedBlock(
                        kind="paragraph",
                        text=" · ".join(cell.strip() for cell in current_row if cell.strip()),
                        byte_span=row_span,
                    )
                )
                current_row = []
                row_span = None
            elif token.type == "inline":
                current_row.append(_inline_text(token.children or []))
        return close + 1
