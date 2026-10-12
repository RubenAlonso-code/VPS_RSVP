"""Enriched Markdown export of canonical documents (package F2-04).

A pure function over the canonical model: `CanonicalDocument` in, Markdown text out. The renderer
is deliberately boring — it writes structure (headings, lists, quotes, fences, tables) and escapes
everything that could turn text into markup, because the export's contract is that it contains no
active content by construction:

- text is escaped for HTML-significant sequences (`<`, `>`, `&`) and for the Markdown control
  characters that could start emphasis, links, or images (`*`, `_`, `` ` ``, `[`, `]`, `!`),
- URLs do not exist in the source model, so no link target is ever emitted — image nodes render
  their alt text as a visible placeholder, never a fetchable reference,
- unsupported nodes render as visible placeholders with their reason, so a reader always sees that
  something was not represented (the plan's "unsupported nodes remain visible"),
- page breaks render as a horizontal rule with a page marker.

Treat the *result* as untrusted at render time anyway: a Markdown renderer that interprets raw
HTML must still sanitize. This module guarantees the export gives such a renderer nothing active
to find; it does not guarantee anything about other renderers' inputs.
"""

from __future__ import annotations

import re

from app.domain.canonical import (
    CanonicalDocument,
    CanonicalNode,
    CodeBlockNode,
    FootnoteNode,
    HeadingNode,
    ImageNode,
    OrderedListNode,
    PageBreakNode,
    ParagraphNode,
    QuoteNode,
    TableNode,
    UnorderedListNode,
    UnsupportedNode,
)

__all__ = ["export_markdown", "safe_content_filename"]

# Characters that Markdown (or its HTML pass-through) would treat as structure when they are
# content. Escaped with backslashes where Markdown supports it; `<`, `>`, `&` use HTML entities
# because backslash escapes do not survive an HTML interpretation.
_HTML_ENTITIES = {"<": "&lt;", ">": "&gt;", "&": "&amp;"}
_MARKDOWN_ESCAPES = "*_`[]!"

_ESCAPE_PATTERN = re.compile(r"[<>&*_`\[\]!]")


def _escape(text: str) -> str:
    """Return text with every markup-significant character neutralized."""

    def _replace(match: re.Match[str]) -> str:
        char = match.group(0)
        return _HTML_ENTITIES.get(char, f"\\{char}")

    return _ESCAPE_PATTERN.sub(_replace, text)


def _inline_children(nodes: tuple[CanonicalNode, ...]) -> str:
    """Render nested paragraphs (list items, table cells) as one inline run."""
    return " ".join(_escape(node.normalized_text) for node in nodes if node.normalized_text)


def _children_of(node: CanonicalNode) -> tuple[CanonicalNode, ...]:
    """A node's children, or the empty tuple for leaf types the model keeps child-free."""
    return getattr(node, "children", ())


def _render_list_item(item: CanonicalNode, prefix: str) -> list[str]:
    # The model types list children as the full node union; the constructor restricts what can
    # actually occur, and the getattr dance keeps the strict checker honest about leaf nodes.
    children = _children_of(item)
    lines = [f"{prefix} {_inline_children(children) or '(empty item)'}"]
    # Nested lists under the item indent by the prefix width, keeping the tree honest in text form.
    indent = " " * len(prefix) + " "
    for child in children:
        if isinstance(child, OrderedListNode):
            for position, nested in enumerate(child.children, start=1):
                lines.extend(_render_list_item(nested, f"{indent}{position}."))
        elif isinstance(child, UnorderedListNode):
            for nested in child.children:
                lines.extend(_render_list_item(nested, f"{indent}-"))
    return lines


def _render_node(node: CanonicalNode) -> list[str]:
    """Render one top-level node as a block: a list of lines without trailing blanks."""
    match node:
        case HeadingNode():
            return [f"{'#' * node.level} {_escape(node.normalized_text)}"]
        case ParagraphNode():
            return [_escape(node.normalized_text)]
        case QuoteNode():
            return [f"> {_escape(node.normalized_text)}"]
        case CodeBlockNode():
            fence = "```"
            info = _escape(node.code_language or "")
            # Code content is escaped too: a fence makes it literal for a compliant renderer, but
            # this export's contract is that no renderer — compliant or not — can find active
            # content in it. Verbatim fidelity yields to the no-active-content guarantee.
            return [f"{fence}{info}", _escape(node.normalized_text), fence]
        case OrderedListNode():
            lines: list[str] = []
            for position, item in enumerate(node.children, start=1):
                lines.extend(_render_list_item(item, f"{position}."))
            return lines
        case UnorderedListNode():
            lines = []
            for item in node.children:
                lines.extend(_render_list_item(item, "-"))
            return lines
        case TableNode():
            rows = _children_of(node)
            if not rows:
                return []
            header = _children_of(rows[0])
            lines = [
                "| " + " | ".join(_inline_children(_children_of(cell)) for cell in header) + " |",
                "| " + " | ".join("---" for _ in header) + " |",
            ]
            for row in rows[1:]:
                lines.append(
                    "| " + " | ".join(_inline_children(_children_of(cell)) for cell in _children_of(row)) + " |"
                )
            return lines
        case ImageNode():
            # No URL channel exists in the model: the alt text is the placeholder, visibly marked.
            return [f"[image: {_escape(node.alt)}]"]
        case FootnoteNode():
            return [f"[^{_escape(node.marker)}] {_escape(node.normalized_text)}"]
        case PageBreakNode():
            return ["---", "<!-- page break -->", "---"]
        case UnsupportedNode():
            return [f"> [unsupported content: {node.reason.value}] {_escape(node.note)}"]
        case _:  # pragma: no cover - the union is closed; a new member must be handled here
            raise ValueError(f"cannot render node type {getattr(node, 'type', '?')} as Markdown")


def export_markdown(document: CanonicalDocument, *, title: str | None = None) -> str:
    """Render one canonical version as enriched Markdown.

    `title`, when given, becomes an H1 preamble — the document's stored title, not content the
    pipeline parsed, so it is escaped like everything else. Blocks are separated by blank lines and
    the output ends with exactly one newline.
    """
    blocks: list[list[str]] = []
    if title:
        blocks.append([f"# {_escape(title)}"])
    for node in document.nodes:
        rendered = _render_node(node)
        if rendered:
            blocks.append(rendered)
    return "\n\n".join("\n".join(block) for block in blocks) + "\n"


# RFC 6266/5987 filename policy: strip everything a Content-Disposition header cannot carry safely
# — control characters, quotes, path separators, and trailing dots/spaces — and bound the length so
# the header cannot be used to smuggle structure.
_UNSAFE_FILENAME = re.compile(r'[\x00-\x1f\x7f"/\\<>:|?*]')


def safe_content_filename(title: str, *, fallback: str = "export", extension: str = "md") -> str:
    """Return a content-disposition-safe filename derived from a document title.

    Control characters, quotes, and path separators are removed, the result is trimmed and bounded,
    and an empty result falls back to `fallback`. The extension is always appended by this function,
    never taken from the title.
    """
    cleaned = _UNSAFE_FILENAME.sub("", title).strip(" .")
    cleaned = cleaned[:100].strip(" .") or fallback
    return f"{cleaned}.{extension}"
