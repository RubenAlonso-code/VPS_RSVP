"""Canonical content endpoints: range reads, token ranges, and Markdown export (F2-04).

Transport for the content use cases (`app.application.content`), adding no policy of its own:
ownership and cursor/ETag semantics live in the service. This module owns only the HTTP contract:

- `ETag` carries the immutable version row id on every content response; `If-None-Match` hits are
  304, and `If-Match` mismatches are 412 — the predictable stale-request failure the plan demands.
- The export response is `text/markdown` with a content-disposition-safe attachment filename.
- No internal object key ever appears in a payload; the content API speaks canonical content,
  stable ids, and spans only.

Routes read through `ActorDep` — the content API is read-only by construction.
"""

from __future__ import annotations

import json
import urllib.parse
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field

from app.api.errors import request_id_of
from app.api.schemas import CanonicalNodePayload
from app.api.security import ActorDep
from app.application.content import ContentService, NodePreview
from app.domain.canonical import CanonicalToken
from app.domain.errors import AuthorizationDenied, InvalidValue
from app.settings.config import Settings, get_settings

router = APIRouter(tags=["content"])

SettingsDep = Annotated[Settings, Depends(get_settings)]

_FORBIDDEN_DETAIL = "You do not have access to this resource."


class _PreconditionFailed(Exception):
    """Raised internally when an `If-Match` precondition does not hold."""


def get_content_service(request: Request) -> ContentService:
    """Return the process-wide content service installed on the application state."""
    service = getattr(request.app.state, "content_service", None)
    if service is None:
        # A missing service is a wiring mistake, not a client error, and stays out of every envelope.
        raise RuntimeError("no content service was installed on the application state")
    return service


ContentServiceDep = Annotated[ContentService, Depends(get_content_service)]


def _version_param(request: Request) -> int | None:
    """The pinned version from the query string, already validated by FastAPI."""
    raw = request.query_params.get("version")
    return int(raw) if raw is not None else None


def _etag_of(manifest_version_id: str) -> str:
    """The strong validator: the immutable version row id, quoted per RFC 9110."""
    return f'"{manifest_version_id}"'


def _check_preconditions(request: Request, version_id: str, *, if_none_match_is_304: bool) -> str:
    """Evaluate `If-Match`/`If-None-Match` against the version identity; return the ETag header.

    A precondition evaluated against the *pinned* version is deterministic: the service pinned the
    version before this runs, so there is no race between validation and content.
    """
    if_match = request.headers.get("if-match")
    if if_match is not None:
        candidates = {tag.strip().removeprefix("W/") for tag in if_match.split(",")}
        if "*" not in candidates and _etag_of(version_id) not in candidates:
            raise _PreconditionFailed()
    if_none_match = request.headers.get("if-none-match")
    if if_none_match is not None and if_none_match_is_304:
        candidates = {tag.strip() for tag in if_none_match.split(",")}
        if "*" in candidates or _etag_of(version_id) in candidates:
            raise _NotModified(_etag_of(version_id))
    return _etag_of(version_id)


class _NotModified(Exception):
    def __init__(self, etag: str) -> None:
        self.etag = etag


class ContentPageResponse(BaseModel):
    """One page of top-level nodes plus its traversal cursor."""

    document_id: str
    version_id: str = Field(description="The immutable version identity; use it as the ETag.")
    version: int
    schema_version: int
    language: str
    node_count: int
    token_count: int
    nodes: list[CanonicalNodePayload]
    next_cursor: str | None
    has_more: bool


class PlaybackTokensResponse(BaseModel):
    """Every token of one version in presentation order, for the fixed-RSVP plan (F3-03)."""

    document_id: str
    version_id: str
    version: int
    language: str | None = Field(
        default=None,
        description="The version's BCP-47 language tag, when known — the reader's reading-direction evidence (F6-04).",
    )
    token_count: int
    tokens: list[dict[str, Any]]
    model_mode: str = Field(
        description="The active model policy, e.g. 'disabled' — the reader hides its support-level note when the policy is not active.",
        examples=["disabled"],
    )


class TokenRangeResponse(BaseModel):
    """One node's tokens in the requested ordinal range."""

    document_id: str
    version_id: str
    version: int
    node_stable_id: str
    first_ordinal: int
    last_ordinal: int
    tokens: list[dict[str, Any]]


def _token_payload(token: CanonicalToken) -> dict[str, Any]:
    return {
        "node_stable_id": token.node_stable_id,
        "ordinal": token.ordinal,
        "span": {"start": token.span.start, "end": token.span.end},
        "normalized_text": token.normalized_text,
    }


@router.get(
    "/api/v1/documents/{document_id}/content",
    response_model=ContentPageResponse,
    summary="Read one page of a document's canonical content",
)
def read_content_page(
    document_id: str,
    request: Request,
    context: ActorDep,
    content: ContentServiceDep,
    cursor: str | None = Query(default=None, description="Opaque cursor from the previous page."),
    limit: int | None = Query(default=None, ge=1, le=100, description="Top-level nodes per page (default 20)."),
) -> Response:
    """Return a page of top-level nodes in document order, subtrees embedded.

    Omit `cursor` for the first page; follow `next_cursor` until `has_more` is false. `version`
    pins an explicit version; without it the page reads the latest version at traversal start, and
    the cursor keeps the traversal pinned to that version even if a new one lands mid-read.
    """
    try:
        page = content.read_page(
            actor=context.actor,
            document_id=document_id,
            requested_version=_version_param(request),
            cursor=cursor,
            limit=limit,
            request_id=request_id_of(request),
        )
        etag = _check_preconditions(request, page.manifest.version_id, if_none_match_is_304=True)
    except AuthorizationDenied:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_FORBIDDEN_DETAIL) from None
    except InvalidValue as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from None
    except _NotModified as modified:
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers={"ETag": modified.etag})
    except _PreconditionFailed:
        raise HTTPException(status_code=status.HTTP_412_PRECONDITION_FAILED, detail="version has changed") from None

    body = ContentPageResponse(
        document_id=document_id,
        version_id=page.manifest.version_id,
        version=page.manifest.version,
        schema_version=page.manifest.schema_version,
        language=page.manifest.language,
        node_count=page.manifest.node_count,
        token_count=page.manifest.token_count,
        nodes=[CanonicalNodePayload.model_validate(node.model_dump(mode="json")) for node in page.nodes],
        next_cursor=page.next_cursor,
        has_more=page.has_more,
    ).model_dump(mode="json")
    return Response(content=_json_bytes(body), media_type="application/json", headers={"ETag": etag})


def _json_bytes(payload: object) -> bytes:
    return json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")


@router.get(
    "/api/v1/documents/{document_id}/content/tokens",
    response_model=TokenRangeResponse,
    summary="Read a node's tokens in an ordinal range",
)
def read_token_range(
    document_id: str,
    request: Request,
    context: ActorDep,
    content: ContentServiceDep,
    node_stable_id: str = Query(description="The node whose tokens to read."),
    first_ordinal: int = Query(ge=0, description="First token ordinal (inclusive)."),
    last_ordinal: int = Query(ge=0, description="Last token ordinal (inclusive)."),
) -> TokenRangeResponse:
    """Return one node's tokens with `first_ordinal <= ordinal <= last_ordinal`, in ordinal order."""
    try:
        manifest, tokens = content.read_token_range(
            actor=context.actor,
            document_id=document_id,
            requested_version=_version_param(request),
            node_stable_id=node_stable_id,
            first_ordinal=first_ordinal,
            last_ordinal=last_ordinal,
            request_id=request_id_of(request),
        )
    except AuthorizationDenied:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_FORBIDDEN_DETAIL) from None
    except InvalidValue as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from None
    return TokenRangeResponse(
        document_id=document_id,
        version_id=manifest.version_id,
        version=manifest.version,
        node_stable_id=node_stable_id,
        first_ordinal=first_ordinal,
        last_ordinal=last_ordinal,
        tokens=[_token_payload(token) for token in tokens],
    )


@router.get(
    "/api/v1/documents/{document_id}/tokens",
    response_model=PlaybackTokensResponse,
    summary="Read every token of one version in presentation order",
)
def read_playback_tokens(
    document_id: str,
    request: Request,
    context: ActorDep,
    content: ContentServiceDep,
    settings: SettingsDep,
) -> PlaybackTokensResponse:
    """The fixed-RSVP plan's input: all tokens, in document order, pinned to one version.

    A whole-list read by design: the player builds the timing plan before playing so playback
    survives network loss (F3-03). Bounded by the ingestion size cap.
    """
    try:
        manifest, tokens = content.read_tokens_for_playback(
            actor=context.actor,
            document_id=document_id,
            requested_version=_version_param(request),
            request_id=request_id_of(request),
        )
    except AuthorizationDenied:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_FORBIDDEN_DETAIL) from None
    except InvalidValue as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from None
    return PlaybackTokensResponse(
        document_id=document_id,
        version_id=manifest.version_id,
        version=manifest.version,
        language=manifest.language,
        token_count=len(tokens),
        tokens=[_token_payload(token) for token in tokens],
        model_mode=settings.model_mode,
    )


@router.get(
    "/api/v1/documents/{document_id}/export",
    summary="Export a document version as Markdown",
    response_class=Response,
)
def export_document(
    document_id: str,
    request: Request,
    context: ActorDep,
    content: ContentServiceDep,
) -> Response:
    """Return the enriched Markdown rendering of one version as a safe attachment.

    The filename derives from the document title with control characters, quotes, and path
    separators removed; non-ASCII titles ride in `filename*` (RFC 5987). The rendering contains no
    active content by construction — treat it as untrusted at render time anyway.
    """
    try:
        exported = content.export_markdown(
            actor=context.actor,
            document_id=document_id,
            requested_version=_version_param(request),
            request_id=request_id_of(request),
        )
        etag = _check_preconditions(request, exported.version_id, if_none_match_is_304=True)
    except AuthorizationDenied:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_FORBIDDEN_DETAIL) from None
    except InvalidValue as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from None
    except _NotModified as modified:
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers={"ETag": modified.etag})
    except _PreconditionFailed:
        raise HTTPException(status_code=status.HTTP_412_PRECONDITION_FAILED, detail="version has changed") from None

    quoted = urllib.parse.quote(exported.filename, safe=" ")
    return Response(
        content=exported.markdown.encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
        headers={
            "ETag": etag,
            "Content-Disposition": f"attachment; filename=\"{exported.filename}\"; filename*=UTF-8''{quoted}",
        },
    )


@router.get(
    "/api/v1/documents/{document_id}/nodes/{node_stable_id}/preview",
    summary="Preview a node's original source slice (ADR 0026 D3)",
)
def preview_node_source(
    document_id: str,
    node_stable_id: str,
    request: Request,
    context: ActorDep,
    content: ContentServiceDep,
    version_id: str = Query(..., description="The immutable version row id (strong ETag) to preview against."),
) -> NodePreview:
    """Return the original bytes behind one node of one immutable version.

    Read-only provenance: the read pins the version by its row id, so a later correction appending
    a new version never changes what this endpoint returns. The stored original is streamed once
    and sliced by the node's span — never a live mutable object.
    """
    try:
        preview = content.preview_node(
            actor=context.actor,
            document_id=document_id,
            version_id=version_id,
            node_stable_id=node_stable_id,
            request_id=request_id_of(request),
        )
    except AuthorizationDenied:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_FORBIDDEN_DETAIL) from None
    except InvalidValue as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from None
    return preview


__all__ = ["ContentPageResponse", "TokenRangeResponse", "get_content_service", "router"]
