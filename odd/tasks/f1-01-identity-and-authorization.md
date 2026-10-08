# F1-01 — Implement identity, sessions, authorization, and tenant boundary

**Source:** `docs/architecture/PLAN_RSVP.md`, Phase 1A — Platform core: identity, data, storage, and jobs
**Branch:** `feature/f1-01-identity-and-authorization`
**Prerequisites:** F0-03 ✅, F0-04 ✅
**Status:** implementation complete, verification in progress

## Goal

Establish the security boundary **before** user-owned resources exist, so that the first resource added
later cannot be added without an actor and a tenant.

## Specification (from the plan)

- **Objective:** Establish the security boundary before user-owned resources exist.
- **Steps:** Implement account/session flow, secure cookies, CSRF where applicable, tenant/user context,
  consent versions, role/policy checks, and non-enumerating authorization failures.
- **Deliverables:** Identity module, authorization policy port, auth endpoints, tenant-aware test helpers.
- **Acceptance criteria:** Every resource handler requires resolved actor and tenant context;
  cross-tenant requests return indistinguishable safe failures.
- **Verification:** Unit policy matrix; API tests across REST and SSE topics; session expiry/revocation tests.
- **Risks/notes:** Do not rely on client filtering. Add PostgreSQL row-level security later as defence in
  depth, not as a substitute for application checks.

## The reading of the plan that this package follows

**F1-01 does not include the database.** F1-02 is "create initial PostgreSQL schema and migration
discipline" and declares F1-02 depends on F1-01, so persistence arrives *after* the boundary. F1-01
therefore delivers:

- the domain entities and the policy, in pure Python;
- the ports those need, as protocols;
- in-memory adapters, so the boundary is exercisable and testable now;
- the auth endpoints and the actor/tenant resolution;
- tenant-aware test helpers.

This is not merely faithful to the dependency graph, it is also the only reading the F0-01 boundary check
allows: `sqlalchemy`, `asyncpg`, and `alembic` are on the forbidden-import list for `app/domain/`. That
check was written in F0-01 with nothing to protect. From this package onward it protects something.

**Consequence to be explicit about:** with in-memory sessions, a login does not survive a restart of the
API process. Durability is F1-02's job. Anyone reading the auth endpoints should not mistake them for a
persistent implementation yet.

## Design decisions

1. **The policy is a pure function, not a method on a model.** `decide(actor, action, resource)` has no
   I/O, no clock, and no framework. That is what makes the policy matrix a unit test rather than an
   integration test, and it keeps the security-relevant logic in one readable place.
2. **Failure is non-enumerating by construction.** One denial type carries no information about whether
   the resource exists, who owns it, or whether the tenant is real. A separate reason is recorded in the
   audit log, never in the response.
3. **Login failures are also non-enumerating and time-constant.** An unknown account and a wrong password
   produce the same error, and the unknown-account path still performs a hash verification against a
   dummy record, so response time does not distinguish them.
4. **Passwords use the standard library, not a new dependency.** PBKDF2-HMAC-SHA256 via `hashlib`, with
   the parameters stored in the encoded hash so they can be raised later. Argon2 would be preferable and
   is a dependency decision for F1-02, when persistence and a lock file exist.
5. **The acceptance criterion becomes machine-enforced.** A test walks the application's routes and fails
   if any `/api/v1/` route does not carry the actor dependency, unless it is named in a small, explicit
   public allowlist. "Every resource handler requires resolved actor and tenant context" is therefore a
   test, not a promise — and a new route added without the dependency fails immediately.
6. **Cookie sessions need CSRF protection; bearer sessions do not.** The session cookie is
   `HttpOnly`, `SameSite=Lax`, and `Secure` when configured. Because a cookie is attached automatically,
   state-changing requests authenticated by cookie must also present a double-submit CSRF token. The
   distinction is in the code, not in a comment, so that a future endpoint cannot accidentally opt out.
7. **Consent is versioned and recorded on the session.** A session records the consent version it was
   created under, so a later policy change can require re-consent without guessing what a user agreed to.

## Files in scope

| Path | Purpose |
| --- | --- |
| `apps/api/app/domain/identity.py` | Tenant, User, Session, Role, consent version |
| `apps/api/app/domain/authorization.py` | Action, Actor, Resource, Decision, and the policy |
| `apps/api/app/domain/errors.py` | Domain errors, including the single non-enumerating denial |
| `apps/api/app/application/ports.py` | Repository, clock, identifier, hasher protocols |
| `apps/api/app/application/identity.py` | Register, authenticate, resolve, revoke use cases |
| `apps/api/app/adapters/memory/identity.py` | In-memory repositories |
| `apps/api/app/adapters/security/passwords.py` | PBKDF2 hashing and verification |
| `apps/api/app/api/auth.py` | Auth endpoints |
| `apps/api/app/api/security.py` | Actor dependency, session cookie, CSRF check |
| `apps/api/app/api/schemas.py` | Auth request and response schemas |
| `apps/api/tests/test_policy.py` | The policy matrix |
| `apps/api/tests/test_identity.py` | Session expiry, revocation, non-enumerating failures |
| `apps/api/tests/test_authorization_boundary.py` | Every versioned route carries the actor dependency |
| `apps/api/tests/helpers.py` | Tenant-aware test helpers |
| `docs/architecture/identity-and-authorization.md` | The boundary as implemented |
| `docs/decisions/0010-authorization-boundary.md` | ADR |

## Out of scope

- PostgreSQL schema, Alembic migrations, and durable repositories — **F1-02**
- Object storage and uploads — **F1-03**
- Celery jobs and idempotency — **F1-04**
- Row-level security as defence in depth — **F1-02/F1-04**, and never a substitute for the policy
- Real SSE endpoints; the shared dependency is tested against a streaming route, not a product one
- Password reset by email, and OIDC — **not scheduled by this package**

## Tasks

- [x] F1-01-a — Domain: entities, errors, and the authorization policy.
- [x] F1-01-b — Application ports and identity use cases.
- [x] F1-01-c — Adapters: in-memory repositories and PBKDF2 password hashing.
- [x] F1-01-d — Transport: actor dependency, session cookie, CSRF, auth endpoints.
- [x] F1-01-e — Tests: policy matrix, session lifecycle, non-enumerating failures, route boundary.
- [x] F1-01-f — Docs, ADR 0010, tree-check and Makefile wiring.
- [x] V-1 — Gate, plus deliberate failures for the boundary and for enumeration.
- [x] C-1 — Work-unit commit.

## Evidence

**C-1 commit identity:** `02f5a96` — `feat(identity): establish the authorization boundary and session
endpoints` (full SHA `02f5a96` as recorded by `git log`; 34 files, 3889 insertions) on
`feature/f1-01-identity-and-authorization`, based on `main` at `cf8da03`.

### Implementation notes (F1-01-d/f)

- `app/api/security.py` exposes two route dependencies, `ActorDep` (reads) and `WriterDep`
  (state-changing; resolves the actor, then applies the double-submit CSRF check for
  cookie-authenticated requests). Dependencies use FastAPI's `Annotated` style, which satisfies the
  repository's B008 lint rule without an ignore.
- `app/api/auth.py` provides `/api/v1/auth/{register,login,logout,me}` — the first versioned product
  routes. `logout` uses `WriterDep`; `me` uses `ActorDep`. Register/login are the two public routes in
  the boundary test's guarded allowlist.
- Sessions are set as `HttpOnly`, `SameSite=Lax` cookies; the CSRF cookie is readable by page scripts
  by design. `Secure` follows the new `SESSION_COOKIE_SECURE` setting (default off for local
  plain-HTTP development and the test client; documented as required for any deployment).
- `app/adapters/runtime.py` gained `build_identity_service()`, the process composition over in-memory
  adapters plus the system clock, UUIDv4 identifiers, and the structured audit logger. Sessions do not
  survive a restart — that is F1-02's job and is documented at the composition point and in the ADR.
- `app/main.py` accepts an injectable `IdentityService` so tests wire a movable clock and a recording
  audit log.
- The OpenAPI golden and the generated TypeScript client were regenerated with `make contracts` and
  `make client` inside the container; `make contracts-check` reports no breaking changes.
- **Makefile/tree-check wiring required no change**: the tree check is required-path only, the doc-link
  check picks up the new pages automatically, `pytest apps/api/tests` discovers the new test files,
  and no new gate targets were needed. ADR 0010 records this as a non-event, not a skipped step.

### V-1 verification

- **Gate:** `make checks lint typecheck test contracts-check secrets audit` all exit 0; full suite
  171 passed (124 pre-existing + 47 new across policy/identity/API/boundary files — final count
  confirmed by `make test`).
- **Deliberate failure 1 (route boundary):** a temporary `/api/v1/auth/leak` route without the actor
  dependency made `test_every_versioned_route_carries_the_actor_dependency` fail; reverted.
- **Deliberate failure 2 (enumeration):** a temporary two-message 401 in `require_actor`
  ("no session" vs "invalid session") made `test_me_without_a_session_is_one_unauthenticated_shape`
  fail on envelope equality; reverted.
- **Envelope equality caveats found while writing the tests:** the error envelope carries
  `request_id`, which differs per request by design, so non-enumeration assertions compare the error
  body (code, message, details), not the whole envelope.

## Blockers and notes

- Delegation to `gentle-ai-worker` remains unavailable from this session: the runtime rejects the
  bootstrap because the session root is not a repository. Implementation is executed inline and reported
  as a delegation fallback.
- This is the first package with real domain code, so it is the first time the F0-01 boundary check can
  fail for a meaningful reason.
