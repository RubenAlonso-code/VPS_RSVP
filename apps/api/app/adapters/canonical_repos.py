"""Durable PostgreSQL storage for the canonical content model (package F2-01).

The ORM models live here, in the adapters layer, and nowhere else (ADR 0011), in the same style as
`sqlalchemy_repos.py`: the domain model in `app.domain.canonical` stays free of any ORM import, each
repository method opens its own session and commits once, and storage-level uniqueness violations
surface as `ValueError` so the durable adapter stays interchangeable with the in-memory one behind
the same port.

Deviations from the sibling module are deliberate and documented:

- The `Base` declarative class is imported from `sqlalchemy_repos` rather than redefined, so the
  application carries exactly one ORM metadata (which `migrations/env.py` hands to Alembic).
- Node row primary keys are minted here (`uuid.uuid4`) rather than accepted from callers: node row
  ids are storage-internal, never exposed — the identity that survives round trips is
  `(version_id, stable_id)`. The version row's id, like every other external identifier, is
  application-minted and passed in through the port.
- Reading a version back rebuilds a `CanonicalDocument`, which means the domain's full validation
  (stable ids, span bounds, ordinals, token integrity) runs on every read: corrupted or tampered
  storage fails loudly instead of returning a document that only looks canonical.
"""

from __future__ import annotations

import uuid
from datetime import datetime

import sqlalchemy as sa
from pydantic import TypeAdapter
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Engine,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    select,
    tuple_,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.orm import Session as SqlSession

from app.adapters.sqlalchemy_repos import Base, _as_uuid
from app.domain.canonical import (
    CANONICAL_SCHEMA_VERSION,
    CanonicalDocument,
    CanonicalNode,
    CanonicalToken,
    CanonicalVersionRecord,
    CanonicalVersionSummary,
    SourceSpan,
    iter_nodes,
)

# Sanity ceiling for one save_version call's write fan-out; the domain bounds (MAX_NODE_COUNT,
# MAX_TOKEN_COUNT) are the real ceiling and are enforced by model validation before a row is written.
_TOKEN_TEXT_LENGTH = 128
_STABLE_ID_LENGTH = 64
_LANGUAGE_LENGTH = 35


class DocumentVersionRow(Base):
    """The `document_versions` table: one immutable canonical version of a document."""

    __tablename__ = "document_versions"
    __table_args__ = (
        UniqueConstraint("document_id", "version", name="uq_document_versions_document_version"),
        CheckConstraint("version >= 1", name="ck_document_versions_version"),
        CheckConstraint("schema_version = 1", name="ck_document_versions_schema_version"),
        CheckConstraint("node_count >= 0", name="ck_document_versions_node_count"),
        CheckConstraint("token_count >= 0", name="ck_document_versions_token_count"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(), primary_key=True)
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"), index=True)
    version: Mapped[int] = mapped_column(Integer())
    schema_version: Mapped[int] = mapped_column(Integer())
    language: Mapped[str] = mapped_column(String(_LANGUAGE_LENGTH))
    original_length: Mapped[int] = mapped_column(BigInteger())
    node_count: Mapped[int] = mapped_column(Integer())
    token_count: Mapped[int] = mapped_column(Integer())
    original_sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Derived per-version quality (ADR 0026 D2): nullable because versions stored before F4-06
    # carry an honest unknown, never a synthesized state.
    quality_state: Mapped[str | None] = mapped_column(String(16), nullable=True)
    quality_reasons: Mapped[list[str] | None] = mapped_column(sa.JSON, nullable=True)


class CanonicalNodeRow(Base):
    """The `canonical_nodes` table: one row per canonical node of one version.

    `node_type` and `reason` are CHECK-constrained to the domain vocabularies in migration 0005. The
    variant-specific columns (`level`, `alt`, `marker`, `code_language`, `fenced`, `reason`, `note`)
    are nullable because only some node types carry each; the repository fills exactly the ones the
    node's type uses, and reading back includes only the non-null ones, so the reconstructed
    document passes the model's `extra="forbid"` validation.
    """

    __tablename__ = "canonical_nodes"
    __table_args__ = (
        UniqueConstraint("version_id", "stable_id", name="uq_canonical_nodes_version_stable_id"),
        CheckConstraint(
            "node_type IN ('heading', 'paragraph', 'ordered_list', 'unordered_list', 'list_item', "
            "'quote', 'code_block', 'table', 'table_row', 'table_cell', 'image', 'footnote', "
            "'page_break', 'unsupported')",
            name="ck_canonical_nodes_node_type",
        ),
        CheckConstraint(
            "reason IN ('binary', 'empty', 'exceeds_limits', 'unknown_format') OR reason IS NULL",
            name="ck_canonical_nodes_unsupported_reason",
        ),
        CheckConstraint("ordinal >= 0", name="ck_canonical_nodes_ordinal"),
        CheckConstraint("span_start >= 0 AND span_end >= span_start", name="ck_canonical_nodes_span"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(), primary_key=True)
    version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("document_versions.id"))
    stable_id: Mapped[str] = mapped_column(String(_STABLE_ID_LENGTH))
    node_type: Mapped[str] = mapped_column(String(32))
    parent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("canonical_nodes.id"))
    ordinal: Mapped[int] = mapped_column(Integer())
    level: Mapped[int | None] = mapped_column(Integer())
    alt: Mapped[str | None] = mapped_column(String(1000))
    marker: Mapped[str | None] = mapped_column(String(64))
    code_language: Mapped[str | None] = mapped_column(String(32))
    fenced: Mapped[bool | None] = mapped_column(Boolean())
    reason: Mapped[str | None] = mapped_column(String(32))
    note: Mapped[str | None] = mapped_column(String(200))
    language: Mapped[str | None] = mapped_column(String(_LANGUAGE_LENGTH))
    original_text: Mapped[str] = mapped_column(Text())
    normalized_text: Mapped[str] = mapped_column(Text())
    span_start: Mapped[int] = mapped_column(Integer())
    span_end: Mapped[int] = mapped_column(Integer())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class CanonicalTokenRow(Base):
    """The `canonical_tokens` table, keyed by the domain's token identity.

    The composite primary key `(version_id, node_stable_id, ordinal)` is also the by-version index
    version-scanned reads use, and the composite foreign key to
    `canonical_nodes (version_id, stable_id)` is what makes "every token's node exists in the same
    version" a storage guarantee rather than a hope.
    """

    __tablename__ = "canonical_tokens"
    __table_args__ = (
        ForeignKeyConstraint(
            ["version_id", "node_stable_id"],
            ["canonical_nodes.version_id", "canonical_nodes.stable_id"],
            name="fk_canonical_tokens_node",
        ),
        CheckConstraint("ordinal >= 0", name="ck_canonical_tokens_ordinal"),
        CheckConstraint("span_start >= 0 AND span_end >= span_start", name="ck_canonical_tokens_span"),
    )

    version_id: Mapped[uuid.UUID] = mapped_column(Uuid(), primary_key=True)
    node_stable_id: Mapped[str] = mapped_column(String(_STABLE_ID_LENGTH), primary_key=True)
    ordinal: Mapped[int] = mapped_column(Integer(), primary_key=True)
    span_start: Mapped[int] = mapped_column(Integer())
    span_end: Mapped[int] = mapped_column(Integer())
    normalized_text: Mapped[str] = mapped_column(String(_TOKEN_TEXT_LENGTH))


# The variant-specific column each node type reads and writes, in model field name order. A node type
# absent from this map is a leaf with no extra fields; `children` is structural and handled by the walk.
_VARIANT_COLUMNS: dict[str, tuple[str, ...]] = {
    "heading": ("level",),
    "image": ("alt",),
    "footnote": ("marker",),
    "code_block": ("code_language", "fenced"),
    "unsupported": ("reason", "note"),
}


def _node_to_payload(row: CanonicalNodeRow, children: list[dict[str, object]]) -> dict[str, object]:
    """Convert one node row into the shape `CanonicalDocument.model_validate` accepts."""
    payload: dict[str, object] = {
        "type": row.node_type,
        "stable_id": row.stable_id,
        "ordinal": row.ordinal,
        "span": {"start": row.span_start, "end": row.span_end},
        "original_text": row.original_text,
        "normalized_text": row.normalized_text,
        "language": row.language,
    }
    for column in _VARIANT_COLUMNS.get(row.node_type, ()):
        value = getattr(row, column)
        # Only fields the node actually carries are included: a None on a type-specific column is an
        # absent field, and the model's extra="forbid" rejects the rest.
        if value is not None:
            payload[column] = value
    if children:
        payload["children"] = children
    return payload


def _rows_to_document(
    version_row: DocumentVersionRow, node_rows: list[CanonicalNodeRow], token_rows: list[CanonicalTokenRow]
) -> CanonicalDocument:
    """Rebuild the validated document from flat rows: attach children, then let the model validate."""
    by_id = {row.id: row for row in node_rows}
    children_by_parent: dict[uuid.UUID, list[CanonicalNodeRow]] = {}
    roots: list[CanonicalNodeRow] = []
    for row in sorted(node_rows, key=lambda item: item.ordinal):
        if row.parent_id is None:
            roots.append(row)
        else:
            parent = by_id.get(row.parent_id)
            if parent is None:
                raise ValueError(f"canonical node {row.stable_id} references missing parent row {row.parent_id}")
            children_by_parent.setdefault(row.parent_id, []).append(row)

    def build(row: CanonicalNodeRow) -> dict[str, object]:
        return _node_to_payload(
            row,
            [build(child) for child in children_by_parent.get(row.id, [])],
        )

    document = CanonicalDocument.model_validate(
        {
            "schema_version": version_row.schema_version,
            "language": version_row.language,
            "original_length": version_row.original_length,
            "nodes": [build(row) for row in sorted(roots, key=lambda item: item.ordinal)],
            "tokens": [
                {
                    "node_stable_id": row.node_stable_id,
                    "ordinal": row.ordinal,
                    "span": {"start": row.span_start, "end": row.span_end},
                    "normalized_text": row.normalized_text,
                }
                # Canonical order on read: grouped by node, then by ordinal — the order the writer
                # produces and the range endpoint (F2-04) consumes.
                for row in sorted(token_rows, key=lambda item: (item.node_stable_id, item.ordinal))
            ],
        }
    )

    # The model validates shape and internal consistency; only the repository can check that what was
    # rebuilt is what the version row claims to summarize.
    node_count = len(iter_nodes(document.nodes))
    if node_count != version_row.node_count or len(document.tokens) != version_row.token_count:
        raise ValueError(
            f"stored counts for version {version_row.id} disagree with its rows "
            f"(nodes {node_count} != {version_row.node_count} or "
            f"tokens {len(document.tokens)} != {version_row.token_count})"
        )
    if document.schema_version != CANONICAL_SCHEMA_VERSION:  # pragma: no cover - model already rejects
        raise ValueError(f"stored schema version {document.schema_version} is not readable")
    return document


class SqlAlchemyCanonicalRepository:
    """Canonical versions, nodes, and tokens in PostgreSQL, behind the `CanonicalRepository` port."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def save_version(
        self,
        document_id: str,
        document: CanonicalDocument,
        *,
        version_id: str,
        version: int,
        original_sha256: str,
        created_at: datetime,
        quality_state: str | None = None,
        quality_reasons: tuple[str, ...] = (),
    ) -> CanonicalVersionRecord:
        if version < 1:
            raise ValueError("canonical version numbers start at 1")
        if document.schema_version != CANONICAL_SCHEMA_VERSION:
            raise ValueError(f"cannot store a canonical document of schema version {document.schema_version}")

        version_uuid = _as_uuid(version_id)
        document_uuid = _as_uuid(document_id)
        flat = iter_nodes(document.nodes)

        node_ids: dict[str, uuid.UUID] = {}
        rows: list[CanonicalNodeRow] = []

        def add_node(node: CanonicalNode, parent_stable_id: str | None) -> None:
            row_id = uuid.uuid4()
            node_ids[node.stable_id] = row_id
            # Type-specific fields are read dynamically: only some node variants carry each, so the
            # union type has none of them as a common attribute. The model guarantees the shape.
            reason = getattr(node, "reason", None)
            rows.append(
                CanonicalNodeRow(
                    id=row_id,
                    version_id=version_uuid,
                    stable_id=node.stable_id,
                    node_type=node.type.value,
                    parent_id=node_ids[parent_stable_id] if parent_stable_id is not None else None,
                    ordinal=node.ordinal,
                    level=getattr(node, "level", None),
                    alt=getattr(node, "alt", None),
                    marker=getattr(node, "marker", None),
                    code_language=getattr(node, "code_language", None),
                    fenced=getattr(node, "fenced", None),
                    reason=str(reason.value) if reason is not None else None,
                    note=getattr(node, "note", None),
                    language=node.language,
                    original_text=node.original_text,
                    normalized_text=node.normalized_text,
                    span_start=node.span.start,
                    span_end=node.span.end,
                    created_at=created_at,
                )
            )
            for child in getattr(node, "children", ()):
                add_node(child, node.stable_id)

        for node in document.nodes:
            add_node(node, None)

        with SqlSession(self._engine) as session:
            session.add(
                DocumentVersionRow(
                    id=version_uuid,
                    document_id=document_uuid,
                    version=version,
                    schema_version=document.schema_version,
                    language=document.language,
                    original_length=document.original_length,
                    node_count=len(flat),
                    token_count=len(document.tokens),
                    original_sha256=original_sha256,
                    created_at=created_at,
                    quality_state=quality_state,
                    quality_reasons=list(quality_reasons) if quality_reasons else None,
                )
            )
            try:
                # Flush explicitly after each tier: commit would auto-flush in arbitrary insertion
                # order, and the token FK requires the version and node rows to exist first. A
                # manual flush makes the dependency order the ordering, not a flush-order
                # coincidence. Every flush stays inside the guarded region, so a duplicate version
                # or any constraint violation reports as ValueError.
                session.flush()
                session.add_all(rows)
                session.flush()
                session.add_all(
                    CanonicalTokenRow(
                        version_id=version_uuid,
                        node_stable_id=token.node_stable_id,
                        ordinal=token.ordinal,
                        span_start=token.span.start,
                        span_end=token.span.end,
                        normalized_text=token.normalized_text,
                    )
                    for token in document.tokens
                )
                session.commit()
            except IntegrityError as error:
                # A repeated (document, version) or version id; a missing document reports the same
                # way and the caller has ruled it out by construction.
                raise ValueError(
                    f"canonical version {version} of document {document_id} already exists "
                    "or violates a canonical constraint"
                ) from error
        return CanonicalVersionRecord(
            id=version_id,
            document_id=document_id,
            version=version,
            document=document,
            original_sha256=original_sha256,
            created_at=created_at,
            quality_state=quality_state,
            quality_reasons=quality_reasons,
        )

    def get_version(self, document_id: str, version: int) -> CanonicalVersionRecord | None:
        with SqlSession(self._engine) as session:
            version_row = session.scalar(
                select(DocumentVersionRow).where(
                    DocumentVersionRow.document_id == _as_uuid(document_id),
                    DocumentVersionRow.version == version,
                )
            )
            if version_row is None:
                # A version of another document is indistinguishable from a missing version here; the
                # use case denies both with the same error, as with documents and uploads.
                return None
            return self._load_record(session, version_row)

    def get_version_by_id(self, document_id: str, version_id: str) -> CanonicalVersionRecord | None:
        """Return the version pinned by its row id, fully re-validated, or None (ADR 0026 D3)."""
        with SqlSession(self._engine) as session:
            version_row = session.scalar(
                select(DocumentVersionRow).where(
                    DocumentVersionRow.document_id == _as_uuid(document_id),
                    DocumentVersionRow.id == _as_uuid(version_id),
                )
            )
            if version_row is None:
                return None
            return self._load_record(session, version_row)

    def latest_version(self, document_id: str) -> CanonicalVersionRecord | None:
        with SqlSession(self._engine) as session:
            version_row = session.scalar(
                select(DocumentVersionRow)
                .where(DocumentVersionRow.document_id == _as_uuid(document_id))
                .order_by(DocumentVersionRow.version.desc())
                .limit(1)
            )
            if version_row is None:
                return None
            return self._load_record(session, version_row)

    def tokens_in_range(
        self,
        document_id: str,
        version: int,
        node_stable_id: str,
        *,
        first_ordinal: int,
        last_ordinal: int,
    ) -> tuple[CanonicalToken, ...]:
        with SqlSession(self._engine) as session:
            version_row = session.scalar(
                select(DocumentVersionRow).where(
                    DocumentVersionRow.document_id == _as_uuid(document_id),
                    DocumentVersionRow.version == version,
                )
            )
            if version_row is None:
                return ()
            rows = session.scalars(
                select(CanonicalTokenRow)
                .where(
                    CanonicalTokenRow.version_id == version_row.id,
                    CanonicalTokenRow.node_stable_id == node_stable_id,
                    CanonicalTokenRow.ordinal >= first_ordinal,
                    CanonicalTokenRow.ordinal <= last_ordinal,
                )
                .order_by(CanonicalTokenRow.ordinal)
            ).all()
            return tuple(
                CanonicalToken(
                    node_stable_id=row.node_stable_id,
                    ordinal=row.ordinal,
                    span=SourceSpan(start=row.span_start, end=row.span_end),
                    normalized_text=row.normalized_text,
                )
                for row in rows
            )

    # ------------------------------------------------------------------ range reads (F2-04)

    def version_summary(self, document_id: str, version: int) -> CanonicalVersionSummary | None:
        """Return a version's identity and counts without loading its nodes or tokens.

        The version row is the manifest: its id is the strong ETag (versions are immutable), its
        counts bound pagination, and its language/schema the client needs before reading. None when
        the document has no such version — the caller decides between 404 and 412.
        """
        with SqlSession(self._engine) as session:
            row = session.scalar(
                select(DocumentVersionRow).where(
                    DocumentVersionRow.document_id == _as_uuid(document_id),
                    DocumentVersionRow.version == version,
                )
            )
            if row is None:
                return None
            return CanonicalVersionSummary(
                version_id=str(row.id),
                version=row.version,
                schema_version=row.schema_version,
                language=row.language,
                node_count=row.node_count,
                token_count=row.token_count,
                original_sha256=row.original_sha256,
                created_at=row.created_at,
                quality_state=row.quality_state,
                quality_reasons=tuple(row.quality_reasons or ()),
            )

    def latest_version_number(self, document_id: str) -> int | None:
        """Return the highest stored version number for a document, or None when there is none."""
        with SqlSession(self._engine) as session:
            return session.scalar(
                select(DocumentVersionRow.version)
                .where(DocumentVersionRow.document_id == _as_uuid(document_id))
                .order_by(DocumentVersionRow.version.desc())
                .limit(1)
            )

    def has_node(self, document_id: str, version: int, node_stable_id: str) -> bool:
        """Return whether a stable id exists in the version, at any tree depth.

        The token-range endpoint's existence check: an empty token range is honest for a real node
        (a heading has none) but a missing node is a client error the endpoint must distinguish.
        """
        with SqlSession(self._engine) as session:
            version_row = session.scalar(
                select(DocumentVersionRow.id).where(
                    DocumentVersionRow.document_id == _as_uuid(document_id),
                    DocumentVersionRow.version == version,
                )
            )
            if version_row is None:
                return False
            return (
                session.scalar(
                    select(CanonicalNodeRow.id).where(
                        CanonicalNodeRow.version_id == version_row,
                        CanonicalNodeRow.stable_id == node_stable_id,
                    )
                )
                is not None
            )

    def content_page(
        self,
        document_id: str,
        version: int,
        *,
        after_span_start: int,
        after_stable_id: str,
        limit: int,
    ) -> tuple[CanonicalNode, ...] | None:
        """Return the next page of top-level nodes in document order, subtrees embedded.

        Document order is `(span_start, stable_id)`: parents strictly contain their children, so
        top-level nodes never overlap and the pair is a stable total order over an immutable
        version. `after_*` is the last delivered node's pair; the page is everything strictly
        following it, up to `limit` top-level nodes with their full descendant trees. None when the
        version does not exist; an empty tuple is the honest end-of-document page.

        Subtrees are expanded by parent sets, not by loading the whole version: the page's rows,
        then their children, then grandchildren, until the expansion closes.
        """
        with SqlSession(self._engine) as session:
            version_row = session.scalar(
                select(DocumentVersionRow).where(
                    DocumentVersionRow.document_id == _as_uuid(document_id),
                    DocumentVersionRow.version == version,
                )
            )
            if version_row is None:
                return None
            page_rows = session.scalars(
                select(CanonicalNodeRow)
                .where(
                    CanonicalNodeRow.version_id == version_row.id,
                    CanonicalNodeRow.parent_id.is_(None),
                    tuple_(CanonicalNodeRow.span_start, CanonicalNodeRow.stable_id)
                    > (after_span_start, after_stable_id),
                )
                .order_by(CanonicalNodeRow.span_start, CanonicalNodeRow.stable_id)
                .limit(limit)
            ).all()
            if not page_rows:
                return ()

            # Expand the page's subtrees level by level: one query per depth, not per node. Depth is
            # bounded by the model's own structure (list/table nesting), and every fetched row is
            # reachable from a page node, so nothing outside the page is ever returned.
            rows_by_id = {row.id: row for row in page_rows}
            children_by_parent: dict[uuid.UUID, list[CanonicalNodeRow]] = {}
            frontier: list[uuid.UUID] = [row.id for row in page_rows]
            while frontier:
                child_rows = session.scalars(
                    select(CanonicalNodeRow).where(
                        CanonicalNodeRow.version_id == version_row.id,
                        CanonicalNodeRow.parent_id.in_(frontier),
                    )
                ).all()
                for child in child_rows:
                    children_by_parent.setdefault(child.parent_id, []).append(child)  # type: ignore[arg-type]
                    rows_by_id.setdefault(child.id, child)
                frontier = [child.id for child in child_rows]

            def build(row: CanonicalNodeRow) -> dict[str, object]:
                return _node_to_payload(row, [build(child) for child in children_by_parent.get(row.id, [])])

            node_adapter: TypeAdapter[CanonicalNode] = TypeAdapter(CanonicalNode)
            return tuple(node_adapter.validate_python(build(row)) for row in page_rows)

    def tokens_in_document_order(
        self,
        document_id: str,
        version: int,
    ) -> tuple[CanonicalToken, ...]:
        with SqlSession(self._engine) as session:
            version_row = session.scalar(
                select(DocumentVersionRow).where(
                    DocumentVersionRow.document_id == _as_uuid(document_id),
                    DocumentVersionRow.version == version,
                )
            )
            if version_row is None:
                return ()
            rows = session.scalars(
                select(CanonicalTokenRow)
                .where(CanonicalTokenRow.version_id == version_row.id)
                .order_by(
                    CanonicalTokenRow.span_start,
                    CanonicalTokenRow.node_stable_id,
                    CanonicalTokenRow.ordinal,
                )
            ).all()
            return tuple(
                CanonicalToken(
                    node_stable_id=row.node_stable_id,
                    ordinal=row.ordinal,
                    span=SourceSpan(start=row.span_start, end=row.span_end),
                    normalized_text=row.normalized_text,
                )
                for row in rows
            )

    def purge_document(self, document_id: str) -> tuple[int, int]:
        """Delete every version, node, and token of a document; return (versions, tokens) removed.

        Part of the deletion sweep (package F2-05). Idempotent: a document with no versions returns
        (0, 0). Children are deleted before their version rows so the token-to-node and node-to-
        version foreign keys never see a dangling parent.
        """
        with SqlSession(self._engine) as session:
            version_rows = list(
                session.scalars(
                    select(DocumentVersionRow).where(DocumentVersionRow.document_id == _as_uuid(document_id))
                ).all()
            )
            if not version_rows:
                return (0, 0)
            version_ids = [row.id for row in version_rows]
            token_count = 0
            for version_id in version_ids:
                token_count += len(
                    list(
                        session.scalars(
                            select(CanonicalTokenRow).where(CanonicalTokenRow.version_id == version_id)
                        ).all()
                    )
                )
            session.execute(sa.delete(CanonicalTokenRow).where(CanonicalTokenRow.version_id.in_(version_ids)))
            session.execute(sa.delete(CanonicalNodeRow).where(CanonicalNodeRow.version_id.in_(version_ids)))
            session.execute(sa.delete(DocumentVersionRow).where(DocumentVersionRow.id.in_(version_ids)))
            session.commit()
            return (len(version_rows), token_count)

    def _load_record(self, session: SqlSession, version_row: DocumentVersionRow) -> CanonicalVersionRecord:
        node_rows = list(
            session.scalars(
                select(CanonicalNodeRow)
                .where(CanonicalNodeRow.version_id == version_row.id)
                .order_by(CanonicalNodeRow.ordinal)
            )
        )
        token_rows = list(
            session.scalars(select(CanonicalTokenRow).where(CanonicalTokenRow.version_id == version_row.id))
        )
        document = _rows_to_document(version_row, node_rows, token_rows)
        return CanonicalVersionRecord(
            id=str(version_row.id),
            document_id=str(version_row.document_id),
            version=version_row.version,
            document=document,
            original_sha256=version_row.original_sha256,
            created_at=version_row.created_at,
            quality_state=version_row.quality_state,
            quality_reasons=tuple(version_row.quality_reasons or ()),
        )
