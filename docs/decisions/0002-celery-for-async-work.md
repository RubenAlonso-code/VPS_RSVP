# 0002. Celery for asynchronous work

- **Status:** Accepted
- **Date:** 2026-10-08

## Context

Document ingestion, extraction, OCR, enrichment, and retention work are long-running, must be retried,
and have very different resource profiles. The platform also needs scheduling and per-queue routing so
that a heavy OCR job cannot starve interactive work.

`docs/architecture/README.md:129` assigns Redis to cache and coordination, and
`docs/architecture/README.md:130` assigns async execution to Celery.

## Decision

Use **Celery**, with Redis as broker and result backend. From `docs/architecture/README.md:130`, Celery
was chosen for "mature retries, routing, scheduling, task observability, and separate resource queues".

`docs/architecture/README.md:137` records the comparison that was actually made:

> RQ is excellent for a small Python queue, but document extraction, OCR, enrichment, scheduled
> retention work, retries, priorities, and CPU/GPU routing quickly require richer workflow controls.
> Celery adds operational complexity; that tradeoff is accepted because the target platform is a
> multi-stage production system. A simpler deployment may substitute RQ behind an internal job
> interface, but should not expose queue-specific concepts in the domain layer.

## Consequences

- Operational complexity is accepted, and must be repaid with health checks, queue observability, and
  documentation.
- Celery is an adapter concern. `docs/architecture/README.md:165` places Celery tasks among adapters,
  so the domain layer must not import Celery. This is enforced by
  `scripts/check_dependency_boundaries.py`.
- Queue-specific concepts must not leak into the domain, which keeps RQ a viable substitution behind an
  internal job interface.
- Workers are separated by resource class instead of being deployed as one undifferentiated pool.

## Sources

- `docs/architecture/README.md:103` — API enqueues to a Celery queue consumed by Celery workers.
- `docs/architecture/README.md:129` — Redis for cache/coordination, rate limits, short-lived state, distributed locks.
- `docs/architecture/README.md:130` — Celery for retries, routing, scheduling, observability, and separate resource queues.
- `docs/architecture/README.md:137` — why Celery instead of RQ.
- `docs/architecture/README.md:165` — Celery tasks are adapters; the domain does not import them.
- `docs/architecture/README.md:687` — the API tree reserves `workers/` for Celery tasks and queue routing.
