"""The activity export domain (F5-06, ADR 0033): versioned point-in-time bundles.

The bundle is a pure derivation over the user's own stores: it groups by document, keeps the
calibration evidence separate (user-level, not per-document), and serializes as is. Expiry is
derived on read, like calibration staleness — never a second state that could drift from the
timestamps it summarizes.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.domain.assessment import AssessmentAttempt
from app.domain.calibration import CalibrationProfile, CalibrationRun, CalibrationTrial
from app.domain.reading import ReadingEvent, ReadingPosition, ReadingSession
from app.domain.uploads import Document

ACTIVITY_EXPORT_SCHEMA_VERSION = "activity-export-v1"
EXPORT_TTL_HOURS = 24


class ExportStatus(StrEnum):
    """`pending` rows await the worker; `ready` rows are downloadable until expiry purges them;
    `failed` rows record the worker's honest failure; `purged` rows outlive their object."""

    PENDING = "pending"
    READY = "ready"
    FAILED = "failed"
    PURGED = "purged"


class InvalidExportState(ValueError):
    """A client or worker error: the export is not in the state the operation needs."""


class ExportAlreadyInFlight(InvalidExportState):
    """The user already has a pending export; a new request would enqueue unbounded jobs."""


class ExportExpired(ValueError):
    """A client error: the package expired; the row purges lazily and a fresh export can be requested."""


class ActivityExport(BaseModel):
    """One export's honest record: the row outlives the object and names its state."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    export_id: str
    tenant_id: str
    user_id: str
    status: ExportStatus = ExportStatus.PENDING
    object_key: str | None = None
    sha256_hex: str | None = None
    size_bytes: int | None = None
    schema_version: str = ACTIVITY_EXPORT_SCHEMA_VERSION
    requested_at: datetime
    completed_at: datetime | None = None
    expires_at: datetime | None = None
    last_error: str | None = None

    def is_expired(self, now: datetime) -> bool:
        """Expiry is a consequence of `expires_at`, not a stored state; pending rows never expire."""
        return self.expires_at is not None and now >= self.expires_at


def build_activity_bundle(
    *,
    documents: Sequence[Document],
    sessions: Sequence[ReadingSession],
    events: Sequence[ReadingEvent],
    positions: Sequence[ReadingPosition],
    attempts: Sequence[AssessmentAttempt],
    calibration_runs: Sequence[CalibrationRun],
    calibration_trials: Sequence[CalibrationTrial],
    calibration_profiles: Sequence[CalibrationProfile],
    generated_at: datetime,
) -> dict[str, Any]:
    """Derive the `activity-export-v1` bundle: per-document sections plus user-level calibration.

    Every owned document appears even without activity — the bundle is honest about absence.
    """
    by_document: dict[str, dict[str, Any]] = {
        document.id: {
            "document_id": document.id,
            "title": document.title,
            "sessions": [],
            "events": [],
            "positions": [],
            "attempts": [],
        }
        for document in documents
    }
    for session_ in sessions:
        by_document[session_.document_id]["sessions"].append(session_.model_dump(mode="json"))
    for event_ in events:
        by_document[event_.document_id]["events"].append(event_.model_dump(mode="json"))
    for position_ in positions:
        by_document[position_.document_id]["positions"].append(position_.model_dump(mode="json"))
    for attempt_ in attempts:
        by_document[attempt_.document_id]["attempts"].append(attempt_.model_dump(mode="json"))
    return {
        "schema_version": ACTIVITY_EXPORT_SCHEMA_VERSION,
        "generated_at": generated_at.isoformat(),
        "documents": list(by_document.values()),
        "calibration": {
            "runs": [run.model_dump(mode="json") for run in calibration_runs],
            "trials": [trial.model_dump(mode="json") for trial in calibration_trials],
            "profiles": [profile.model_dump(mode="json") for profile in calibration_profiles],
        },
    }
