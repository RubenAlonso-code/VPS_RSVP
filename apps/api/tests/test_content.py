"""Content use cases over a fake canonical repository, plus the Markdown renderer (package F2-04).

Hermetic unit tests. The renderer and the filename policy are pure domain functions tested
directly; the service is tested over a fake `CanonicalRepository` that implements the range reads
in memory, so the cursor/ETag/precondition semantics are pinned without a database. The durable
half — the real repository queries behind the same port — is proven by
`test_content_container.py` against real PostgreSQL.

Run with: `PYTHONPATH=apps/api .venv/bin/python -m pytest apps/api/tests/test_content.py -q`
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from app.adapters.memory.audit import RecordingAuditLog
from app.adapters.memory.uploads import InMemoryDocumentRepository
from app.application.content import (
    ContentService,
    _decode_cursor,
    _encode_cursor,
)
from app.domain.authorization import Actor
from app.domain.canonical import (
    CanonicalDocument,
    CanonicalToken,
    CanonicalVersionRecord,
    CanonicalVersionSummary,
    CodeBlockNode,
    HeadingNode,
    ImageNode,
    ListItemNode,
    OrderedListNode,
    PageBreakNode,
    ParagraphNode,
    SourceSpan,
    TableCellNode,
    TableNode,
    TableRowNode,
    UnorderedListNode,
    UnsupportedNode,
    build_canonical_document,
    derive_stable_id,
)
from app.domain.errors import AuthorizationDenied, InvalidValue
from app.domain.identity import Role
from app.domain.markdown_export import _escape, export_markdown, safe_content_filename
from app.domain.uploads import Document

BASE_TIME = datetime(2026, 10, 11, 12, 0, tzinfo=UTC)
TENANT = "11111111-1111-1111-1111-111111111111"
OWNER = "22222222-2222-2222-2222-222222222222"
OTHER_USER = "33333333-3333-3333-3333-333333333333"


def _actor(user_id: str = OWNER) -> Actor:
    return Actor(user_id=user_id, tenant_id=TENANT, role=Role.OWNER)


# --------------------------------------------------------------------------- domain: renderer


def _doc(nodes: tuple, *, original_length: int = 10_000) -> CanonicalDocument:
    return build_canonical_document(language="es", original_length=original_length, nodes=nodes)


def test_heading_and_paragraph_render_with_escaping() -> None:
    document = _doc(
        (
            HeadingNode(
                type="heading",
                stable_id="",
                ordinal=0,
                span=SourceSpan(start=0, end=6),
                original_text="Título",
                normalized_text="Título",
                level=1,
            ),
            ParagraphNode(
                type="paragraph",
                stable_id="",
                ordinal=1,
                span=SourceSpan(start=7, end=30),
                original_text="a < b & c *d* [x]",
                normalized_text="a < b & c *d* [x]",
            ),
        )
    )
    rendered = export_markdown(document, title="Informe <final>")
    assert rendered.startswith("# Informe &lt;final&gt;\n\n")
    assert "# Título" in rendered
    assert "a &lt; b &amp; c \\*d\\* \\[x\\]" in rendered
    # The no-active-content contract: no unescaped HTML-significant sequence survives.
    assert "<b" not in rendered


def test_escape_neutralizes_every_markup_character() -> None:
    escaped = _escape('<script>alert("x")</script> *em* _sub_ `code` ![img](u)')
    assert "<script>" not in escaped
    for char in "*_`[]!":
        assert f"\\{char}" in escaped
    assert "&lt;script&gt;" in escaped


def test_lists_render_nested_with_ordinals_and_dashes() -> None:
    def _item(ordinal: int, text: str, span: tuple[int, int]) -> ListItemNode:
        return ListItemNode(
            type="list_item",
            stable_id="",
            ordinal=ordinal,
            span=SourceSpan(start=span[0], end=span[1]),
            original_text="",
            normalized_text="",
            children=(_paragraph(0, text, span=span),),
        )

    text = "punto"
    ordered = OrderedListNode(
        type="ordered_list",
        stable_id="",
        ordinal=1,
        span=SourceSpan(start=20, end=40),
        original_text=text,
        normalized_text=text,
        children=(_item(0, "uno", (20, 24)), _item(1, "dos", (25, 29))),
    )
    document = _doc((ordered,))
    rendered = export_markdown(document)
    assert "1. uno" in rendered
    assert "2. dos" in rendered

    unordered = UnorderedListNode(
        type="unordered_list",
        stable_id="",
        ordinal=1,
        span=SourceSpan(start=50, end=70),
        original_text=text,
        normalized_text=text,
        children=(_item(0, "alpha", (50, 56)),),
    )
    rendered = export_markdown(_doc((unordered,)))
    assert "- alpha" in rendered


def _paragraph(ordinal: int, text: str, *, span: tuple[int, int]) -> ParagraphNode:
    return ParagraphNode(
        type="paragraph",
        stable_id="",
        ordinal=ordinal,
        span=SourceSpan(start=span[0], end=span[1]),
        original_text=text,
        normalized_text=text,
    )


def test_table_renders_header_separator_and_rows() -> None:
    def _cell(ordinal: int, text: str, span: tuple[int, int]) -> TableCellNode:
        return TableCellNode(
            type="table_cell",
            stable_id="",
            ordinal=ordinal,
            span=SourceSpan(start=span[0], end=span[1]),
            original_text=text,
            normalized_text=text,
            children=(_paragraph(0, text, span=span),),
        )

    def _row(ordinal: int, cells: tuple[TableCellNode, ...], span: tuple[int, int]) -> TableRowNode:
        return TableRowNode(
            type="table_row",
            stable_id="",
            ordinal=ordinal,
            span=SourceSpan(start=span[0], end=span[1]),
            original_text="",
            normalized_text="",
            children=cells,
        )

    table = TableNode(
        type="table",
        stable_id="",
        ordinal=0,
        span=SourceSpan(start=0, end=50),
        original_text="",
        normalized_text="",
        children=(
            _row(0, (_cell(0, "a", (0, 2)), _cell(1, "b", (3, 5))), (0, 5)),
            _row(1, (_cell(0, "1", (6, 8)), _cell(1, "2", (9, 11))), (6, 11)),
        ),
    )
    rendered = export_markdown(_doc((table,)))
    assert "| a | b |" in rendered
    assert "| --- | --- |" in rendered
    assert "| 1 | 2 |" in rendered


def test_code_block_is_escaped_and_image_has_no_url() -> None:
    code = CodeBlockNode(
        type="code_block",
        stable_id="",
        ordinal=0,
        span=SourceSpan(start=0, end=30),
        original_text="<b>hi</b>",
        normalized_text="<b>hi</b>",
        code_language="html",
        fenced=True,
    )
    rendered = export_markdown(_doc((code,)))
    assert "<b>" not in rendered
    assert "&lt;b&gt;hi&lt;/b&gt;" in rendered

    image = ImageNode(
        type="image",
        stable_id="",
        ordinal=0,
        span=SourceSpan(start=40, end=60),
        original_text="foto",
        normalized_text="foto",
        alt="una foto",
    )
    rendered = export_markdown(_doc((image,)))
    # No URL channel exists: the alt text is the placeholder, visibly marked.
    assert "![image](" not in rendered
    assert "[image: una foto]" in rendered


def test_page_break_and_unsupported_render_as_visible_placeholders() -> None:
    document = _doc(
        (
            PageBreakNode(
                type="page_break",
                stable_id="",
                ordinal=0,
                span=SourceSpan(start=0, end=1),
                original_text="\x0c",
                normalized_text="",
            ),
            UnsupportedNode(
                type="unsupported",
                stable_id="",
                ordinal=1,
                span=SourceSpan(start=2, end=10),
                original_text="???",
                normalized_text="???",
                reason="binary",
                note="embedded chart",
            ),
        )
    )
    rendered = export_markdown(document)
    assert "page break" in rendered
    assert "[unsupported content: binary] embedded chart" in rendered


def test_export_ends_with_exactly_one_newline() -> None:
    document = _doc((_paragraph(0, "único", span=(0, 6)),))
    rendered = export_markdown(document)
    assert rendered.endswith("\n") and not rendered.endswith("\n\n")


# --------------------------------------------------------------------------- domain: filename


def test_safe_content_filename_strips_structure_and_bounds_length() -> None:
    assert safe_content_filename('mi informe: "final"/v2?') == "mi informe finalv2.md"
    assert safe_content_filename("  ..  ") == "export.md"
    assert safe_content_filename("a" * 300).endswith(".md") and len(safe_content_filename("a" * 300)) <= 104
    assert not any(char in safe_content_filename("../etc/passwd") for char in "/\\")


# --------------------------------------------------------------------------- cursor codec


def test_cursor_round_trips_and_rejects_malformed_input() -> None:
    cursor = _encode_cursor("doc-1", 2, 512, "abc")
    assert _decode_cursor(cursor) == ("doc-1", 2, 512, "abc")
    with pytest.raises(InvalidValue, match="not recognized"):
        _decode_cursor("nope")
    with pytest.raises(InvalidValue, match="malformed"):
        _decode_cursor("cur1." + "!!!!")


# --------------------------------------------------------------------------- service


class FakeCanonicalRepository:
    """The `CanonicalRepository` range reads over in-memory versions, ordered like the real one."""

    def __init__(self) -> None:
        self._versions: dict[tuple[str, int], CanonicalVersionRecord] = {}

    def add(self, document_id: str, document: CanonicalDocument) -> CanonicalVersionRecord:
        version = max((key[1] for key in self._versions if key[0] == document_id), default=0) + 1
        record = CanonicalVersionRecord(
            id=str(uuid.uuid4()),
            document_id=document_id,
            version=version,
            document=document,
            original_sha256="a" * 64,
            created_at=BASE_TIME,
        )
        self._versions[(document_id, version)] = record
        return record

    # ---- port implementation (only what the content service reads)

    def save_version(self, *args: Any, **kwargs: Any) -> CanonicalVersionRecord:  # pragma: no cover
        raise NotImplementedError

    def get_version(self, document_id: str, version: int) -> CanonicalVersionRecord | None:
        return self._versions.get((document_id, version))

    def get_version_by_id(self, document_id: str, version_id: str) -> CanonicalVersionRecord | None:
        for record in self._versions.values():
            if record.id == version_id and record.document_id == document_id:
                return record
        return None

    def latest_version(self, document_id: str) -> CanonicalVersionRecord | None:
        numbers = [key[1] for key in self._versions if key[0] == document_id]
        return self._versions[(document_id, max(numbers))] if numbers else None

    def tokens_in_range(
        self, document_id: str, version: int, node_stable_id: str, *, first_ordinal: int, last_ordinal: int
    ) -> tuple[CanonicalToken, ...]:
        record = self._versions.get((document_id, version))
        if record is None:
            return ()
        return tuple(
            token
            for token in record.document.tokens
            if token.node_stable_id == node_stable_id and first_ordinal <= token.ordinal <= last_ordinal
        )

    def tokens_in_document_order(self, document_id: str, version: int) -> tuple[CanonicalToken, ...]:
        """Every token of the version in presentation order: (span_start, node, ordinal) (F3-03)."""
        record = self._versions.get((document_id, version))
        if record is None:
            return ()
        return tuple(
            sorted(
                record.document.tokens,
                key=lambda token: (token.span.start, token.node_stable_id, token.ordinal),
            )
        )

    def version_summary(self, document_id: str, version: int) -> CanonicalVersionSummary | None:
        record = self._versions.get((document_id, version))
        if record is None:
            return None
        return CanonicalVersionSummary(
            version_id=record.id,
            version=record.version,
            schema_version=record.document.schema_version,
            language=record.document.language,
            node_count=len(record.document.nodes),
            token_count=len(record.document.tokens),
            original_sha256=record.original_sha256,
            created_at=record.created_at,
        )

    def latest_version_number(self, document_id: str) -> int | None:
        numbers = [key[1] for key in self._versions if key[0] == document_id]
        return max(numbers) if numbers else None

    def has_node(self, document_id: str, version: int, node_stable_id: str) -> bool:
        record = self._versions.get((document_id, version))
        if record is None:
            return False
        return any(node.stable_id == node_stable_id for node in record.document.nodes)

    def content_page(
        self, document_id: str, version: int, *, after_span_start: int, after_stable_id: str, limit: int
    ) -> tuple[Any, ...] | None:
        record = self._versions.get((document_id, version))
        if record is None:
            return None
        ordered = sorted(record.document.nodes, key=lambda node: (node.span.start, node.stable_id))
        following = [
            node for node in ordered if (node.span.start, node.stable_id) > (after_span_start, after_stable_id)
        ]
        return tuple(following[:limit])


class ContentWorld:
    """One content service over the fake repo, with two documents and one rich version."""

    def __init__(self) -> None:
        self.documents = InMemoryDocumentRepository()
        self.canonical = FakeCanonicalRepository()
        self.audit = RecordingAuditLog()
        self.service = ContentService(documents=self.documents, canonical=self.canonical, audit=self.audit)
        self.document_id = "44444444-4444-4444-4444-444444444444"
        self.documents.add(
            Document(
                id=self.document_id,
                tenant_id=TENANT,
                owner_user_id=OWNER,
                title="Informe <Especial>",
                created_at=BASE_TIME,
            )
        )
        # Eight top-level nodes: spans increasing with ordinal.
        nodes: list[Any] = []
        for ordinal in range(8):
            start = ordinal * 100
            nodes.append(
                ParagraphNode(
                    type="paragraph",
                    stable_id="",
                    ordinal=ordinal,
                    span=SourceSpan(start=start, end=start + 90),
                    original_text=f"párrafo {ordinal}",
                    normalized_text=f"párrafo {ordinal}",
                )
            )
        record = self.canonical.add(self.document_id, _doc(tuple(nodes)))
        self.version_id = record.id
        self.version = record.version


def test_describe_pins_latest_and_explicit_versions(world: ContentWorld = None) -> None:
    world = ContentWorld()
    manifest = world.service.describe(actor=_actor(), document_id=world.document_id, requested_version=None)
    assert manifest.version == world.version
    assert manifest.version_id == world.version_id
    pinned = world.service.describe(actor=_actor(), document_id=world.document_id, requested_version=1)
    assert pinned.version == 1


def test_describe_without_versions_is_a_validation_error() -> None:
    world = ContentWorld()
    other = "55555555-5555-5555-5555-555555555555"
    world.documents.add(Document(id=other, tenant_id=TENANT, owner_user_id=OWNER, title="Vacío", created_at=BASE_TIME))
    with pytest.raises(InvalidValue, match="no canonical versions"):
        world.service.describe(actor=_actor(), document_id=other, requested_version=None)


def test_read_page_paginates_in_order_and_ends_without_more() -> None:
    world = ContentWorld()
    # With the default page size 20 > 8 nodes, one page carries everything and ends the document.
    only = world.service.read_page(
        actor=_actor(), document_id=world.document_id, requested_version=None, cursor=None, limit=None
    )
    assert [node.ordinal for node in only.nodes] == list(range(8))
    assert not only.has_more and only.next_cursor is None
    assert only.manifest.version_id == world.version_id

    second_world = ContentWorld()
    small = second_world.service.read_page(
        actor=_actor(), document_id=second_world.document_id, requested_version=None, cursor=None, limit=3
    )
    assert [node.ordinal for node in small.nodes] == [0, 1, 2]
    assert small.has_more
    middle = second_world.service.read_page(
        actor=_actor(),
        document_id=second_world.document_id,
        requested_version=None,
        cursor=small.next_cursor,
        limit=3,
    )
    assert [node.ordinal for node in middle.nodes] == [3, 4, 5]
    last = second_world.service.read_page(
        actor=_actor(),
        document_id=second_world.document_id,
        requested_version=None,
        cursor=middle.next_cursor,
        limit=3,
    )
    assert [node.ordinal for node in last.nodes] == [6, 7]
    assert not last.has_more and last.next_cursor is None


def test_cursor_pins_the_version_and_rejects_strangers() -> None:
    world = ContentWorld()
    first = world.service.read_page(
        actor=_actor(), document_id=world.document_id, requested_version=None, cursor=None, limit=3
    )
    # A cursor from another document is refused, not silently restarted.
    with pytest.raises(InvalidValue, match="different document"):
        world.service.read_page(
            actor=_actor(),
            document_id=world.document_id,
            requested_version=None,
            cursor=_encode_cursor("other-doc", world.version, 0, "x"),
            limit=3,
        )
    # A cursor whose version conflicts with the explicit request is refused.
    with pytest.raises(InvalidValue, match="different version"):
        world.service.read_page(
            actor=_actor(),
            document_id=world.document_id,
            requested_version=world.version + 5,
            cursor=first.next_cursor,
            limit=3,
        )
    # A cursor keeps reading its own version even when a newer one lands mid-traversal.
    world.canonical.add(world.document_id, _doc((_paragraph(0, "nueva", span=(0, 6)),)))
    continued = world.service.read_page(
        actor=_actor(), document_id=world.document_id, requested_version=None, cursor=first.next_cursor, limit=100
    )
    assert continued.manifest.version == world.version
    assert continued.manifest.version_id == world.version_id


def test_token_range_distinguishes_empty_from_missing() -> None:
    world = ContentWorld()
    heading = HeadingNode(
        type="heading",
        stable_id="",
        ordinal=0,
        span=SourceSpan(start=0, end=10),
        original_text="Intro",
        normalized_text="Intro",
        level=1,
    )
    paragraph = _paragraph(1, "hola mundo", span=(11, 22))
    document = build_canonical_document(
        language="es",
        original_length=100,
        nodes=(heading, paragraph),
        tokens=(
            CanonicalToken(
                node_stable_id=derive_stable_id("", paragraph.type, paragraph.normalized_text, 1),
                ordinal=0,
                span=SourceSpan(start=11, end=15),
                normalized_text="hola",
            ),
        ),
    )
    world.canonical.add(world.document_id, document)
    heading_id = derive_stable_id("", heading.type, heading.normalized_text, 0)
    paragraph_id = derive_stable_id("", paragraph.type, paragraph.normalized_text, 1)

    manifest, tokens = world.service.read_token_range(
        actor=_actor(),
        document_id=world.document_id,
        requested_version=None,
        node_stable_id=heading_id,
        first_ordinal=0,
        last_ordinal=9,
    )
    assert tokens == ()  # a real node with no tokens: honest emptiness
    with pytest.raises(InvalidValue, match="has no node"):
        world.service.read_token_range(
            actor=_actor(),
            document_id=world.document_id,
            requested_version=None,
            node_stable_id="f" * 64,
            first_ordinal=0,
            last_ordinal=9,
        )
    with pytest.raises(InvalidValue, match="bounds"):
        world.service.read_token_range(
            actor=_actor(),
            document_id=world.document_id,
            requested_version=None,
            node_stable_id=paragraph_id,
            first_ordinal=5,
            last_ordinal=1,
        )
    assert manifest.version >= 2


def test_export_renders_markdown_with_safe_filename() -> None:
    world = ContentWorld()
    exported = world.service.export_markdown(actor=_actor(), document_id=world.document_id, requested_version=None)
    assert exported.version_id == world.version_id
    assert exported.markdown.startswith("# Informe &lt;Especial&gt;")
    assert exported.filename.endswith(".md") and "<" not in exported.filename


def test_content_reads_are_owner_scoped_and_denials_are_audited() -> None:
    world = ContentWorld()
    stranger = _actor(OTHER_USER)
    with pytest.raises(AuthorizationDenied):
        world.service.describe(actor=stranger, document_id=world.document_id, requested_version=None)
    with pytest.raises(AuthorizationDenied):
        world.service.read_page(
            actor=stranger, document_id=world.document_id, requested_version=None, cursor=None, limit=None
        )
    with pytest.raises(AuthorizationDenied):
        world.service.export_markdown(actor=stranger, document_id=world.document_id, requested_version=None)
    denied = [record for record in world.audit.records if record.outcome == "denied"]
    assert len(denied) == 3
    assert all(record.resource_id == world.document_id for record in denied)


@pytest.fixture
def world() -> ContentWorld:  # kept for pytest's discovery symmetry; tests construct their own
    return ContentWorld()
