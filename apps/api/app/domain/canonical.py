"""The versioned canonical content model (package F2-01).

One parser-independent representation of a processed document: a tree of typed content nodes, each
carrying its original text (verbatim, as it appears in the immutable stored original) and its
normalized text, plus source spans — offsets into that original — and an optional language override.
Tokens hang off nodes by stable id and ordinal.

Decisions with force here (odd/tasks/f2-01-canonical-model.md, ADR 0015):

- **Markdown is never canonical.** There is no markdown field anywhere in this model; the enriched
  Markdown renderer (F2-04) is a derived view produced from canonical nodes, never a source.
- **Pydantic is the single source of truth.** Every model is frozen with `extra="forbid"`, so an
  unknown node type or stray field is a validation error, not silently-ignored data. The JSON Schema
  export (`export_json_schema`) is pinned by a golden fixture, and a hand-mirrored TypeScript file
  (`packages/contracts/generated/canonical.d.ts`) is kept honest by a drift test.
- **Stable ids are content-and-position hashes.** `derive_stable_id` is a documented total function
  over (schema version, parent structural path, node type, normalized text, child ordinal); repeated
  ingestion of the same tree produces the same ids, and moving a child changes the ids of its whole
  subtree. Token identity is (node stable id, ordinal).
- **Source spans are UTF-8 byte offsets** into the immutable stored original (the upload bytes), not
  character offsets: the original is stored as bytes, and byte offsets survive re-decoding decisions.
  A span always satisfies `0 <= start <= end`. Page/line locators are deliberately absent for now
  (reserved by the plan for later packages without a schema break).
- **Unsupported content is a placeholder, never free text.** A node the pipeline could not represent
  carries a bounded reason enum plus a short bounded note — the note is for operators, and anything
  larger or less structured than that belongs in logs.

Round trips (model -> JSON -> model -> JSON) are byte-identical by construction: every model is
frozen, tuples preserve order, and validation is deterministic.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Annotated, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# The schema version stamped on every canonical document. A serialized document claiming another
# version is rejected loudly, never silently re-read: reading across schema versions is a migration
# decision, not an accident of deserialization.
CANONICAL_SCHEMA_VERSION = 1

# Storage bounds, mirroring the column bounds in migration 0005 so the storage layer rejects exactly
# what the domain rejects. Node text is large on purpose (a document's paragraphs live here); the
# remaining fields are short, bounded metadata.
MAX_NODE_TEXT_LENGTH = 100_000
MAX_LANGUAGE_LENGTH = 35  # the BCP-47 upper bound for a well-formed language tag
MAX_CODE_LANGUAGE_LENGTH = 32
MAX_ALT_LENGTH = 1000
MAX_MARKER_LENGTH = 64
MAX_UNSUPPORTED_NOTE_LENGTH = 200
MAX_TOKEN_TEXT_LENGTH = 128

# A document's node count and token count are bounded so one pathological input cannot produce an
# unbounded write fan-out; the ingestion pipeline (F2-03) chooses limits at or below these.
MAX_NODE_COUNT = 100_000
MAX_TOKEN_COUNT = 1_000_000

# BCP-47-shaped: one or more subtags of letters/digits separated by hyphens, each 1-8 characters.
# This is a shape check, not a registry check — "bogus-xyz" is shaped correctly and passes; whether a
# tag denotes a real language is the normalization pipeline's concern (F2-02), not the model's.
_LANGUAGE_RE = re.compile(r"^[A-Za-z0-9]{1,8}(?:-[A-Za-z0-9]{1,8})*$")

_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")

# The field separator inside the stable-id payload. A unit separator cannot appear unescaped in a
# node type value, an ordinal, or the path segments, so the join is injective without escaping.
_FIELD_SEPARATOR = "\x1f"
_PATH_SEPARATOR = "/"


class NodeType(StrEnum):
    """The canonical node vocabulary.

    Closed by construction: pydantic's `extra="forbid"` plus the discriminated union reject anything
    else, and migration 0005 CHECK-constrains the storage column to exactly these values. A new node
    type is a domain change, a new migration, a regenerated JSON Schema golden file, and a TS-mirror
    update — in that order, each enforced by a test.
    """

    HEADING = "heading"
    PARAGRAPH = "paragraph"
    ORDERED_LIST = "ordered_list"
    UNORDERED_LIST = "unordered_list"
    LIST_ITEM = "list_item"
    QUOTE = "quote"
    CODE_BLOCK = "code_block"
    TABLE = "table"
    TABLE_ROW = "table_row"
    TABLE_CELL = "table_cell"
    IMAGE = "image"
    FOOTNOTE = "footnote"
    PAGE_BREAK = "page_break"
    UNSUPPORTED = "unsupported"


class UnsupportedReason(StrEnum):
    """Why a block of the original could not be represented as a content node.

    Bounded on purpose (scope decision 6): the reason is vocabulary a client can branch on, and the
    free-text escape hatch is the 200-character `note`, not this enum.
    """

    BINARY = "binary"
    EMPTY = "empty"
    EXCEEDS_LIMITS = "exceeds_limits"
    UNKNOWN_FORMAT = "unknown_format"


def _check_language(value: str | None) -> str | None:
    """Return a BCP-47-shaped language tag or None, or raise when the value cannot be one."""
    if value is None:
        return None
    candidate = value.strip()
    if not candidate or len(candidate) > MAX_LANGUAGE_LENGTH or not _LANGUAGE_RE.match(candidate):
        raise ValueError(f"language {value!r} is not a BCP-47-shaped tag of at most {MAX_LANGUAGE_LENGTH} characters")
    return candidate


def check_language_shape(value: str) -> str:
    """The single BCP-47 shape contract, public for gates outside canonical persistence.

    Returns the stripped tag or raises; same rules `_check_language` applies when a Document is
    built, so a tag accepted here can never be rejected later for shape (cleanup P2 item 22).
    """
    checked = _check_language(value)
    if checked is None:  # only None input maps to None; a str either returns or raises
        raise ValueError("language must be a non-empty BCP-47-shaped tag")
    return checked


def _check_stable_id(value: str) -> str:
    if value == "":
        # The pre-assignment sentinel: nodes are built without ids and pass through `assign_stable_ids`.
        # A document containing one is rejected by `CanonicalDocument` validation, where the derivation
        # check cannot succeed.
        return value
    if not _HEX64_RE.match(value):
        raise ValueError("stable_id must be a 64-character lowercase hex SHA-256 digest")
    return value


class SourceSpan(BaseModel):
    """A half-open `[start, end)` range of UTF-8 byte offsets into the immutable original.

    Spans are first-class (scope decision 4): every node and token points back at the exact bytes it
    came from, so any derived view can be audited against the original without trusting the pipeline.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    start: int = Field(ge=0)
    end: int = Field(ge=0)

    @model_validator(mode="after")
    def _ordered(self) -> SourceSpan:
        if self.start > self.end:
            raise ValueError(f"source span start {self.start} must not exceed end {self.end}")
        return self


class SourceBbox(BaseModel):
    """Page/bounding-box evidence for one node extracted from a paged format (ADR 0024 D3).

    Coordinates are PDF user space (origin bottom-left, y-up) relative to the page box, plus the
    page dimensions so any consumer can normalize without knowing the source. Optional everywhere:
    only the PDF adapter sets it today, and older documents load unchanged — the F2-01 reservation
    for page locators "without a schema break" cashes in here.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    page: int = Field(ge=1)
    x0: float = Field(ge=0)
    y0: float = Field(ge=0)
    x1: float = Field(ge=0)
    y1: float = Field(ge=0)
    page_width: float = Field(gt=0)
    page_height: float = Field(gt=0)

    @model_validator(mode="after")
    def _coordinates_stay_inside_the_page(self) -> SourceBbox:
        if not (self.x0 <= self.x1 <= self.page_width and self.y0 <= self.y1 <= self.page_height):
            raise ValueError(
                f"source bbox [{self.x0}, {self.y0}, {self.x1}, {self.y1}] exceeds the page box "
                f"{self.page_width}x{self.page_height}"
            )
        return self


class CanonicalToken(BaseModel):
    """One RSVP token, tied to its node and to the original bytes it was produced from.

    Identity is (node stable id, ordinal) — the pair migration 0005 makes unique per version. `span`
    points into the same immutable original the node spans point into.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    node_stable_id: str
    ordinal: int = Field(ge=0)
    span: SourceSpan
    normalized_text: str = Field(max_length=MAX_TOKEN_TEXT_LENGTH)


class _NodeBase(BaseModel):
    """Fields every canonical node carries, and the rules every node obeys.

    `ordinal` is the node's position among its siblings, dense from 0 (enforced by the parent). The
    `stable_id` is filled by `assign_stable_ids` and re-verified by `CanonicalDocument` validation, so
    a hand-forged or stale id cannot survive a round trip. Nodes may be constructed with the empty
    string as a pre-assignment sentinel; only a validated `CanonicalDocument` may contain nodes.

    `_ALLOWED_CHILD_TYPES` is the per-variant child contract; an empty set means the variant is a
    leaf, which is also expressed by the variant not declaring a `children` field at all (leaves then
    reject a supplied `children` through `extra="forbid"`).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    _ALLOWED_CHILD_TYPES: ClassVar[frozenset[NodeType]] = frozenset()

    type: NodeType
    stable_id: str
    ordinal: int = Field(ge=0)
    span: SourceSpan
    original_text: str = Field(max_length=MAX_NODE_TEXT_LENGTH)
    normalized_text: str = Field(max_length=MAX_NODE_TEXT_LENGTH)
    language: str | None = None
    source_bbox: SourceBbox | None = None

    _validate_language = field_validator("language")(_check_language)
    _validate_stable_id = field_validator("stable_id")(_check_stable_id)

    @model_validator(mode="after")
    def _children_are_allowed_and_dense(self) -> _NodeBase:
        children: tuple[CanonicalNode, ...] = getattr(self, "children", ())
        for position, child in enumerate(children):
            if child.ordinal != position:
                raise ValueError(
                    f"{self.type.value} child at position {position} has ordinal {child.ordinal}; "
                    "child ordinals must be dense from 0"
                )
            if child.type not in self._ALLOWED_CHILD_TYPES:
                raise ValueError(
                    f"a {self.type.value} node cannot contain a {child.type.value} child "
                    f"(allowed: {sorted(item.value for item in self._ALLOWED_CHILD_TYPES)})"
                )
        return self


class HeadingNode(_NodeBase):
    """A section heading; `level` is the heading depth, 1 (top) through 6."""

    type: Literal[NodeType.HEADING]
    level: int = Field(ge=1, le=6)


class ParagraphNode(_NodeBase):
    """A paragraph of prose."""

    type: Literal[NodeType.PARAGRAPH]


class OrderedListNode(_NodeBase):
    """An ordered list; children are `list_item` nodes."""

    _ALLOWED_CHILD_TYPES: ClassVar[frozenset[NodeType]] = frozenset({NodeType.LIST_ITEM})

    type: Literal[NodeType.ORDERED_LIST]
    children: tuple[CanonicalNode, ...] = ()


class UnorderedListNode(_NodeBase):
    """An unordered list; children are `list_item` nodes."""

    _ALLOWED_CHILD_TYPES: ClassVar[frozenset[NodeType]] = frozenset({NodeType.LIST_ITEM})

    type: Literal[NodeType.UNORDERED_LIST]
    children: tuple[CanonicalNode, ...] = ()


class ListItemNode(_NodeBase):
    """One item of a list; children are the item's nested lists or paragraphs."""

    _ALLOWED_CHILD_TYPES: ClassVar[frozenset[NodeType]] = frozenset(
        {NodeType.ORDERED_LIST, NodeType.UNORDERED_LIST, NodeType.PARAGRAPH}
    )

    type: Literal[NodeType.LIST_ITEM]
    children: tuple[CanonicalNode, ...] = ()


class QuoteNode(_NodeBase):
    """A block quotation."""

    type: Literal[NodeType.QUOTE]


class CodeBlockNode(_NodeBase):
    """A verbatim code block.

    `code_language` is the tag the original carried (the fenced info string, or None for a plain
    block) — it is a programming-language tag, deliberately a different field from the BCP-47
    `language` override every node carries. `fenced` records whether the block was fenced in the
    original.
    """

    type: Literal[NodeType.CODE_BLOCK]
    code_language: str | None = Field(default=None, max_length=MAX_CODE_LANGUAGE_LENGTH)
    fenced: bool


class TableNode(_NodeBase):
    """A table; children are `table_row` nodes."""

    _ALLOWED_CHILD_TYPES: ClassVar[frozenset[NodeType]] = frozenset({NodeType.TABLE_ROW})

    type: Literal[NodeType.TABLE]
    children: tuple[CanonicalNode, ...] = ()


class TableRowNode(_NodeBase):
    """One row of a table; children are `table_cell` nodes."""

    _ALLOWED_CHILD_TYPES: ClassVar[frozenset[NodeType]] = frozenset({NodeType.TABLE_CELL})

    type: Literal[NodeType.TABLE_ROW]
    children: tuple[CanonicalNode, ...] = ()


class TableCellNode(_NodeBase):
    """One cell of a table row; children, when present, are paragraphs."""

    _ALLOWED_CHILD_TYPES: ClassVar[frozenset[NodeType]] = frozenset({NodeType.PARAGRAPH})

    type: Literal[NodeType.TABLE_CELL]
    children: tuple[CanonicalNode, ...] = ()


class ImageNode(_NodeBase):
    """An image, with its alt text as a required bounded field."""

    type: Literal[NodeType.IMAGE]
    alt: str = Field(min_length=1, max_length=MAX_ALT_LENGTH)


class FootnoteNode(_NodeBase):
    """A footnote; `marker` is the reference label the original used."""

    type: Literal[NodeType.FOOTNOTE]
    marker: str = Field(min_length=1, max_length=MAX_MARKER_LENGTH)


class PageBreakNode(_NodeBase):
    """An explicit page break in the original."""

    type: Literal[NodeType.PAGE_BREAK]


class UnsupportedNode(_NodeBase):
    """A placeholder for content the pipeline could not represent (scope decision 6).

    `reason` is the bounded vocabulary; `note` is a short operator-facing remark. The original bytes
    remain reachable through `span`, so a future schema version can re-process them.
    """

    type: Literal[NodeType.UNSUPPORTED]
    reason: UnsupportedReason
    note: str = Field(max_length=MAX_UNSUPPORTED_NOTE_LENGTH)


CanonicalNode = Annotated[
    HeadingNode
    | ParagraphNode
    | OrderedListNode
    | UnorderedListNode
    | ListItemNode
    | QuoteNode
    | CodeBlockNode
    | TableNode
    | TableRowNode
    | TableCellNode
    | ImageNode
    | FootnoteNode
    | PageBreakNode
    | UnsupportedNode,
    Field(discriminator="type"),
]

for _node_class in (
    HeadingNode,
    ParagraphNode,
    OrderedListNode,
    UnorderedListNode,
    ListItemNode,
    QuoteNode,
    CodeBlockNode,
    TableNode,
    TableRowNode,
    TableCellNode,
    ImageNode,
    FootnoteNode,
    PageBreakNode,
    UnsupportedNode,
):
    _node_class.model_rebuild()


def derive_stable_id(parent_path: str, node_type: NodeType, normalized_text: str, ordinal: int) -> str:
    """Return a node's stable id: a documented, total function of its content and position.

    The digest input is the field-separated join of:

    1. the canonical schema version,
    2. the parent's structural path — the chain of `type#ordinal` segments from the document root
       down to (and including) the parent, or the empty string for a root-level node,
    3. the node's own type,
    4. the node's normalized text,
    5. the node's child ordinal.

    Total over every node: no id table, no counter, no randomness. Consequences that the tests pin:
    ingesting the same tree twice yields identical ids; moving a child to a different ordinal (or a
    different parent) changes the id of that child *and every descendant* (their parent path changed);
    editing a node's normalized text changes its id but not its descendants'.
    """
    payload = _FIELD_SEPARATOR.join(
        (str(CANONICAL_SCHEMA_VERSION), parent_path, node_type.value, normalized_text, str(ordinal))
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _structure_path(parent_path: str, node_type: NodeType, ordinal: int) -> str:
    segment = f"{node_type.value}#{ordinal}"
    return f"{parent_path}{_PATH_SEPARATOR}{segment}" if parent_path else segment


def assign_stable_ids(nodes: tuple[CanonicalNode, ...], parent_path: str = "") -> tuple[CanonicalNode, ...]:
    """Return the tree with every stable id derived from `derive_stable_id`.

    Pure: it mutates nothing and validates nothing beyond what the returned document's validators will
    re-check. Idempotent — assigning ids to an already-assigned tree yields the same tree — because
    the derivation reads only structural fields that ids do not feed into.
    """
    assigned: list[CanonicalNode] = []
    for node in nodes:
        stable_id = derive_stable_id(parent_path, node.type, node.normalized_text, node.ordinal)
        child_path = _structure_path(parent_path, node.type, node.ordinal)
        children = assign_stable_ids(getattr(node, "children", ()), child_path)
        updates: dict[str, object] = {"stable_id": stable_id}
        if "children" in node.__class__.model_fields:
            updates["children"] = children
        assigned.append(node.__class__.model_copy(node, update=updates))
    return tuple(assigned)


def iter_nodes(nodes: tuple[CanonicalNode, ...]) -> tuple[CanonicalNode, ...]:
    """Return every node in the forest, depth-first in document order (parents before children)."""
    flat: list[CanonicalNode] = []
    for node in nodes:
        flat.append(node)
        flat.extend(iter_nodes(getattr(node, "children", ())))
    return tuple(flat)


class CanonicalDocument(BaseModel):
    """The root of one parsed, normalized document version.

    `language` is the document-level BCP-47 tag (from detection or the upload's declaration); every
    node may override it. `original_length` is the byte length of the immutable original every span
    points into, stated here so span validation needs no I/O. `nodes` is the ordered forest of
    top-level blocks; `tokens` is the flat, ordered token list (populated by F2-02's pipeline).

    Validation is the whole tree, every time: schema-version immutability, span bounds against
    `original_length`, stable-id re-derivation, and token integrity. A document that cannot prove
    its own consistency does not exist.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: int
    language: str
    original_length: int = Field(ge=0)
    nodes: tuple[CanonicalNode, ...] = ()
    tokens: tuple[CanonicalToken, ...] = ()

    _validate_language = field_validator("language")(_check_language)

    @model_validator(mode="after")
    def _validate_tree(self) -> CanonicalDocument:
        if self.schema_version != CANONICAL_SCHEMA_VERSION:
            raise ValueError(
                f"canonical document declares schema version {self.schema_version}; "
                f"this model reads version {CANONICAL_SCHEMA_VERSION} only"
            )
        if len(self.nodes) > MAX_NODE_COUNT or len(self.tokens) > MAX_TOKEN_COUNT:
            raise ValueError("canonical document exceeds the node or token count bound")

        flat = iter_nodes(self.nodes)
        ids = {node.stable_id for node in flat}
        if len(ids) != len(flat):
            raise ValueError("canonical document contains duplicate node stable ids")
        for node in flat:
            if node.span.end > self.original_length:
                raise ValueError(
                    f"{node.type.value} node {node.stable_id} span [{node.span.start}, {node.span.end}) "
                    f"exceeds the stated original length {self.original_length}"
                )

        last_ordinal_by_node: dict[str, int] = {}
        for token in self.tokens:
            if token.node_stable_id not in ids:
                raise ValueError(f"token {token.node_stable_id}#{token.ordinal} references an unknown node")
            if token.ordinal != last_ordinal_by_node.get(token.node_stable_id, 0):
                raise ValueError(
                    f"tokens of node {token.node_stable_id} are not dense from 0 in order "
                    f"(expected ordinal {last_ordinal_by_node.get(token.node_stable_id, 0)}, got {token.ordinal})"
                )
            last_ordinal_by_node[token.node_stable_id] = token.ordinal + 1
        by_id = {node.stable_id: node for node in flat}
        for token in self.tokens:
            node = by_id[token.node_stable_id]
            if token.span.start < node.span.start or token.span.end > node.span.end:
                raise ValueError(
                    f"token {token.node_stable_id}#{token.ordinal} span [{token.span.start}, {token.span.end}) "
                    f"escapes its node's span [{node.span.start}, {node.span.end})"
                )
        return self

    @model_validator(mode="after")
    def _validate_stable_ids(self) -> CanonicalDocument:
        def walk(nodes: tuple[CanonicalNode, ...], parent_path: str) -> None:
            for node in nodes:
                expected = derive_stable_id(parent_path, node.type, node.normalized_text, node.ordinal)
                if node.stable_id != expected:
                    raise ValueError(
                        f"{node.type.value} node carries stable id {node.stable_id}; its content and "
                        f"position derive {expected}"
                    )
                if "children" in node.__class__.model_fields:
                    walk(getattr(node, "children", ()), _structure_path(parent_path, node.type, node.ordinal))

        walk(self.nodes, "")
        return self

    def to_json_bytes(self) -> bytes:
        """Serialize to the canonical JSON form: byte-identical across equal documents."""
        return self.model_dump_json().encode("utf-8")


def build_canonical_document(
    *,
    language: str,
    original_length: int,
    nodes: tuple[CanonicalNode, ...],
    tokens: tuple[CanonicalToken, ...] = (),
) -> CanonicalDocument:
    """Derive stable ids over the whole forest, then return the validated document.

    Tokens must reference the derived ids (see `assign_stable_ids`); this is the single entry point
    pipelines (F2-03) and fixture generators use, so no caller hand-assembles ids.
    """
    return CanonicalDocument(
        schema_version=CANONICAL_SCHEMA_VERSION,
        language=language,
        original_length=original_length,
        nodes=assign_stable_ids(nodes),
        tokens=tokens,
    )


def export_json_schema() -> dict[str, object]:
    """Return the JSON Schema (draft 2020-12) for `CanonicalDocument`.

    Pinned by `apps/api/tests/fixtures/canonical/schema-v1.json` and mirrored by the drift test into
    `packages/contracts/generated/canonical.d.ts`. A change here without regenerating both golden
    files fails two tests, in that order.
    """
    schema: dict[str, object] = CanonicalDocument.model_json_schema()
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["$id"] = f"https://rsvp.dev/schemas/canonical-document-v{CANONICAL_SCHEMA_VERSION}.json"
    return schema


@dataclass(frozen=True, slots=True)
class CanonicalVersionRecord:
    """One stored canonical version of a document, with the document it stores.

    The `id` is the storage row identifier (opaque, application-minted); `version` is the 1-based,
    per-document contiguous version number — contiguity is enforced at the service level (F2-03),
    documented in migration 0005 and ADR 0015, because a single SQL constraint cannot express it
    under concurrent inserts without serializing writers.
    """

    id: str
    document_id: str
    version: int
    document: CanonicalDocument
    original_sha256: str
    created_at: datetime
    # Derived per-version quality (ADR 0026 D2): persisted with the version from F4-06 on; legacy
    # rows read back as unknown (None/empty), never a synthesized state.
    quality_state: str | None = None
    quality_reasons: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class CanonicalVersionSummary:
    """A stored version's identity and counts, without its content (package F2-04).

    The read-side manifest for the range endpoints: `version_id` is the strong ETag (versions are
    immutable, so the row identity pins exactly one content state), the counts bound pagination,
    and `schema_version`/`language` let a client decide whether it can read the version at all.
    """

    version_id: str
    version: int
    schema_version: int
    language: str
    node_count: int
    token_count: int
    original_sha256: str
    created_at: datetime
    # Derived per-version quality (ADR 0026 D2). Defaults keep legacy rows honest: unknown,
    # never a synthesized state.
    quality_state: str | None = None
    quality_reasons: tuple[str, ...] = ()
