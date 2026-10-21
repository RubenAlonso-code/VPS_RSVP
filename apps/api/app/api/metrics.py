"""Metrics transport (F9-02, ADR 0048 D4)."""

from __future__ import annotations

from fastapi import APIRouter, Request

router = APIRouter(tags=["health"])


@router.get(
    "/api/metricsz",
    summary="Process-local metrics",
    description=(
        "In-process counters since process start: requests by terminal status class, rate-limited "
        "rejections, and authentication outcomes. Counters reset on restart and are per-process; "
        "a shared metrics store is an operator pending."
    ),
)
def metricsz(request: Request) -> dict[str, int]:
    """Return the process's counter snapshot."""
    registry = getattr(request.app.state, "metrics", None)
    return registry.snapshot() if registry is not None else {}
