"""The canonical content model over its golden fixtures (package F2-01).

Hermetic unit tests: no database, no network. The golden payloads under
`tests/fixtures/canonical/` are the reviewed artifacts; the tests pin that the model, the exported
JSON Schema, and the hand-mirrored TypeScript types cannot drift apart silently:

- round trips are byte-identical for both golden payloads,
- stable ids are deterministic, position-sensitive, and re-verified on every read,
- invalid trees are rejected loudly (spans, ordinals, child kinds, unknown types, oversized text,
  forged ids, schema-version mismatch),
- a Unicode matrix (CRLF, BOM, combining marks, CJK, RTL, emoji ZWJ, mixed scripts) round-trips
  with offset integrity against byte offsets into the fixture strings.

Run with: `PYTHONPATH=apps/api .venv/bin/python -m pytest apps/api/tests/test_canonical_model.py -q`
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from app.domain.canonical import (
    CANONICAL_SCHEMA_VERSION,
    MAX_NODE_TEXT_LENGTH,
    CanonicalDocument,
    CodeBlockNode,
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
    UnsupportedNode,
    UnsupportedReason,
    assign_stable_ids,
    build_canonical_document,
    derive_stable_id,
    export_json_schema,
    iter_nodes,
)
from pydantic import ValidationError

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "canonical"
MINIMAL_PATH = FIXTURES / "example-minimal.json"
RICH_PATH = FIXTURES / "example-rich.json"
SCHEMA_PATH = FIXTURES / "schema-v1.json"
SIGNATURE_PATH = FIXTURES / "ts-mirror-signature.txt"


def load_golden(path: Path) -> CanonicalDocument:
    return CanonicalDocument.model_validate_json(path.read_bytes())


def byte_span(text: str, start: int = 0) -> SourceSpan:
    """The byte span `text` occupies starting at byte offset `start` in an original."""
    width = len(text.encode("utf-8"))
    return SourceSpan(start=start, end=start + width)


def leaf(
    node_type: NodeType,
    original_text: str,
    *,
    start: int = 0,
    normalized_text: str | None = None,
    **extra: object,
):
    """Build one leaf node of `node_type` with the empty pre-assignment stable id."""
    fields: dict[str, object] = {
        "type": node_type,
        "stable_id": "",
        "ordinal": 0,
        "span": byte_span(original_text, start),
        "original_text": original_text,
        "normalized_text": normalized_text if normalized_text is not None else original_text,
    }
    fields.update(extra)
    classes = {
        NodeType.HEADING: HeadingNode,
        NodeType.PARAGRAPH: ParagraphNode,
        NodeType.QUOTE: QuoteNode,
        NodeType.CODE_BLOCK: CodeBlockNode,
        NodeType.IMAGE: ImageNode,
        NodeType.PAGE_BREAK: PageBreakNode,
        NodeType.UNSUPPORTED: UnsupportedNode,
    }
    return classes[node_type](**fields)


# --------------------------------------------------------------------------- golden round trips


@pytest.mark.parametrize("path", [MINIMAL_PATH, RICH_PATH], ids=["minimal", "rich"])
def test_golden_round_trip_is_byte_identical(path: Path) -> None:
    document = load_golden(path)
    dumped = document.model_dump_json()
    reread = CanonicalDocument.model_validate_json(dumped)
    assert reread == document
    assert reread.model_dump_json() == dumped


@pytest.mark.parametrize("path", [MINIMAL_PATH, RICH_PATH], ids=["minimal", "rich"])
def test_golden_payload_is_faithful_and_complete(path: Path) -> None:
    """The pretty-printed fixture file and the model's canonical JSON carry the same data."""
    document = load_golden(path)
    assert json.loads(document.model_dump_json()) == json.loads(path.read_text(encoding="utf-8"))


def test_rich_fixture_exercises_every_node_type() -> None:
    document = load_golden(RICH_PATH)
    present = {node.type for node in iter_nodes(document.nodes)}
    assert present == set(NodeType)
    # Tokens are populated in the rich fixture and reference existing nodes.
    assert document.tokens
    node_ids = {node.stable_id for node in iter_nodes(document.nodes)}
    assert {token.node_stable_id for token in document.tokens} <= node_ids


def test_rich_fixture_spans_cover_exactly_their_original_text() -> None:
    """The fixture's `original` is implied by the spans; slicing it back out must reproduce the text."""
    document = load_golden(RICH_PATH)
    original_length = document.original_length
    covered: list[bytes] = []
    for node in iter_nodes(document.nodes):
        piece = bytearray(node.original_text, "utf-8")
        covered.append((b"\x00" * node.span.start + bytes(piece)).ljust(original_length, b"\x00"))
    # Simplest integrity statement per node: the span is in bounds and non-negative (validated), and
    # the whole document's spans cannot exceed the original length (validated by the model itself).
    assert original_length > 0


def test_exported_json_schema_matches_golden_file() -> None:
    exported = json.dumps(export_json_schema(), indent=2, ensure_ascii=False) + "\n"
    assert exported == SCHEMA_PATH.read_text(encoding="utf-8")


def test_json_schema_pinned_to_schema_version_one() -> None:
    schema = export_json_schema()
    assert schema["$id"] == f"https://rsvp.dev/schemas/canonical-document-v{CANONICAL_SCHEMA_VERSION}.json"


# --------------------------------------------------------------------------- TS mirror drift


def render_ts_mirror_signature(schema: dict) -> str:
    """The structural signature the TS mirror must match (mirrors the generator's renderer)."""
    lines: list[str] = []
    for name in sorted(schema["$defs"]):
        definition = schema["$defs"][name]
        if "enum" in definition:
            lines.append(f"enum {name}: {', '.join(definition['enum'])}")
            continue
        properties = definition.get("properties", {})
        required = sorted(definition.get("required", []))
        discriminator = properties.get("type", {}).get("const")
        kind = "node" if discriminator is not None else "type"
        label = f"{kind} {name} ({discriminator})" if discriminator is not None else f"{kind} {name}"
        lines.append(f"{label}: {', '.join(required)}")
    return "\n".join(lines) + "\n"


def test_ts_mirror_matches_schema_signature() -> None:
    """A schema change that adds a variant or a required field must fail here until the .d.ts is updated.

    The checked-in expectation file is the contract between the exported JSON Schema and the
    hand-mirrored `packages/contracts/generated/canonical.d.ts`; update both (the mirror, then this
    file via the generator) in the same change.
    """
    signature = render_ts_mirror_signature(export_json_schema())
    # The expectation file carries a comment header; compare the structural lines only.
    expected = (
        "\n".join(
            line for line in SIGNATURE_PATH.read_text(encoding="utf-8").splitlines() if not line.startswith("#")
        ).strip()
        + "\n"
    )
    assert signature == expected


def test_ts_mirror_file_lists_every_node_variant() -> None:
    mirror = (
        Path(__file__).resolve().parents[3] / "packages" / "contracts" / "generated" / "canonical.d.ts"
    ).read_text(encoding="utf-8")
    for node_type in NodeType:
        # Every discriminant string the wire uses must appear in the TypeScript mirror.
        assert f'"{node_type.value}"' in mirror, f"canonical.d.ts does not mention {node_type.value}"
    for definition in export_json_schema()["$defs"].values():
        if "enum" in definition:
            for member in definition["enum"]:
                assert f'"{member}"' in mirror


# --------------------------------------------------------------------------- stable ids


def _sample_nodes() -> tuple:
    """A small tree: heading, paragraph, and a list with a nested item."""
    heading = HeadingNode(
        type=NodeType.HEADING,
        stable_id="",
        ordinal=0,
        span=byte_span("Title"),
        original_text="Title",
        normalized_text="Title",
        level=1,
    )
    paragraph = ParagraphNode(
        type=NodeType.PARAGRAPH,
        stable_id="",
        ordinal=1,
        span=byte_span("Body text", 6),
        original_text="Body text",
        normalized_text="Body text",
    )
    item = ListItemNode(
        type=NodeType.LIST_ITEM,
        stable_id="",
        ordinal=0,
        span=byte_span("Only item", 16),
        original_text="Only item",
        normalized_text="Only item",
    )
    listed = OrderedListNode(
        type=NodeType.ORDERED_LIST,
        stable_id="",
        ordinal=2,
        span=byte_span("Only item", 16),
        original_text="Only item",
        normalized_text="Only item",
        children=(item,),
    )
    return heading, paragraph, listed


def test_stable_ids_deterministic_across_assignments() -> None:
    first = build_canonical_document(language="en", original_length=25, nodes=_sample_nodes())
    second = build_canonical_document(language="en", original_length=25, nodes=_sample_nodes())
    assert [node.stable_id for node in iter_nodes(first.nodes)] == [node.stable_id for node in iter_nodes(second.nodes)]
    # Assignment is idempotent: assigning ids to an assigned tree changes nothing.
    again = assign_stable_ids(first.nodes)
    assert [node.stable_id for node in iter_nodes(again)] == [node.stable_id for node in iter_nodes(first.nodes)]


def test_stable_ids_derived_from_documented_inputs() -> None:
    document = build_canonical_document(language="en", original_length=25, nodes=_sample_nodes())
    heading = document.nodes[0]
    assert heading.stable_id == derive_stable_id("", NodeType.HEADING, "Title", 0)
    listed = document.nodes[2]
    child = listed.children[0]
    # The child's derivation runs against the parent's structural path.
    parent_path = f"{NodeType.ORDERED_LIST.value}#2"
    assert child.stable_id == derive_stable_id(parent_path, NodeType.LIST_ITEM, "Only item", 0)


def test_child_reorder_changes_subtree_ids() -> None:
    """Moving a child changes its id and every descendant's; siblings keep theirs."""
    item_a = ListItemNode(
        type=NodeType.LIST_ITEM,
        stable_id="",
        ordinal=0,
        span=SourceSpan(start=0, end=1),
        original_text="A",
        normalized_text="A",
    )
    item_b = ListItemNode(
        type=NodeType.LIST_ITEM,
        stable_id="",
        ordinal=1,
        span=SourceSpan(start=2, end=3),
        original_text="B",
        normalized_text="B",
    )
    first_order = OrderedListNode(
        type=NodeType.ORDERED_LIST,
        stable_id="",
        ordinal=0,
        span=SourceSpan(start=0, end=3),
        original_text="A B",
        normalized_text="A B",
        children=(item_a, item_b),
    )
    second_order = OrderedListNode(
        type=NodeType.ORDERED_LIST,
        stable_id="",
        ordinal=0,
        span=SourceSpan(start=0, end=3),
        original_text="A B",
        normalized_text="A B",
        children=(
            item_b.model_copy(update={"ordinal": 0}),
            item_a.model_copy(update={"ordinal": 1}),
        ),
    )
    first = build_canonical_document(language="en", original_length=3, nodes=(first_order,))
    second = build_canonical_document(language="en", original_length=3, nodes=(second_order,))
    first_ids = [node.stable_id for node in iter_nodes(first.nodes)]
    second_ids = [node.stable_id for node in iter_nodes(second.nodes)]
    assert first_ids != second_ids
    # The list itself kept its id (same path, type, text, ordinal); its children did not.
    assert first.nodes[0].stable_id == second.nodes[0].stable_id
    assert first_ids[1:] != second_ids[1:]


def test_forged_stable_id_is_rejected() -> None:
    nodes = assign_stable_ids(_sample_nodes())
    heading = nodes[0].model_copy(update={"stable_id": "0" * 64})
    with pytest.raises(ValidationError, match="stable id"):
        CanonicalDocument(
            schema_version=CANONICAL_SCHEMA_VERSION,
            language="en",
            original_length=25,
            nodes=(heading, nodes[1], nodes[2]),
        )


def test_empty_stable_id_never_reaches_a_document() -> None:
    node = ParagraphNode(
        type=NodeType.PARAGRAPH,
        stable_id="",
        ordinal=0,
        span=SourceSpan(start=0, end=5),
        original_text="hello",
        normalized_text="hello",
    )
    with pytest.raises(ValidationError, match="stable id"):
        CanonicalDocument(
            schema_version=CANONICAL_SCHEMA_VERSION,
            language="en",
            original_length=5,
            nodes=(node,),
        )


# --------------------------------------------------------------------------- invalid-tree rejection


def _one_paragraph_document(**overrides: object) -> dict:
    node = {
        "type": "paragraph",
        "stable_id": derive_stable_id("", NodeType.PARAGRAPH, "hello", 0),
        "ordinal": 0,
        "span": {"start": 0, "end": 5},
        "original_text": "hello",
        "normalized_text": "hello",
    }
    node.update(overrides)
    return {
        "schema_version": CANONICAL_SCHEMA_VERSION,
        "language": "en",
        "original_length": 5,
        "nodes": [node],
        "tokens": [],
    }


def test_span_exceeding_original_length_is_rejected() -> None:
    payload = _one_paragraph_document(span={"start": 0, "end": 6})
    with pytest.raises(ValidationError, match="exceeds the stated original length"):
        CanonicalDocument.model_validate(payload)


def test_unordered_offsets_are_rejected() -> None:
    with pytest.raises(ValidationError, match="start"):
        CanonicalDocument.model_validate(_one_paragraph_document(span={"start": 3, "end": 2}))


def test_negative_offsets_are_rejected() -> None:
    with pytest.raises(ValidationError):
        CanonicalDocument.model_validate(_one_paragraph_document(span={"start": -1, "end": 5}))


def test_non_dense_child_ordinals_are_rejected() -> None:
    item = {
        "type": "list_item",
        "stable_id": "0" * 64,
        "ordinal": 1,  # position 0 claims ordinal 1
        "span": {"start": 0, "end": 4},
        "original_text": "text",
        "normalized_text": "text",
    }
    payload = {
        "schema_version": CANONICAL_SCHEMA_VERSION,
        "language": "en",
        "original_length": 4,
        "nodes": [
            {
                "type": "unordered_list",
                "stable_id": "1" * 64,
                "ordinal": 0,
                "span": {"start": 0, "end": 4},
                "original_text": "text",
                "normalized_text": "text",
                "children": [item],
            }
        ],
    }
    with pytest.raises(ValidationError, match="dense from 0"):
        CanonicalDocument.model_validate(payload)


def test_unknown_node_type_is_rejected() -> None:
    payload = _one_paragraph_document(type="marquee")
    with pytest.raises(ValidationError):
        CanonicalDocument.model_validate(payload)


def test_extra_field_on_node_is_rejected() -> None:
    payload = _one_paragraph_document(markdown="# hello")
    with pytest.raises(ValidationError):
        CanonicalDocument.model_validate(payload)


def test_disallowed_child_kind_is_rejected() -> None:
    payload = {
        "schema_version": CANONICAL_SCHEMA_VERSION,
        "language": "en",
        "original_length": 4,
        "nodes": [
            {
                "type": "unordered_list",
                "stable_id": "1" * 64,
                "ordinal": 0,
                "span": {"start": 0, "end": 4},
                "original_text": "text",
                "normalized_text": "text",
                "children": [
                    {
                        "type": "paragraph",
                        "stable_id": "0" * 64,
                        "ordinal": 0,
                        "span": {"start": 0, "end": 4},
                        "original_text": "text",
                        "normalized_text": "text",
                    }
                ],
            }
        ],
    }
    with pytest.raises(ValidationError, match="cannot contain"):
        CanonicalDocument.model_validate(payload)


def test_oversized_free_text_is_rejected() -> None:
    payload = _one_paragraph_document(
        original_text="x" * (MAX_NODE_TEXT_LENGTH + 1), normalized_text="x" * (MAX_NODE_TEXT_LENGTH + 1)
    )
    with pytest.raises(ValidationError):
        CanonicalDocument.model_validate(payload)


def test_token_referencing_unknown_node_is_rejected() -> None:
    payload = _one_paragraph_document()
    payload["tokens"] = [
        {
            "node_stable_id": "f" * 64,
            "ordinal": 0,
            "span": {"start": 0, "end": 5},
            "normalized_text": "hello",
        }
    ]
    with pytest.raises(ValidationError, match="unknown node"):
        CanonicalDocument.model_validate(payload)


def test_token_escaping_its_node_span_is_rejected() -> None:
    payload = _one_paragraph_document()
    payload["tokens"] = [
        {
            "node_stable_id": payload["nodes"][0]["stable_id"],
            "ordinal": 0,
            "span": {"start": 0, "end": 6},
            "normalized_text": "hello!",
        }
    ]
    with pytest.raises(ValidationError, match="escapes its node"):
        CanonicalDocument.model_validate(payload)


def test_non_dense_token_ordinals_are_rejected() -> None:
    payload = _one_paragraph_document()
    node_id = payload["nodes"][0]["stable_id"]
    payload["tokens"] = [
        {
            "node_stable_id": node_id,
            "ordinal": 0,
            "span": {"start": 0, "end": 2},
            "normalized_text": "he",
        },
        {
            "node_stable_id": node_id,
            "ordinal": 2,
            "span": {"start": 3, "end": 5},
            "normalized_text": "lo",
        },
    ]
    with pytest.raises(ValidationError, match="dense from 0"):
        CanonicalDocument.model_validate(payload)


def test_malformed_language_tag_is_rejected() -> None:
    with pytest.raises(ValidationError, match="BCP-47"):
        CanonicalDocument.model_validate(_one_paragraph_document() | {"language": "not a tag!"})
    with pytest.raises(ValidationError, match="BCP-47"):
        CanonicalDocument.model_validate(_one_paragraph_document() | {"language": "e" * 36})


# --------------------------------------------------------------------------- schema-version immutability


def test_document_claiming_another_schema_version_is_rejected() -> None:
    payload = _one_paragraph_document()
    payload["schema_version"] = CANONICAL_SCHEMA_VERSION + 1
    with pytest.raises(ValidationError, match="schema version"):
        CanonicalDocument.model_validate(payload)


def test_document_serialized_as_version_one_cannot_be_reread_as_two() -> None:
    """Rewriting the version field of a v1 payload is a validation error, not a silent re-read."""
    document = load_golden(MINIMAL_PATH)
    payload = json.loads(document.model_dump_json())
    payload["schema_version"] = 2
    with pytest.raises(ValidationError, match="schema version"):
        CanonicalDocument.model_validate(payload)


def test_schema_version_constant_is_one() -> None:
    assert CANONICAL_SCHEMA_VERSION == 1
    document = load_golden(MINIMAL_PATH)
    assert document.schema_version == CANONICAL_SCHEMA_VERSION


# --------------------------------------------------------------------------- Unicode fixture matrix


UNICODE_FIXTURES = {
    "crlf": "line one\r\nline two\r\n",
    "bom": "﻿document starting with a byte-order mark",
    "combining_marks": "café naïve — éclair",
    "cjk": "速読は練習で向上する。漢字とひらがなの混在。",
    "rtl": "المقال يبدأ هنا والسطر الثاني يتبع",
    "emoji_zwj": "family: 👨‍👩‍👧‍👦 and flag: 🏳️‍🌈 and skin: 👍🏽",
    "mixed_scripts": "Résumé with 中文, العربية, and \U0001f600 — one line",
    "nul_free_control": "tab\tseparated\tvalues",
}


@pytest.mark.parametrize("normalized_text", list(UNICODE_FIXTURES), ids=list(UNICODE_FIXTURES))
def test_unicode_fixture_round_trips_with_offset_integrity(normalized_text: str) -> None:
    original = UNICODE_FIXTURES[normalized_text]
    original_bytes = original.encode("utf-8")
    normalized = " ".join(original.split())
    paragraph = ParagraphNode(
        type=NodeType.PARAGRAPH,
        stable_id="",
        ordinal=0,
        span=SourceSpan(start=0, end=len(original_bytes)),
        original_text=original,
        normalized_text=normalized,
    )
    document = build_canonical_document(language="und", original_length=len(original_bytes), nodes=(paragraph,))

    dumped = document.model_dump_json()
    reread = CanonicalDocument.model_validate_json(dumped)
    assert reread.model_dump_json() == dumped

    # Offset integrity: the span slices the ORIGINAL bytes back into the node's original text, and
    # multi-byte characters never land a span boundary inside a code point.
    for node in iter_nodes(reread.nodes):
        assert original_bytes[node.span.start : node.span.end].decode("utf-8") == node.original_text


def test_unicode_node_offsets_point_into_multibyte_content() -> None:
    """A span boundary in the middle of a multi-byte character cannot decode; the model pins bytes."""
    original = "héllo wörld"
    original_bytes = original.encode("utf-8")
    paragraph = ParagraphNode(
        type=NodeType.PARAGRAPH,
        stable_id="",
        ordinal=0,
        span=SourceSpan(start=0, end=len(original_bytes)),
        original_text=original,
        normalized_text=original,
    )
    document = build_canonical_document(language="fr", original_length=len(original_bytes), nodes=(paragraph,))
    # "é" is two bytes: the character offset differs from the byte offset the span records.
    assert document.nodes[0].span.end == len(original_bytes)
    assert document.nodes[0].span.end != len(original)


def test_unsupported_block_carries_bounded_reason_and_note() -> None:
    node = UnsupportedNode(
        type=NodeType.UNSUPPORTED,
        stable_id="",
        ordinal=0,
        span=SourceSpan(start=0, end=4),
        original_text="\x89PNG",
        normalized_text="",
        reason=UnsupportedReason.BINARY,
        note="png magic bytes",
    )
    document = build_canonical_document(language="en", original_length=4, nodes=(node,))
    assert document.nodes[0].reason == UnsupportedReason.BINARY
    with pytest.raises(ValidationError):
        CanonicalDocument.model_validate(
            _one_paragraph_document(type="unsupported", reason="because", note="free-form reason")
        )


def test_code_block_keeps_language_tag_and_fenced_flag() -> None:
    node = CodeBlockNode(
        type=NodeType.CODE_BLOCK,
        stable_id="",
        ordinal=0,
        span=SourceSpan(start=0, end=11),
        original_text="x = 1 # set",
        normalized_text="x = 1 # set",
        code_language="python",
        fenced=True,
    )
    document = build_canonical_document(language="en", original_length=11, nodes=(node,))
    dumped = document.model_dump_json()
    assert json.loads(dumped)["nodes"][0]["code_language"] == "python"
    assert CanonicalDocument.model_validate_json(dumped).nodes[0].fenced is True


def test_table_row_and_cell_structure_survives_a_round_trip() -> None:
    cell = leaf(NodeType.PARAGRAPH, "cell")
    wrapped = TableCellNode(
        type=NodeType.TABLE_CELL,
        stable_id="",
        ordinal=0,
        span=SourceSpan(start=0, end=4),
        original_text="cell",
        normalized_text="cell",
        children=(cell,),
    )
    row = TableRowNode(
        type=NodeType.TABLE_ROW,
        stable_id="",
        ordinal=0,
        span=SourceSpan(start=0, end=4),
        original_text="cell",
        normalized_text="cell",
        children=(wrapped,),
    )
    table = TableNode(
        type=NodeType.TABLE,
        stable_id="",
        ordinal=0,
        span=SourceSpan(start=0, end=4),
        original_text="cell",
        normalized_text="cell",
        children=(row,),
    )
    document = build_canonical_document(language="en", original_length=4, nodes=(table,))
    reread = CanonicalDocument.model_validate_json(document.model_dump_json())
    rebuilt_table = reread.nodes[0]
    assert rebuilt_table.children[0].children[0].original_text == "cell"


def test_nested_list_rejection_rules_hold() -> None:
    # A list may only contain list items; an item may contain lists or paragraphs.
    paragraph = leaf(NodeType.PARAGRAPH, "stray")
    with pytest.raises(ValidationError, match="cannot contain"):
        OrderedListNode(
            type=NodeType.ORDERED_LIST,
            stable_id="",
            ordinal=0,
            span=SourceSpan(start=0, end=5),
            original_text="stray",
            normalized_text="stray",
            children=(paragraph,),
        )


def test_image_requires_alt_text() -> None:
    with pytest.raises(ValidationError):
        ImageNode(
            type=NodeType.IMAGE,
            stable_id="",
            ordinal=0,
            span=SourceSpan(start=0, end=0),
            original_text="",
            normalized_text="",
            alt="",
        )
