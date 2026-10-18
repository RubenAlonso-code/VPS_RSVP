"""The insights API (F5-04, ADR 0031): the metric dictionary and owner-scoped derived snapshots.

There is no insight state behind these routes — every response is derived on read from the
append-only sources, so late and duplicate events are already incorporated. The dictionary route
serves the vocabulary that makes every number explainable.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict

from app.api.reading import request_id_of
from app.api.security import ActorDep
from app.application.insights import InsightsService
from app.domain.errors import AuthorizationDenied
from app.domain.insights import (
    AGGREGATE_COMPUTATION_VERSION,
    METRIC_DICTIONARY,
    DocumentInsights,
    OverviewInsights,
)

router = APIRouter()

_FORBIDDEN_DETAIL = "forbidden"


def _service(request: Request) -> InsightsService:
    service = getattr(request.app.state, "insights_service", None)
    if service is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="insights service unavailable")
    return service


class MetricSpecView(BaseModel):
    """One dictionary entry: what the metric is, where it comes from, and its caveats."""

    model_config = ConfigDict(extra="forbid")

    name: str
    unit: str
    source: str
    caveat: str | None = None


class DictionaryView(BaseModel):
    """The versioned vocabulary behind every insights number."""

    model_config = ConfigDict(extra="forbid")

    computation_version: str
    metrics: list[MetricSpecView]


@router.get(
    "/api/v1/insights/dictionary",
    response_model=DictionaryView,
    summary="The metric dictionary",
)
def metric_dictionary(context: ActorDep, request: Request) -> DictionaryView:
    """Every metric's name, unit, source, and caveats — served, not folklore."""
    return DictionaryView(
        computation_version=AGGREGATE_COMPUTATION_VERSION,
        metrics=[MetricSpecView(**spec.model_dump()) for spec in METRIC_DICTIONARY],
    )


@router.get(
    "/api/v1/documents/{document_id}/insights",
    response_model=DocumentInsights,
    summary="Raw measures for one document",
)
def document_insights(document_id: str, context: ActorDep, request: Request) -> DocumentInsights:
    """Owner-scoped and versioned; missing data is named, never imputed."""
    try:
        return _service(request).document_insights(
            actor=context.actor, document_id=document_id, request_id=request_id_of(request)
        )
    except AuthorizationDenied:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_FORBIDDEN_DETAIL) from None


@router.get(
    "/api/v1/insights/overview",
    response_model=OverviewInsights,
    summary="Roll-up across the user's documents",
)
def insights_overview(context: ActorDep, request: Request) -> OverviewInsights:
    """Per-user roll-up by language and mode; cross-user comparison is absent by design."""
    return _service(request).overview(actor=context.actor, request_id=request_id_of(request))
