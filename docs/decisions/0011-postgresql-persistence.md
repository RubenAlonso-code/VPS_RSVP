# 0011 — PostgreSQL persistence: synchronous SQLAlchemy 2.0 with psycopg 3

- Status: accepted
- Date: 2026-10-08
- Deciders: RSVP maintainers
- Related: [ADR 0010](0010-authorization-boundary.md), `docs/architecture/PLAN_RSVP.md` (Phase 1A), `apps/api/migrations/versions/0001_identity_foundation.py`

## Context

F1-02 makes identity durable, and it is the first package that stores state in PostgreSQL. The
persistence stack has to be chosen against three forces:

1. The F1-01 ports (`app/application/ports.py`) and the use cases behind them are **synchronous**:
   the policy is a pure function and the repository protocols are plain methods. An async driver
   would fork the ports into sync/async variants or push `async` through use cases that have no
   business knowing about event loops.
2. The plan requires a written downgrade or irreversibility rationale per migration, and the first
   migration creates the security foundations (tenants, users, credentials, sessions, audit
   events) on which every later table will carry a `tenant_id`.
3. The F1-01 ports have no unit-of-work concept: each repository method is an independent
   operation, and no caller today composes several writes into one transaction.

## Decision

1. **Synchronous SQLAlchemy 2.0 with psycopg 3, not asyncpg.** The engines, repositories, and
   migrations are sync. FastAPI's sync endpoints already run in the threadpool, so a sync engine
   blocks nothing the API does not already block; the Celery worker is sync by nature. The
   `DATABASE_URL` scheme changes from `postgresql+asyncpg://` to `postgresql+psycopg://`
   (`env.example`, Compose, and `migrations/env.py` validate it), and the `psycopg[binary]` extra
   keeps the image compiler-free.
2. **Identifiers are minted by the application and stored in native `UUID` columns.** The
   `IdGenerator` port remains the single source of external identifiers; no column carries a
   `server_default` or sequence. The opacity guarantee — an identifier reveals nothing about
   creation order, count, or neighbours — therefore has exactly one implementation, and a
   non-UUID identifier wired into a durable repository fails loudly at the boundary.
3. **Downgrades are destructive, on purpose.** Every migration's `downgrade` drops what its
   `upgrade` created, data included. Rationale: no production deployment exists yet, the destructive
   path is a development convenience, and an honest drop is more truthful than a pretended restore
   path. Once a production deployment exists, this rationale must be revisited before any downgrade
   runs against real data.
4. **Session-per-call repositories, no unit of work.** Every repository method opens its own
   session and commits, keeping each port method independent and failure-isolated, and making the
   durable adapters drop-in interchangeable with the in-memory ones behind the same ports. A use
   case that genuinely needs cross-repository atomicity will need a port shape with a transaction
   boundary; that is a deliberate deferral, recorded here, not an accident of implementation.

## Alternatives considered

- **asyncpg with async ports and async use cases.** Rejected: it would rewrite F1-01's tested,
  synchronous application layer for a concurrency the endpoints do not have — each request already
  runs in a threadpool worker, and per-request parallelism inside a use case does not exist.
- **Database-generated identifiers (serial or `gen_random_uuid()`).** Rejected: it would split the
  source of identifiers in two and let a row carry an identifier the application never minted.
- **Soft or reversible downgrades (data-preserving migrations).** Rejected for now: with no
  production data, the machinery would be untested speculation; the destructive path plus the
  written rationale satisfies the plan's requirement honestly.
- **A unit-of-work abstraction now.** Rejected: no current use case needs cross-repository
  atomicity, and introducing a transaction boundary without a consumer invites speculative API.

## Consequences

- `DATABASE_URL` uses the `postgresql+psycopg://` scheme everywhere; the legacy `asyncpg` scheme is
  rejected loudly by `migrations/env.py` rather than silently misbehaving.
- Migrations and the seed run inside the API container (`make migrate`, `make seed`), one image,
  no host-side Python dependency — the same discipline as the contract export.
- Schema tests need real PostgreSQL; they run with `make test-schema` against the compose service
  and skip in the hermetic unit gate.
- Migration 0001 carries the tenant isolation keys (`tenant_id` columns, foreign keys, and indexes)
  that every future user-owned table is expected to repeat.
