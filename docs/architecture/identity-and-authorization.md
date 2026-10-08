# Identity and authorization (as implemented)

Source package: F1-01 (`odd/tasks/f1-01-identity-and-authorization.md`).
Decision record: [ADR 0010](../decisions/0010-authorization-boundary.md).

## What exists now

The security boundary is in place before any user-owned resource exists, so the first resource added
later cannot be added without an actor and a tenant. The pieces, from the inside out:

| Layer | Module | Responsibility |
| --- | --- | --- |
| Domain | `apps/api/app/domain/identity.py` | Tenant, User, Session, Role, consent version; email/display-name/slug normalization |
| Domain | `apps/api/app/domain/authorization.py` | Action, Actor, Resource, `decide` (allow/deny), `explain` (audit-only), `require` |
| Domain | `apps/api/app/domain/errors.py` | `AuthenticationFailed` and `AuthorizationDenied`, both information-free |
| Application | `apps/api/app/application/ports.py` | Clock, IdGenerator, PasswordHasher, repository, and AuditLog protocols |
| Application | `apps/api/app/application/identity.py` | Register, authenticate, resolve actor, revoke |
| Adapters | `apps/api/app/adapters/memory/identity.py` | In-memory repositories (test composition) |
| Adapters | `apps/api/app/adapters/security/passwords.py` | PBKDF2-HMAC-SHA256, parameters stored in the hash |
| Adapters | `apps/api/app/adapters/runtime.py` | System clock, UUIDv4 identifiers, `build_identity_service` |
| Transport | `apps/api/app/api/security.py` | Actor dependency, session cookie, CSRF guard |
| Transport | `apps/api/app/api/auth.py` | `/api/v1/auth/{register,login,logout,me}` |

## The boundary rules

1. **The policy is a pure function.** `decide(actor, action, resource)` has no I/O and no clock. Its
   matrix is a unit test (`test_policy.py`), not an integration test.
2. **Denials do not explain themselves to callers.** `decide` returns allow/deny only. `explain`
   produces the audit reason and is asserted, in tests, never to reach a response.
3. **Authentication failures do not enumerate.** Unknown account, wrong password, suspended account,
   and a malformed address all raise `AuthenticationFailed` and map to the same 401 envelope, and the
   unknown-account path performs a dummy hash verification so response time does not distinguish them
   either.
4. **Every versioned route resolves its actor through one dependency.** `app.api.security.require_actor`
   is the only path from an HTTP request to an `Actor`. The route-boundary test
   (`test_authorization_boundary.py`) walks the application and fails when a `/api/v1` route does not
   use it, except for the two public endpoints in the explicit allowlist (register, login). A route
   added without the dependency fails the suite immediately.
5. **Cookie sessions require CSRF; bearer sessions do not.** The session cookie is `HttpOnly`,
   `SameSite=Lax`, and `Secure` when `SESSION_COOKIE_SECURE` is set. Unsafe methods on
   cookie-authenticated requests must present the double-submit token in `X-CSRF-Token`, compared with
   `hmac.compare_digest`. The boundary test requires `csrf_protect` on every unsafe versioned route,
   so a future endpoint cannot opt out by accident.
6. **Consent is versioned per session.** `Session.consent_version` records what the session was
   created under, so a policy change can require re-consent without guessing.

## Deliberate limitations

- **Sessions are durable only when `DATABASE_URL` is set.** With a database URL,
  `build_identity_service` wires the PostgreSQL repositories behind the same ports and sessions,
  users, credentials, and audit events survive a restart (ADR 0011, package F1-02); when it is
  empty — unit tests, offline development — the in-memory adapters remain and nothing survives the
  process. The endpoints do not change shape either way.
- **Registration enumerates addresses.** `AccountAlreadyExists` is documented in
  `app/domain/errors.py` as a known gap; closing it needs an email-verification flow this package does
  not have.
- **Password hashing is PBKDF2 from the standard library.** Argon2id is preferable and is a dependency
  decision for F1-02, when a lock file exists. The encoded hash carries its own parameters, so raising
  the cost later does not invalidate stored hashes.
- **`/api/v1/auth/me` returns actor identity only.** Profile fields need the user repository at the
  transport layer, which arrives with persistence.
