"""The reading API (F3-04): sessions, idempotent batched events, positions, and summaries.

Every route is owner-scoped like the content API. The batch route is the interesting contract:
retried batches are idempotent (duplicates are reported, not re-ingested), late events are accepted
with an honest `is_late` flag, and unknown event types are rejected at the edge with 422.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field

from app.api.security import ActorDep, WriterDep
from app.application.reading import ReadingService
from app.domain.errors import AuthorizationDenied
from app.domain.reading import InvalidReading, ReadingPosition

router = APIRouter()


def request_id_of(request: Request) -> str | None:
    return request.headers.get("x-request-id")


_FORBIDDEN_DETAIL = "forbidden"


def _service(request: Request) -> ReadingService:
    service = getattr(request.app.state, "reading_service", None)
    if service is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="reading service unavailable")
    return service


class SessionCreated(BaseModel):
    """The registered session, echoed with the server view."""

    model_config = ConfigDict(extra="forbid")

    document_id: str
    session_id: str
    device_id: str
    mode: str
    version: int | None


class RegisterSessionRequest(BaseModel):
    """A client-generated session; re-posting the same session id is a no-op."""

    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(description="Client-generated UUID session identity.")
    device_id: str = Field(min_length=1, max_length=128, description="Stable client device identifier.")
    mode: str = Field(description="The mode the session started in: 'traditional' or 'rsvp'.")
    version: int | None = Field(default=None, ge=1, description="The canonical version being read, when known.")


class EventBatchRequest(BaseModel):
    """One batch of client-generated events, numbered per device."""

    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(description="The session the events belong to (client UUID).")
    device_id: str = Field(min_length=1, max_length=128)
    events: list[dict[str, Any]] = Field(
        min_length=1,
        max_length=500,
        description="Events with {id, seq, type, occurred_at, payload?, version?}.",
    )


class EventBatchResult(BaseModel):
    """Per-event outcomes; `late` events were accepted but did not advance their device."""

    model_config = ConfigDict(extra="forbid")

    accepted: list[str]
    duplicates: list[str]
    late: list[str]


class PositionPutRequest(BaseModel):
    """A resumable position anchored to canonical token identity."""

    model_config = ConfigDict(extra="forbid")

    device_id: str = Field(min_length=1, max_length=128)
    version: int = Field(ge=1)
    node_stable_id: str = Field(min_length=1, max_length=64)
    token_ordinal: int = Field(ge=0)
    mode: str = Field(description="'traditional' or 'rsvp'.")
    detail: dict[str, Any] | None = Field(default=None, description="Opaque mode-specific anchor detail.")


class PositionResponse(BaseModel):
    """One device's current position, or 404 when it has none."""

    model_config = ConfigDict(extra="forbid")

    document_id: str
    device_id: str
    version: int
    node_stable_id: str
    token_ordinal: int
    mode: str
    detail: dict[str, Any] | None
    updated_at: str


class SummaryResponse(BaseModel):
    """The derived, versioned reading summary."""

    model_config = ConfigDict(extra="forbid")

    document_id: str
    computation_version: str
    session_count: int
    event_count: int
    devices: list[str]
    latest_position: PositionResponse | None
    last_event_at: str | None


def _position_response(position: ReadingPosition) -> PositionResponse:
    return PositionResponse(
        document_id=position.document_id,
        device_id=position.device_id,
        version=position.position.version,
        node_stable_id=position.position.node_stable_id,
        token_ordinal=position.position.token_ordinal,
        mode=position.position.mode.value,
        detail=position.position.detail,
        updated_at=position.updated_at.isoformat(),
    )


@router.post(
    "/api/v1/documents/{document_id}/reading/sessions",
    response_model=SessionCreated,
    status_code=status.HTTP_201_CREATED,
    summary="Register a reading session",
)
def register_session(
    document_id: str, body: RegisterSessionRequest, context: WriterDep, request: Request
) -> SessionCreated:
    """Register a client-generated session idempotently; re-posting is a no-op."""
    try:
        session = _service(request).register_session(
            actor=context.actor,
            document_id=document_id,
            session_id=body.session_id,
            device_id=body.device_id,
            mode=body.mode,
            version=body.version,
            request_id=request_id_of(request),
        )
    except AuthorizationDenied:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_FORBIDDEN_DETAIL) from None
    except InvalidReading as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from None
    return SessionCreated(
        document_id=session.document_id,
        session_id=session.session_id,
        device_id=session.device_id,
        mode=session.mode.value,
        version=session.version,
    )


@router.post(
    "/api/v1/documents/{document_id}/reading/events",
    response_model=EventBatchResult,
    summary="Ingest a batch of reading events",
)
def ingest_events(document_id: str, body: EventBatchRequest, context: WriterDep, request: Request) -> EventBatchResult:
    """Batch ingest; retried batches are idempotent (duplicates reported, late accepted)."""
    try:
        result = _service(request).ingest_events(
            actor=context.actor,
            document_id=document_id,
            session_id=body.session_id,
            device_id=body.device_id,
            events=body.events,
            request_id=request_id_of(request),
        )
    except AuthorizationDenied:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_FORBIDDEN_DETAIL) from None
    except InvalidReading as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from None
    return EventBatchResult(accepted=list(result.accepted), duplicates=list(result.duplicates), late=list(result.late))


@router.put(
    "/api/v1/documents/{document_id}/reading/position",
    response_model=PositionResponse,
    summary="Set a device's resumable position",
)
def put_position(document_id: str, body: PositionPutRequest, context: WriterDep, request: Request) -> PositionResponse:
    """Last write wins; the position references canonical token identity."""
    try:
        position = _service(request).upsert_position(
            actor=context.actor,
            document_id=document_id,
            device_id=body.device_id,
            version=body.version,
            node_stable_id=body.node_stable_id,
            token_ordinal=body.token_ordinal,
            mode=body.mode,
            detail=body.detail,
            request_id=request_id_of(request),
        )
    except AuthorizationDenied:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_FORBIDDEN_DETAIL) from None
    except InvalidReading as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from None
    return _position_response(position)


@router.get(
    "/api/v1/documents/{document_id}/reading/position",
    response_model=PositionResponse,
    summary="Read a device's resumable position",
)
def get_position(document_id: str, device_id: str, context: ActorDep, request: Request) -> PositionResponse:
    """404 when the device has no position yet: an honest empty, not a fabricated start."""
    try:
        position = _service(request).get_position(
            actor=context.actor,
            document_id=document_id,
            device_id=device_id,
            request_id=request_id_of(request),
        )
    except AuthorizationDenied:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_FORBIDDEN_DETAIL) from None
    except InvalidReading as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from None
    if position is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="no position for this device")
    return _position_response(position)


@router.get(
    "/api/v1/documents/{document_id}/reading/summary",
    response_model=SummaryResponse,
    summary="Read the derived reading summary",
)
def get_summary(document_id: str, context: ActorDep, request: Request) -> SummaryResponse:
    """The versioned, rebuildable summary of one document's reading activity."""
    try:
        summary = _service(request).document_summary(
            actor=context.actor,
            document_id=document_id,
            request_id=request_id_of(request),
        )
    except AuthorizationDenied:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_FORBIDDEN_DETAIL) from None
    except InvalidReading as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from None
    return SummaryResponse(
        document_id=summary.document_id,
        computation_version=summary.computation_version,
        session_count=summary.session_count,
        event_count=summary.event_count,
        devices=list(summary.devices),
        latest_position=_position_response(summary.latest_position) if summary.latest_position else None,
        last_event_at=summary.last_event_at.isoformat() if summary.last_event_at else None,
    )
