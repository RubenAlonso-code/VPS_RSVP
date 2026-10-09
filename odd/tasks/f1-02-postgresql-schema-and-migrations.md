# F1-02 — Create initial PostgreSQL schema and migration discipline

**Source:** `docs/architecture/PLAN_RSVP.md`, Phase 1A
**Branch:** `feature/f1-02-postgresql-schema-and-migrations` (stacked on `feature/f1-01-identity-and-authorization`)
**Prerequisites:** F1-01 ✅ (this branch carries it), F0-02 ✅
**Status:** complete, review pending

## Goal

Make identity durable: the first PostgreSQL schema (migration order step 1), the Alembic discipline
around it, durable repositories behind the F1-01 ports, and the synthetic seed.

## Specification (from the plan)

- **Objective:** Persist tenants, users, documents, immutable versions, uploads, object references,
  jobs, and audit events.
- **Steps:** Add Alembic migrations in the documented order; use opaque external IDs; add tenant
  indexes and referential constraints; define downgrade or irreversibility rationale.
- **Deliverables:** Initial migrations, schema tests, synthetic seed.
- **Acceptance criteria:** Empty-database upgrade works; downgrade works where promised; tenant keys
  are present on scoped records; seed contains no private data.
- **Verification:** `make migrate`; empty and populated round-trip migration tests; constraint tests.
- **Risks/notes:** Avoid generic JSON blobs for core relationships. Use JSONB only for versioned
  payloads with schemas.

## The reading of the plan that this package follows

The documented migration order (PLAN_RSVP.md:97-99) puts **"Tenant, user, session/credential, consent,
and audit foundations"** first, and documents/versions/uploads/jobs second — the packages that define
those domains (F1-03, F1-04). Migration 0001 therefore covers exactly the entities F1-01 modelled:

- `tenants`, `users`, `password_credentials`, `sessions` (with `consent_version`),
- `audit_events`.

Tables for documents, versions, uploads, object references, and jobs are **not** invented here: no
domain model or consumer exists, and F0-03's lesson stands — a table without a domain is speculation.
They arrive as later migrations in the documented order.

## Design decisions

1. **Synchronous SQLAlchemy 2.0 + psycopg 3, not asyncpg.** The F1-01 ports are synchronous by design
   (pure use cases, sync protocols). Going async would fork the ports or push async through the use
   cases. `DATABASE_URL` changes from `postgresql+asyncpg://` to `postgresql+psycopg://` (env.example,
   compose, local .env). FastAPI sync endpoints run in the threadpool. ADR 0011 records this.
2. **IDs are minted by the application, not the database.** The `IdGenerator` port stays the single
   source; UUIDv4 values are stored in native `UUID` columns. The database never generates an external
   identifier, so the opacity guarantee has exactly one implementation.
3. **The composition switches on `DATABASE_URL`.** When set, `build_identity_service` wires durable
   repositories; when empty (unit tests, offline dev), the in-memory adapters remain. The choice lives
   in one place and is documented at the composition point.
4. **Migrations run inside the API container** (`make migrate` → `compose run api alembic upgrade
   head`), like the contract export: one image, one source of truth, no host-side Python dependency.
5. **Downgrades drop.** Every migration's `downgrade` drops what `upgrade` created. Rationale: no
   production deployment exists yet, the destructive path is dev-only, and a written rationale per
   migration satisfies the plan's requirement honestly.
6. **Schema tests need a real PostgreSQL and say so.** `test_schema.py` skips without a reachable
   `TEST_DATABASE_URL`; `make test-schema` runs it in the compose container against the postgres
   service. `make test` (unit gate) stays hermetic and DB-free.

## Files in scope

| Path | Purpose |
| --- | --- |
| `apps/api/requirements.txt` | sqlalchemy, alembic, psycopg[binary] pins |
| `apps/api/alembic.ini` | Alembic configuration |
| `apps/api/migrations/env.py`, `script.py.mako`, `versions/0001_*.py` | Migration discipline |
| `apps/api/app/adapters/sqlalchemy_repos.py` | Durable repositories behind the F1-01 ports |
| `apps/api/app/adapters/observability/audit.py` (or sibling) | Durable audit log adapter |
| `apps/api/app/adapters/runtime.py` | `build_identity_service` durable composition |
| `apps/api/app/settings/config.py` | Nothing new expected (DATABASE_URL exists) |
| `apps/api/tests/test_schema.py` | Round-trip and constraint tests (DB required) |
| `apps/api/seed.py` or `app/seed.py` | Synthetic seed |
| `Makefile` | `make migrate`, `make migration`, `make seed`, `make test-schema` |
| `compose.yaml`, `env.example`, `.env` (local) | Driver change to psycopg |
| `docs/decisions/0011-*.md` | ADR: sync SQLAlchemy + psycopg, downgrade rationale |
| `docs/architecture/identity-and-authorization.md` | Note where persistence now lives |

## Out of scope

- Documents, versions, uploads, object references, jobs — migration order steps 2+ (F1-03/F1-04)
- Row-level security — F1-02/F1-04 defence in depth, never a substitute for the policy
- API contract changes — none of the identity endpoints' shapes change
- ORM models for domains that do not exist yet

## Tasks

- [x] F1-02-a — Pins, alembic scaffold, migration 0001 (tenants, users, credentials, sessions, audit).
- [x] F1-02-b — Durable repositories + durable audit adapter behind the F1-01 ports.
- [x] F1-02-c — Composition switch on DATABASE_URL; env.example/compose/.env driver change.
- [x] F1-02-d — Schema tests: empty round-trip, populated round-trip, constraints (unique email, FK,
      checks), tenant indexes.
- [x] F1-02-e — Synthetic seed + `make seed`.
- [x] F1-02-f — Makefile wiring (migrate/migration/seed/test-schema), ADR 0011, docs touch-ups.
- [x] V-1 — `make ci` + `make migrate` + `make test-schema` against compose postgres; deliberate
      failure (constraint violation) observed.
- [x] C-1 — Work-unit commit.

**C-1 commit identity:** `e4770d1` — `feat(persistence): establish the PostgreSQL identity schema and
migration discipline` (full SHA `e4770d1` as recorded by `git log`; 16 files, ~1703 changed lines) on
`feature/f1-02-postgresql-schema-and-migrations`, based on `feature/f1-01-...` at `d319b85`.

## Evidence

### Delegation

Tasks a-b were delegated to `gentle-ai-worker` via `repository_root` — the delegation blocker recorded
in earlier packages is gone; the writer bootstrap works when the canonical repository root is passed.
Tasks d-f were delegated the same way; the writer surfaced the migration defect below and completed
the remaining files. The blocker fixes it found (quoting, mounts, mypy) were applied by the parent,
which owns commits.

### Implementation notes

- Migration `0001_identity_foundation`: `tenants`, `users`, `password_credentials` (1:1 via PK on
  `user_id`), `sessions` (expiry and revocation separate, `consent_version` carried), `audit_events`
  (append-only). UUID PKs minted by the application, tenant FKs + indexes on scoped records,
  CHECK constraints on role/status mirroring the domain enums without importing domain code.
- Durable stack: `SqlAlchemy*Repository` classes behind the four F1-01 ports (session-per-call,
  duplicates surface as `ValueError` to mirror the in-memory adapters), `DatabaseAuditLog`, and
  `build_identity_service(database_url=...)` switching between durable and in-memory in one place.
  `app/main.py` passes the setting through; the durable choice is invisible to callers.
- Driver: `postgresql+psycopg://` (sync) replaced `postgresql+asyncpg://` in `env.example` and the
  local `.env`; `migrations/env.py` rejects missing or wrong-scheme URLs loudly. ADR 0011.
- `make migrate` and `make migration` mount `alembic.ini` + `migrations/` read-only into the API
  container (the image carries only `app/`); `make test-schema` mounts `apps/api/` read-only and runs
  the unittest-style suite inside the container, where postgres is reachable.

### V-1 verification

- `make migrate`: exit 0; live `rsvp` database gained `tenants`, `users`, `password_credentials`,
  `sessions`, `audit_events`, `alembic_version` at revision 0001 (verified with `\dt`).
- `make seed`: exit 0, idempotent — first run created 2 tenants × 4 users (owner/admin/member/reader,
  all `@example.invalid`), second run reported 0 new.
- `make test-schema`: 10/10 OK in ~4 s — empty upgrade → downgrade → upgrade round-trip with a full
  inventory assertion; populated round-trip exercising the durable service end-to-end; constraint
  tests asserting the specific constraint fired (`uq_users_email`, `fk_users_tenant_id`,
  `ck_users_role`, `ck_users_status`) on deliberate violations; tenant indexes present; seed
  no-private-data assertions.
- **Deliberate constraint violations are the constraint tests themselves**: duplicate email/slug,
  unknown-tenant FK, and out-of-vocabulary role/status values are inserted deliberately and asserted
  to be rejected by the named constraints.
- `make ci`: exit 0 — 171 passed + 10 skipped on the hermetic unit gate (schema tests skip without a
  database, by design), lint, typecheck, contracts, secrets, audit all green.
- Cosmetic finding: two psycopg `ResourceWarning`s in `test_schema.py` teardown (connections closed
  by process exit, not context managers). Not gating; noted as a follow-up polish.
- Observation: the live database contains a pre-existing `_p` table (integer `id`, not created by
  migration 0001 and predating this package). Left untouched; flagged for a user decision (drop it
  or leave it).

## Blockers and notes

- (from F1-01) Delegation to `gentle-ai-worker` was impossible in earlier sessions because the session
  root was not a repository; `workspace_root` support was never retested. Retest once at unit start;
  fall back to inline implementation, reported as such, if it fails again.
