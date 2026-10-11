#!/usr/bin/env python3
"""Regenerate the golden canonical fixtures (package F2-01).

Writes, deterministically:

- apps/api/tests/fixtures/canonical/example-minimal.json   — smallest valid canonical document
- apps/api/tests/fixtures/canonical/example-rich.json      — every node type, nested list, table,
  code block, footnote, page break, unsupported block, tokens, per-node language override
- apps/api/tests/fixtures/canonical/schema-v1.json         — the exported JSON Schema, pinned
- apps/api/tests/fixtures/canonical/ts-mirror-signature.txt — the structural signature the hand-mirrored
  TypeScript types (packages/contracts/generated/canonical.d.ts) must match

Usage (from the repository root, with the API dependencies installed):

    PYTHONPATH=apps/api .venv/bin/python scripts/generate_canonical_fixtures.py

The rich fixture's `original` is the UTF-8 text the fixture's spans point into; the generator asserts
every node's original_text is exactly the bytes its span covers before writing anything, so the
golden payload cannot ship internally inconsistent.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

API_ROOT = Path(__file__).resolve().parents[1] / "apps" / "api"
sys.path.insert(0, str(API_ROOT))

from app.domain.canonical import (  # noqa: E402
    CanonicalDocument,
    CanonicalToken,
    CodeBlockNode,
    FootnoteNode,
    HeadingNode,
    ImageNode,
    ListItemNode,
    NodeType,
    OrderedListNode,
    PageBreakNode,
    ParagraphNode,
    QuoteNode,
    SourceSpan,
    TableCellNode,
    TableNode,
    TableRowNode,
    UnorderedListNode,
    UnsupportedNode,
    UnsupportedReason,
    assign_stable_ids,
    export_json_schema,
    iter_nodes,
)

FIXTURES = API_ROOT / "tests" / "fixtures" / "canonical"

MINIMAL_ORIGINAL = "Hello, canonical world."


def build_minimal() -> CanonicalDocument:
    """One paragraph, no tokens: the smallest document every consumer must handle."""
    span = SourceSpan(start=0, end=len(MINIMAL_ORIGINAL.encode("utf-8")))
    paragraph = ParagraphNode(
        type=NodeType.PARAGRAPH,
        stable_id="",
        ordinal=0,
        span=span,
        original_text=MINIMAL_ORIGINAL,
        normalized_text=MINIMAL_ORIGINAL,
    )
    return CanonicalDocument(
        schema_version=1,
        language="en",
        original_length=span.end,
        nodes=assign_stable_ids((paragraph,)),
    )


class _Blocks:
    """Accumulates the rich document's original text and byte spans in lockstep."""

    def __init__(self) -> None:
        self._parts: list[str] = []
        self._length = 0

    def add(self, text: str, separator: str = "\n\n") -> SourceSpan:
        """Append `text` and return the byte span it now occupies in the accumulated original."""
        if self._parts:
            self._parts.append(separator)
            self._length += len(separator.encode("utf-8"))
        start = self._length
        self._parts.append(text)
        self._length += len(text.encode("utf-8"))
        return SourceSpan(start=start, end=self._length)

    @property
    def original(self) -> str:
        return "".join(self._parts)

    @property
    def original_length(self) -> int:
        return self._length


def _normalized(text: str) -> str:
    return " ".join(text.split())


def build_rich() -> tuple[CanonicalDocument, str]:
    """Every node type, plus tokens, a nested list, and a per-node language override."""
    blocks = _Blocks()
    nodes = []

    heading_span = blocks.add("The Canonical Content Model")
    nodes.append(
        HeadingNode(
            type=NodeType.HEADING,
            stable_id="",
            ordinal=0,
            span=heading_span,
            original_text="The Canonical Content Model",
            normalized_text="The Canonical Content Model",
            level=1,
        )
    )

    intro_text = "This paragraph introduces the canonical model."
    intro_span = blocks.add(intro_text)
    nodes.append(
        ParagraphNode(
            type=NodeType.PARAGRAPH,
            stable_id="",
            ordinal=1,
            span=intro_span,
            original_text=intro_text,
            normalized_text=_normalized(intro_text),
        )
    )

    first_text = "First ordered item"
    nested_text = "Nested bullet"
    second_text = "Second ordered item"
    list_text = f"{first_text}\n   - {nested_text}\n{second_text}"
    list_span = blocks.add(list_text)
    base = list_span.start
    first_start = base + list_text.index(first_text)
    nested_marker_start = base + list_text.index("- ")
    nested_start = base + list_text.index(nested_text)
    second_start = base + list_text.index(second_text)

    def _byte_width(text: str) -> int:
        return len(text.encode("utf-8"))

    nested_item = ListItemNode(
        type=NodeType.LIST_ITEM,
        stable_id="",
        ordinal=0,
        span=SourceSpan(start=nested_start, end=nested_start + _byte_width(nested_text)),
        original_text=nested_text,
        normalized_text=nested_text,
    )
    nested_list = UnorderedListNode(
        type=NodeType.UNORDERED_LIST,
        stable_id="",
        ordinal=0,
        span=SourceSpan(start=nested_marker_start, end=nested_item.span.end),
        original_text=f"- {nested_text}",
        normalized_text=nested_text,
        children=(nested_item,),
    )
    first_item = ListItemNode(
        type=NodeType.LIST_ITEM,
        stable_id="",
        ordinal=0,
        span=SourceSpan(start=first_start, end=first_start + _byte_width(first_text)),
        original_text=first_text,
        normalized_text=first_text,
        children=(nested_list,),
    )
    second_item = ListItemNode(
        type=NodeType.LIST_ITEM,
        stable_id="",
        ordinal=1,
        span=SourceSpan(start=second_start, end=second_start + _byte_width(second_text)),
        original_text=second_text,
        normalized_text=second_text,
    )
    nodes.append(
        OrderedListNode(
            type=NodeType.ORDERED_LIST,
            stable_id="",
            ordinal=2,
            span=list_span,
            original_text=list_text,
            normalized_text=f"{first_text} {nested_text} {second_text}",
            children=(first_item, second_item),
        )
    )

    quote_text = "A quoted line worth preserving."
    nodes.append(
        QuoteNode(
            type=NodeType.QUOTE,
            stable_id="",
            ordinal=3,
            span=blocks.add(quote_text),
            original_text=quote_text,
            normalized_text=_normalized(quote_text),
            language="en-GB",  # the per-node language override the schema must carry
        )
    )

    code_text = "def rsvp(words):\n    return words"
    nodes.append(
        CodeBlockNode(
            type=NodeType.CODE_BLOCK,
            stable_id="",
            ordinal=4,
            span=blocks.add(code_text),
            original_text=code_text,
            normalized_text=code_text,  # code is preserved verbatim, whitespace included
            code_language="python",
            fenced=True,
        )
    )

    table_text = "| Chair | Score |\n| Alpha | 9 |"
    table_span = blocks.add(table_text)
    head_text, row_text = table_text.split("\n")
    head_cells = ("Chair", "Score")
    row_cells = ("Alpha", "9")

    def _cell(text: str, ordinal: int, base: int) -> TableCellNode:
        offset = table_text.index(text, base)
        return TableCellNode(
            type=NodeType.TABLE_CELL,
            stable_id="",
            ordinal=ordinal,
            span=SourceSpan(start=table_span.start + offset, end=table_span.start + offset + len(text.encode("utf-8"))),
            original_text=text,
            normalized_text=text,
        )

    table = TableNode(
        type=NodeType.TABLE,
        stable_id="",
        ordinal=5,
        span=table_span,
        original_text=table_text,
        normalized_text=_normalized(table_text),
        children=(
            TableRowNode(
                type=NodeType.TABLE_ROW,
                stable_id="",
                ordinal=0,
                span=SourceSpan(start=table_span.start, end=table_span.start + len(head_text.encode("utf-8"))),
                original_text=head_text,
                normalized_text=_normalized(head_text),
                children=tuple(_cell(text, ordinal, 0) for ordinal, text in enumerate(head_cells)),
            ),
            TableRowNode(
                type=NodeType.TABLE_ROW,
                stable_id="",
                ordinal=1,
                span=SourceSpan(
                    start=table_span.start + len(head_text.encode("utf-8")) + 1,
                    end=table_span.end,
                ),
                original_text=row_text,
                normalized_text=_normalized(row_text),
                children=tuple(_cell(text, ordinal, len(head_text)) for ordinal, text in enumerate(row_cells)),
            ),
        ),
    )
    nodes.append(table)

    image_text = "Figure: a red dot"
    nodes.append(
        ImageNode(
            type=NodeType.IMAGE,
            stable_id="",
            ordinal=6,
            span=blocks.add(image_text),
            original_text=image_text,
            normalized_text=_normalized(image_text),
            alt="a red dot",
        )
    )

    footnote_text = "See the footnote marker [1]."
    nodes.append(
        FootnoteNode(
            type=NodeType.FOOTNOTE,
            stable_id="",
            ordinal=7,
            span=blocks.add(footnote_text),
            original_text=footnote_text,
            normalized_text=_normalized(footnote_text),
            marker="1",
        )
    )

    page_one_text = "Page one"
    page_two_text = "Page two"
    page_one_span = blocks.add(page_one_text)
    break_span = blocks.add("\f", separator="\n")
    page_two_span = blocks.add(page_two_text)
    nodes.append(
        ParagraphNode(
            type=NodeType.PARAGRAPH,
            stable_id="",
            ordinal=8,
            span=page_one_span,
            original_text=page_one_text,
            normalized_text=page_one_text,
        )
    )
    nodes.append(
        PageBreakNode(
            type=NodeType.PAGE_BREAK,
            stable_id="",
            ordinal=9,
            span=break_span,
            original_text="\f",
            normalized_text="\f",
        )
    )
    nodes.append(
        ParagraphNode(
            type=NodeType.PARAGRAPH,
            stable_id="",
            ordinal=10,
            span=page_two_span,
            original_text=page_two_text,
            normalized_text=page_two_text,
        )
    )

    unsupported_text = "PGP SIGNATURE BLOCK (binary content)"
    nodes.append(
        UnsupportedNode(
            type=NodeType.UNSUPPORTED,
            stable_id="",
            ordinal=11,
            span=blocks.add(unsupported_text),
            original_text=unsupported_text,
            normalized_text=unsupported_text,
            reason=UnsupportedReason.BINARY,
            note="detached signature block; not readable content",
        )
    )

    original = blocks.original
    original_length = blocks.original_length

    # Integrity before writing: every node's original_text is exactly the bytes its span covers.
    assigned = assign_stable_ids(tuple(nodes))
    for node in iter_nodes(assigned):
        covered = original.encode("utf-8")[node.span.start : node.span.end]
        message = f"span mismatch for {node.type.value}: {node.original_text!r}"
        assert covered.decode("utf-8") == node.original_text, message

    intro = assigned[1]
    assert isinstance(intro, ParagraphNode)
    tokens = []
    cursor = intro.span.start
    for ordinal, word in enumerate(intro.original_text.split(" ")):
        start = original.encode("utf-8").index(word.encode("utf-8"), cursor, intro.span.end)
        end = start + len(word.encode("utf-8"))
        cursor = end
        tokens.append(
            CanonicalToken(
                node_stable_id=intro.stable_id,
                ordinal=ordinal,
                span=SourceSpan(start=start, end=end),
                normalized_text=word,
            )
        )

    document = CanonicalDocument(
        schema_version=1,
        language="en",
        original_length=original_length,
        nodes=assigned,
        tokens=tuple(tokens),
    )
    return document, original


def _write_json(path: Path, payload: object) -> None:
    text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    path.write_text(text, encoding="utf-8")
    print(f"wrote {path} ({len(text.encode('utf-8'))} bytes)")


def render_ts_mirror_signature(schema: dict) -> str:
    """The structural signature the hand-mirrored TS types must match, one line per schema definition.

    Rendered from the exported JSON Schema so a schema change that adds a node variant or a required
    field changes this file, fails the drift test, and forces the TypeScript mirror to be updated in
    the same change.
    """
    lines = [
        "# Structural signature of the canonical JSON Schema (schema-v1.json).",
        "# packages/contracts/generated/canonical.d.ts must mirror exactly these definitions and",
        "# required fields. Regenerate with scripts/generate_canonical_fixtures.py after any",
        "# schema change, and update the TS mirror in the same commit.",
        "",
    ]
    for name in sorted(schema["$defs"]):  # type: ignore[index]
        definition = schema["$defs"][name]  # type: ignore[index]
        if "enum" in definition:
            members = ", ".join(definition["enum"])
            lines.append(f"enum {name}: {members}")
            continue
        properties = definition.get("properties", {})
        required = sorted(definition.get("required", []))
        discriminator = properties.get("type", {}).get("const")
        kind = "node" if discriminator is not None else "type"
        label = f"{kind} {name} ({discriminator})" if discriminator is not None else f"{kind} {name}"
        lines.append(f"{label}: {', '.join(required)}")
    return "\n".join(lines) + "\n"


def main() -> None:
    FIXTURES.mkdir(parents=True, exist_ok=True)

    minimal = build_minimal()
    rich, _original = build_rich()

    # Both golden payloads must survive their own round trip before they are written.
    for document in (minimal, rich):
        dumped = document.model_dump_json()
        assert dumped == CanonicalDocument.model_validate_json(dumped).model_dump_json()

    _write_json(FIXTURES / "example-minimal.json", json.loads(minimal.model_dump_json()))
    _write_json(FIXTURES / "example-rich.json", json.loads(rich.model_dump_json()))
    _write_json(FIXTURES / "schema-v1.json", export_json_schema())
    signature = render_ts_mirror_signature(export_json_schema())
    (FIXTURES / "ts-mirror-signature.txt").write_text(signature, encoding="utf-8")
    print(f"wrote {FIXTURES / 'ts-mirror-signature.txt'} ({len(signature.encode('utf-8'))} bytes)")


if __name__ == "__main__":
    main()
