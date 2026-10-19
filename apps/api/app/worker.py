"""Celery application.

F0-02 placeholder: the app is defined and a worker can start, but no task is registered yet.
Ingestion tasks arrive with Phase 1A and are routed by resource class (extraction, OCR, NLP,
generation, maintenance).

Concurrency is set on the command line in compose.yaml, not here, so that the limit stays visible
next to the resource limits.
"""

from __future__ import annotations

from celery import Celery

from app.settings.config import get_settings

settings = get_settings()

celery_app = Celery(
    "rsvp",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
)

celery_app.conf.update(
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    task_reject_on_worker_lost=True,
    minimum_tasks_per_child=200,
    max_tasks_per_child=1000,
    timezone="UTC",
    enable_utc=True,
    # Task modules register themselves on import; without this the worker consumes messages for
    # tasks it never registered. Per-type modules follow the app.workers.{job_type} convention.
    imports=[
        "app.workers.diagnostic",
        "app.workers.ingest",
        "app.workers.deleter",
        "app.workers.nlp_features",
        "app.workers.enrich",
    ],
)
