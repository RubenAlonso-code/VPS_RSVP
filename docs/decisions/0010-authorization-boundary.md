# 0010 — The authorization boundary precedes resources, and is machine-enforced

- Status: accepted
- Date: 2026-10-08
- Deciders: RSVP maintainers
- Related: [ADR 0001](0001-modular-monolith.md), [ADR 0007](0007-contract-first-api-workflow.md), `docs/architecture/identity-and-authorization.md`

## Context

F1-01 is the first package with real domain code, and the plan places the security boundary —
identity, sessions, authorization, tenant context — **before** any user-owned resource. Two forces
shape the design:

1. F0-01's dependency-boundary check forbids framework imports in `app/domain/`, and F1-02 (PostgreSQL
   schema, Alembic) explicitly depends on F1-01. Persistence therefore arrives *after* the boundary,
   not with it.
2. The acceptance criterion "every resource handler requires resolved actor and tenant context" is
   the kind of promise that decays: one new endpoint written by one person under time pressure breaks
   it, and nothing in a code review guarantees to notice.

## Decision

1. **Boundary before persistence.** F1-01 delivers domain entities, the policy as a pure function,
   ports as protocols, in-memory adapters, and the auth endpoints with actor/tenant resolution.
   In-memory sessions do not survive a restart; that limitation is documented, not hidden, and F1-02
   replaces the adapters without touching the domain or the policy.
2. **The policy is a pure function, not a method.** `decide(actor, action, resource)` performs no I/O
   and reads no clock. The role/action matrix is therefore a unit test, and the security-relevant
   logic lives in one readable place.
3. **Non-enumeration by construction.** One error type per security-relevant failure class, carrying
   no reason. Reasons go to the audit log through `explain`, whose results tests assert never reach a
   response. Login timing is equalised with a dummy hash verification on the unknown-account path.
4. **The acceptance criterion is a test.** `test_authorization_boundary.py` walks the application's
   routes and fails when any `/api/v1` route lacks the shared actor dependency, except the two
   endpoints named in an explicit, guarded allowlist (register, login). It also fails when an unsafe
   route lacks the CSRF guard.
5. **CSRF distinction lives in code.** Cookie sessions require the double-submit token on unsafe
   methods; bearer sessions do not, because a browser cannot attach a bearer header to a cross-site
   form post.

## Alternatives considered

- **Session middleware instead of a route dependency.** Rejected: middleware authenticates before
  routing, so it cannot express per-route publicness without its own allowlist, and the allowlist
  would live outside the type-checked dependency graph. The route dependency makes the requirement
  visible in every handler's signature and lets the test verify the graph directly.
- **Defer the whole boundary to F1-02.** Rejected: it inverts the plan's dependency order, and the
  first resource would then be added without anyone able to say what an actor is.
- **Capable session middleware libraries (e.g. auth frameworks).** Rejected for now: they bring
  dependency and configuration weight before persistence exists, and the policy must stay pure and
  reviewable. Revisit if OIDC or multi-identity-provider support lands.

## Consequences

- The boundary is testable today and exercised by 171 passing tests, including policy matrix,
  session lifecycle, and transport behaviour.
- F1-02 must implement durable repositories behind the existing ports; no domain change is expected.
- Every future versioned route inherits authentication by default and needs an explicit, reviewed
  reason to be public.
- Registration still reveals whether an address exists (documented gap until email verification).
