"""The export and activity-deletion API (F5-06, ADR 0033): portable data, complete controls.

Every route is owner-scoped and audited. Downloads stream through the API — never a presigned
URL — and expired packages answer 410 and purge lazily. The activity wipe is a user-level reset
whose per-area counts are the honest record of what was removed.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict

from app.api.reading import request_id_of
from app.api.security import ActorDep, WriterDep
from app.application.deletion import DeletionService
from app.application.exports import ExportService
from app.domain.errors import AuthorizationDenied
from app.domain.export import ActivityExport, ExportExpired, InvalidExportState

router = APIRouter()

_FORBIDDEN_DETAIL = "forbidden"


def _export_service(request: Request) -> ExportService:
    service = getattr(request.app.state, "export_service", None)
    if service is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="export service unavailable")
    return service


def _deletion_service(request: Request) -> DeletionService:
    service = getattr(request.app.state, "deletion_service", None)
    if service is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="deletion service unavailable")
    return service


class ExportView(BaseModel):
    """One export's honest record: the row outlives the object and names its state."""

    model_config = ConfigDict(extra="forbid")

    export_id: str
    status: str
    schema_version: str
    requested_at: str
    completed_at: str | None
    expires_at: str | None
    sha256_hex: str | None
    size_bytes: int | None
    last_error: str | None


class ActivityDeletionReportView(BaseModel):
    """What the user's activity wipe removed: per-area counts, per ADR 0033 D6."""

    model_config = ConfigDict(extra="forbid")

    documents: int
    reading_rows_deleted: int
    attempts_deleted: int
    calibration_rows_deleted: int


def _view(export: ActivityExport) -> ExportView:
    return ExportView(
        export_id=export.export_id,
        status=export.status.value,
        schema_version=export.schema_version,
        requested_at=export.requested_at.isoformat(),
        completed_at=export.completed_at.isoformat() if export.completed_at else None,
        expires_at=export.expires_at.isoformat() if export.expires_at else None,
        sha256_hex=export.sha256_hex,
        size_bytes=export.size_bytes,
        last_error=export.last_error,
    )


@router.post(
    "/api/v1/exports",
    response_model=ExportView,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Request an activity export",
)
def request_export(context: WriterDep, request: Request) -> ExportView:
    """The generation is asynchronous: the row starts `pending` and the worker finalizes it."""
    try:
        export = _export_service(request).request_export(actor=context.actor, request_id=request_id_of(request))
    except AuthorizationDenied:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_FORBIDDEN_DETAIL) from None
    except InvalidExportState as exc:
        # Includes ExportAlreadyInFlight: the user's in-flight export bounds job creation.
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from None
    return _view(export)


@router.get(
    "/api/v1/exports",
    response_model=list[ExportView],
    summary="List the user's exports",
)
def list_exports(context: ActorDep, request: Request) -> list[ExportView]:
    """The user's own exports, newest first."""
    return [_view(export) for export in _export_service(request).list_exports(actor=context.actor)]


@router.get(
    "/api/v1/exports/{export_id}",
    response_model=ExportView,
    summary="One export's status",
)
def export_status(export_id: str, context: ActorDep, request: Request) -> ExportView:
    """Owner-scoped; the row names its state even after the object is gone."""
    try:
        export = _export_service(request).export_status(
            actor=context.actor, export_id=export_id, request_id=request_id_of(request)
        )
    except AuthorizationDenied:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_FORBIDDEN_DETAIL) from None
    return _view(export)


@router.get(
    "/api/v1/exports/{export_id}/download",
    summary="Download the export bundle",
)
def download_export(export_id: str, context: ActorDep, request: Request) -> StreamingResponse:
    """Streams the JSON bundle; 409 while not ready, 410 after expiry (with a lazy purge)."""
    try:
        export, stream = _export_service(request).download(
            actor=context.actor, export_id=export_id, request_id=request_id_of(request)
        )
    except AuthorizationDenied:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_FORBIDDEN_DETAIL) from None
    except ExportExpired:
        raise HTTPException(
            status_code=status.HTTP_410_GONE, detail="this export expired; request a fresh one"
        ) from None
    except InvalidExportState as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from None
    filename = f"activity-export-{export.export_id}.json"
    return StreamingResponse(
        stream,
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.delete(
    "/api/v1/me/activity",
    response_model=ActivityDeletionReportView,
    summary="Wipe the user's activity and analytics",
)
def delete_activity(context: WriterDep, request: Request) -> ActivityDeletionReportView:
    """Removes reading rows, attempts, and calibration evidence; insights rebuild empty."""
    report = _deletion_service(request).delete_activity(actor=context.actor, request_id=request_id_of(request))
    return ActivityDeletionReportView(
        documents=report.documents,
        reading_rows_deleted=report.reading_rows_deleted,
        attempts_deleted=report.attempts_deleted,
        calibration_rows_deleted=report.calibration_rows_deleted,
    )
