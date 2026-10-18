"""The content use cases: authorized range reads, token ranges, and Markdown export (F2-04).

Transport-free, like every application service: the endpoints translate domain failures into HTTP;
this module owns the policy. Range semantics:

- **Document order is `(span_start, stable_id)`.** Parents strictly contain their children (F2-01),
  so top-level nodes never overlap and the pair is a stable total order over an immutable version.
- **The cursor pins the version.** A paginated traversal can never straddle two versions: the
  cursor carries the document id and version it was minted for, and reuse against another document
  or version is a validation error, not a silent restart.
- **The ETag is the immutable version row id.** Versions are never rewritten, only superseded, so
  `version_id` is a strong validator by construction. Precondition evaluation (If-Match,
  If-None-Match) lives in the transport; the service hands it the identity.
- **A stale mutable request fails predictably.** Pinning `latest` returns the version that was
  latest at read time plus its ETag; once a new version supersedes it, an `If-Match` against the
  old one is a 412 — never mixed-version content.

No internal object keys ever appear in results: canonical content, stable ids, and spans only.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
from dataclasses import dataclass

from app.application.ports import (
    AuditLog,
    CanonicalRepository,
    DocumentRepository,
    ObjectReferenceRepository,
    ObjectStorage,
)
from app.domain.authorization import Actor
from app.domain.canonical import CanonicalNode, CanonicalToken, SourceSpan, iter_nodes
from app.domain.errors import AuthorizationDenied, InvalidValue
from app.domain.markdown_export import export_markdown, safe_content_filename
from app.domain.uploads import Document

DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 100
_CURSOR_PREFIX = "cur1."
_PREVIEW_CHUNK_SIZE = 64 * 1024


@dataclass(frozen=True, slots=True)
class NodePreview:
    """One node's original slice (ADR 0026 D3): read-only provenance for a canonical node."""

    document_id: str
    version_id: str
    node_stable_id: str
    text: str
    span: SourceSpan
    source_bbox: object | None = None


@dataclass(frozen=True, slots=True)
class ContentManifest:
    """One version's identity and counts: the read-side manifest and ETag holder."""

    document_id: str
    version_id: str
    version: int
    schema_version: int
    language: str
    node_count: int
    token_count: int
    # Derived per-version quality (ADR 0026 D2): unknown for pre-F4-06 rows.
    quality_state: str | None = None
    quality_reasons: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ContentPage:
    """One page of top-level nodes in document order, subtrees embedded."""

    manifest: ContentManifest
    nodes: tuple[CanonicalNode, ...]
    next_cursor: str | None
    has_more: bool


@dataclass(frozen=True, slots=True)
class MarkdownExport:
    """One version's Markdown rendering, with its content-disposition-safe filename."""

    document_id: str
    version_id: str
    version: int
    markdown: str
    filename: str


def _encode_cursor(document_id: str, version: int, span_start: int, stable_id: str) -> str:
    raw = json.dumps(
        {"d": document_id, "v": version, "s": span_start, "i": stable_id}, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")
    return _CURSOR_PREFIX + base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_cursor(cursor: str) -> tuple[str, int, int, str]:
    """Decode a cursor, or raise `InvalidValue` — a malformed cursor is a client error, never a restart."""
    if not cursor.startswith(_CURSOR_PREFIX):
        raise InvalidValue("content cursor is not recognized")
    body = cursor[len(_CURSOR_PREFIX) :]
    try:
        payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        document_id = payload["d"]
        version = payload["v"]
        span_start = payload["s"]
        stable_id = payload["i"]
        if not (
            isinstance(document_id, str)
            and isinstance(version, int)
            and isinstance(span_start, int)
            and isinstance(stable_id, str)
        ):
            raise ValueError("cursor fields have the wrong types")
    except (ValueError, KeyError, binascii.Error) as error:
        raise InvalidValue("content cursor is malformed") from error
    return document_id, version, span_start, stable_id


class ContentService:
    """Authorized reads of immutable canonical versions: ranges, tokens, exports."""

    def __init__(
        self,
        *,
        documents: DocumentRepository,
        canonical: CanonicalRepository,
        audit: AuditLog,
        object_references: ObjectReferenceRepository | None = None,
        storage: ObjectStorage | None = None,
        bucket: str = "rsvp-private",
    ) -> None:
        self._documents = documents
        self._canonical = canonical
        self._audit = audit
        # Source-preview dependencies (ADR 0026 D3): the preview fetches the immutable original
        # from object storage and slices it, so it needs the reference and storage ports.
        self._object_references = object_references
        self._storage = storage
        self._bucket = bucket

    # ------------------------------------------------------------------ internal

    def _owned_document(self, actor: Actor, document_id: str, *, request_id: str | None, action: str) -> Document:
        document = self._documents.get(actor.tenant_id, document_id)
        if document is None or document.owner_user_id != actor.user_id:
            self._audit.record(
                action=action,
                outcome="denied",
                reason="document is absent or not owned by the actor",
                actor_user_id=actor.user_id,
                tenant_id=actor.tenant_id,
                request_id=request_id,
                resource_type="document",
                resource_id=document_id,
            )
            raise AuthorizationDenied()
        return document

    def _resolve_version(self, document_id: str, requested_version: int | None) -> tuple[ContentManifest, int]:
        """Pin the version a read sees: the requested one, or the latest at this moment.

        Returns the manifest (whose `version_id` is the ETag) and the pinned version number.
        """
        version = requested_version
        if version is None:
            version = self._canonical.latest_version_number(document_id)
            if version is None:
                raise InvalidValue("document has no canonical versions yet")
        summary = self._canonical.version_summary(document_id, version)
        if summary is None:
            raise InvalidValue(f"document has no canonical version {version}")
        return (
            ContentManifest(
                document_id=document_id,
                version_id=summary.version_id,
                version=summary.version,
                schema_version=summary.schema_version,
                language=summary.language,
                node_count=summary.node_count,
                token_count=summary.token_count,
                quality_state=summary.quality_state,
                quality_reasons=summary.quality_reasons,
            ),
            version,
        )

    # ------------------------------------------------------------------ reads

    def describe(
        self, *, actor: Actor, document_id: str, requested_version: int | None, request_id: str | None = None
    ) -> ContentManifest:
        """Return the manifest for a document's pinned version."""
        self._owned_document(actor, document_id, request_id=request_id, action="read_content")
        manifest, _version = self._resolve_version(document_id, requested_version)
        return manifest

    def preview_node(
        self,
        *,
        actor: Actor,
        document_id: str,
        version_id: str,
        node_stable_id: str,
        request_id: str | None = None,
    ) -> NodePreview:
        """Return one node's original slice (ADR 0026 D3): read-only provenance, audit-logged.

        The read pins the immutable version row by its id (the strong ETag), locates the node in
        the re-validated canonical tree, and slices the stored original — never a live mutable
        object. A span outside the stored original is an error, not a clamp.
        """
        self._owned_document(actor, document_id, request_id=request_id, action="preview_node")
        if self._object_references is None or self._storage is None:
            raise InvalidValue("source preview is not available in this deployment")
        record = self._canonical.get_version_by_id(document_id, version_id)
        if record is None:
            raise InvalidValue(f"document {document_id} has no version {version_id}")
        node = next((n for n in iter_nodes(record.document.nodes) if n.stable_id == node_stable_id), None)
        if node is None:
            raise InvalidValue(f"version {version_id} has no node {node_stable_id}")
        reference = self._object_references.find_latest_for_document(actor.tenant_id, document_id)
        if reference is None:
            raise InvalidValue("document has no stored original to preview")
        start, end = node.span.start, node.span.end
        if start < 0 or start > end:
            raise InvalidValue("node span is outside the stored original")
        # One streaming pass: the recorded digest is re-verified incrementally, and only the
        # chunks overlapping the span are retained -- the whole original is never materialized
        # in memory (cleanup P1 items 8-9).
        digest = hashlib.sha256()
        slice_chunks: list[bytes] = []
        offset = 0
        for chunk in self._storage.stream_object(
            bucket=self._bucket, key=reference.key, chunk_size=_PREVIEW_CHUNK_SIZE
        ):
            digest.update(chunk)
            chunk_end = offset + len(chunk)
            if chunk_end > start and offset < end:
                slice_chunks.append(chunk[max(start - offset, 0) : min(end - offset, len(chunk))])
            offset = chunk_end
        if reference.sha256_hex is not None and digest.hexdigest() != reference.sha256_hex:
            raise InvalidValue("stored original does not match its recorded digest; the object may be corrupted")
        if end > offset:
            raise InvalidValue("node span is outside the stored original")
        self._audit.record(
            action="preview_node",
            outcome="allowed",
            reason=f"node {node_stable_id} of version {version_id} previewed",
            actor_user_id=actor.user_id,
            tenant_id=actor.tenant_id,
            request_id=request_id,
            resource_type="document",
            resource_id=document_id,
        )
        return NodePreview(
            document_id=document_id,
            version_id=version_id,
            node_stable_id=node_stable_id,
            text=b"".join(slice_chunks).decode("utf-8"),
            span=SourceSpan(start=start, end=end),
            source_bbox=getattr(node, "source_bbox", None),
        )

    def read_page(
        self,
        *,
        actor: Actor,
        document_id: str,
        requested_version: int | None,
        cursor: str | None,
        limit: int | None,
        request_id: str | None = None,
    ) -> ContentPage:
        """Return the next page of top-level nodes after the cursor (or the first page)."""
        self._owned_document(actor, document_id, request_id=request_id, action="read_content")
        page_limit = DEFAULT_PAGE_SIZE if limit is None else min(max(limit, 1), MAX_PAGE_SIZE)

        after_span_start, after_stable_id = -1, ""
        pinned_version = requested_version
        if cursor is not None:
            cursor_document, cursor_version, after_span_start, after_stable_id = _decode_cursor(cursor)
            if cursor_document != document_id:
                raise InvalidValue("content cursor belongs to a different document")
            if requested_version is not None and cursor_version != requested_version:
                raise InvalidValue("content cursor belongs to a different version than the one requested")
            # The cursor's version is authoritative for the whole traversal.
            pinned_version = cursor_version

        manifest, version = self._resolve_version(document_id, pinned_version)

        # One extra node decides `has_more` without a second query.
        nodes = self._canonical.content_page(
            document_id,
            version,
            after_span_start=after_span_start,
            after_stable_id=after_stable_id,
            limit=page_limit + 1,
        )
        if nodes is None:
            raise InvalidValue(f"document has no canonical version {version}")
        has_more = len(nodes) > page_limit
        nodes = nodes[:page_limit]
        last = nodes[-1] if nodes else None
        next_cursor = (
            _encode_cursor(document_id, version, last.span.start, last.stable_id)
            if has_more and last is not None
            else None
        )
        return ContentPage(manifest=manifest, nodes=nodes, next_cursor=next_cursor, has_more=has_more)

    def read_token_range(
        self,
        *,
        actor: Actor,
        document_id: str,
        requested_version: int | None,
        node_stable_id: str,
        first_ordinal: int,
        last_ordinal: int,
        request_id: str | None = None,
    ) -> tuple[ContentManifest, tuple[CanonicalToken, ...]]:
        """Return one node's tokens in `[first_ordinal, last_ordinal]`, in ordinal order.

        A real node with no tokens in the range is an honest empty tuple (headings carry none); a
        node that does not exist in the version is a client error, so the two are distinguished.
        """
        self._owned_document(actor, document_id, request_id=request_id, action="read_content")
        manifest, version = self._resolve_version(document_id, requested_version)
        if first_ordinal < 0 or last_ordinal < first_ordinal:
            raise InvalidValue("token range bounds must satisfy 0 <= first_ordinal <= last_ordinal")
        if not self._canonical.has_node(document_id, version, node_stable_id):
            raise InvalidValue(f"version {version} has no node {node_stable_id}")
        tokens = self._canonical.tokens_in_range(
            document_id,
            version,
            node_stable_id,
            first_ordinal=first_ordinal,
            last_ordinal=last_ordinal,
        )
        return manifest, tokens

    def read_tokens_for_playback(
        self,
        *,
        actor: Actor,
        document_id: str,
        requested_version: int | None,
        request_id: str | None = None,
    ) -> tuple[ContentManifest, tuple[CanonicalToken, ...]]:
        """Every token of one version in presentation order (F3-03 fixed-RSVP plan input).

        The player must build the whole timing plan before playing — playback continues offline — so
        this is a whole-document read by design, bounded by the ingestion size cap. Version pinning
        follows the same rule as the page reads.
        """
        self._owned_document(actor, document_id, request_id=request_id, action="read_content")
        manifest, version = self._resolve_version(document_id, requested_version)
        return manifest, self._canonical.tokens_in_document_order(document_id, version)

    def export_markdown(
        self, *, actor: Actor, document_id: str, requested_version: int | None, request_id: str | None = None
    ) -> MarkdownExport:
        """Render one version as Markdown with a content-disposition-safe filename."""
        document = self._owned_document(actor, document_id, request_id=request_id, action="export_document")
        manifest, version = self._resolve_version(document_id, requested_version)
        record = self._canonical.get_version(document_id, version)
        if record is None:  # pragma: no cover - the manifest just proved the version exists
            raise InvalidValue(f"document has no canonical version {version}")
        return MarkdownExport(
            document_id=document_id,
            version_id=manifest.version_id,
            version=version,
            markdown=export_markdown(record.document, title=document.title),
            filename=safe_content_filename(document.title or "export"),
        )
