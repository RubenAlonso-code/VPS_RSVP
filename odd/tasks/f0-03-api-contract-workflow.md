# F0-03 — Create shared API-contract workflow

**Source:** `docs/architecture/PLAN_RSVP.md`, Phase 0 — Foundation and engineering system
**Branch:** `feature/f0-03-api-contract-workflow`
**Status:** complete — F0-03 closed at commit `a3704b5`

## Goal

Make FastAPI OpenAPI the reviewed source for typed web clients and event schemas, so that a breaking
contract change cannot reach the client unnoticed.

## Specification (from the plan)

- **Objective:** Make FastAPI OpenAPI the reviewed source for typed web clients and event schemas.
- **Prerequisites:** F0-01.
- **Steps:** Define versioning, error envelopes, opaque IDs, cursors, `Idempotency-Key`,
  `ETag`/`If-Match`, request IDs, and schema generation/checks.
- **Deliverables:** Contract package, client generation command, compatibility check in CI.
- **Acceptance criteria:** Generated output is reproducible; a breaking contract change fails CI unless
  explicitly versioned.
- **Verification:** Golden OpenAPI comparison; API/client compile test; error-envelope contract tests.
- **Risks/notes:** Never hand-edit generated clients. Avoid exposing database or queue internals.

## Design decisions taken

1. **The committed `openapi.json` is the reviewed artifact.** A drift check regenerates it from the
   application and compares byte for byte, so the contract cannot silently diverge from the code.
2. **The compatibility baseline is the golden file at a git ref** (default `main`). "Explicitly
   versioned" means `info.version` was bumped in `API_CONTRACT_VERSION`. Breaking changes with an
   unchanged version fail; breaking changes with a bumped version pass and are listed loudly.
3. **Export runs inside the API container and writes to stdout.** The host therefore needs no Python
   dependencies, no virtualenv, and no second source of truth for the spec.
4. **The checks are dependency-free**, using only the standard library, consistent with F0-01. The
   comparator's own tests run with `unittest` by executing the test file directly: `unittest discover`
   requires an `__init__.py` package, which was verified and avoided.
5. **Generated TypeScript types are committed** and never hand-edited. The plan requires generated
   output to be reproducible, which is only checkable if the output is in the repository. A
   `packages/contracts/README.md` states the rule where a reader will look.
6. **Event schemas are deliberately deferred.** The objective names them, but no event producer exists
   until Phase 1A, and inventing SSE or event-batch schemas with no consumer would be speculation. The
   contract package reserves the place and records the gap.
7. **The comparator has an explicit, documented ruleset and an explicit list of what it does NOT
   detect.** A silent false negative is worse than an acknowledged blind spot.
8. **The API gains named schemas and shared error handling now**, because a contract made of inline
   anonymous objects cannot express an error envelope or be reviewed meaningfully.
9. **F0-04 owns CI wiring.** This package provides the commands; the workflow file that calls them
   belongs to the tooling package.

## Files in scope

| Path | Purpose |
| --- | --- |
| `docs/architecture/api-contract.md` | Versioning, error envelope, opaque IDs, cursors, idempotency, conditional requests, request IDs |
| `docs/decisions/0007-contract-first-api-workflow.md` | ADR for the contract workflow |
| `apps/api/app/api/schemas.py` | `HealthStatus` and `ErrorEnvelope` models |
| `apps/api/app/api/middleware.py` | Request-ID middleware |
| `apps/api/app/api/errors.py` | Exception handlers producing the envelope |
| `apps/api/app/api/openapi.py` | Deterministic schema generation plus the default error response |
| `apps/api/app/api/health.py` | Health router (moved out of `main.py`) |
| `apps/api/app/contract/export.py` | Writes the canonical OpenAPI document to stdout |
| `apps/api/app/settings/config.py` | Gains `api_contract_version` |
| `packages/contracts/openapi.json` | Committed golden specification |
| `packages/contracts/README.md` | How the package is used, and the never-hand-edit rule |
| `packages/contracts/package.json` | Client generation command |
| `packages/contracts/generated/api.d.ts` | Generated TypeScript types |
| `packages/contracts/fixtures/` | Spec pairs used to test the comparator |
| `packages/contracts/tests/test_compatibility.py` | Comparator tests, standard library only |
| `scripts/check_openapi_compatibility.py` | Breaking-change classification |
| `scripts/check-contracts.sh` | Regenerates and compares, then runs the compatibility check |
| `apps/web/tsconfig.json` | Path mapping for the generated types |
| `apps/web/lib/api-client.ts` | Minimal typed client over the generated types |
| `apps/api/tests/test_error_envelope.py` | Error-envelope contract tests |
| `apps/api/requirements-dev.txt` | Test dependencies, excluded from the runtime image |
| `Makefile` | `contracts`, `client`, `contracts-check`, `test-contract` targets |

## Out of scope

- CI workflow files — **F0-04**
- Linting, typecheck configuration beyond what the compile test needs — **F0-04**
- Alembic migrations, domain routes, and the health/readiness split — **Phase 1A**
- Event and SSE schemas — **Phase 1A**, deliberately deferred (see decision 6)
- Test fixtures for documents and parsers — **F0-05**

## Comparator ruleset

The implementation must classify, at minimum:

**Breaking:** removed path; removed operation; removed documented response code; removed parameter;
parameter or request-body property becoming required; a removed enum value in a request or response
enum; a changed parameter location; a changed schema type or format; a removed response property; a
narrowed `type`/`format`.

**Compatible:** added path or operation; added optional parameter or optional request-body property;
added response code; added optional response property; added enum value to a response enum (reported as
a warning, because strict clients may break).

**Explicitly not detected** — must be printed by the check so the blind spot is visible: changes in
`oneOf`/`anyOf`/`allOf` composition, numeric or string `minimum`/`maximum`/`minLength`/`maxLength`
limits, `pattern` changes, changes in `description`, and any change inside a `$ref` deeper than the
first level.

## Tasks

- [x] F0-03-a — Conventions document and ADR 0007.
- [x] F0-03-b — Named schemas, error envelope, request-ID middleware, deterministic OpenAPI generation.
- [x] F0-03-c — Contract export module and committed golden specification.
- [x] F0-03-d — Golden drift check, compatibility comparator, fixtures, and comparator tests.
- [x] F0-03-e — Client generation command, TS path mapping, typed client, compile test.
- [x] F0-03-f — Error-envelope contract tests.
- [x] F0-03-g — Makefile targets, repository-tree check, README and CONTRIBUTING updates.
- [x] V-1 — Run every check and record evidence, including a deliberate breaking change.
- [x] C-1 — Work-unit commit: `a3704b5` (40 files, 3306 insertions).

## Evidence

Recorded 2026-10-08, branch `feature/f0-03-api-contract-workflow`.

### Verification (V-1) — all green

| Check | Result |
| --- | --- |
| `make health` after a full rebuild from the repository root | 8/8 healthy, both entrypoint probes HTTP 200, exit 0; still healthy after `make down` / `make up` |
| `make contracts-check` | golden matches the application byte for byte, exit 0 |
| Golden drift (deliberate tamper) | fails, naming the file and the fix: `FAIL: ... has drifted from the application` |
| Breaking change with **unchanged** version | exit **1**: `FAIL: 2 breaking change(s) with an unchanged contract version` |
| The same change with version `0.0.0 -> 0.1.0` | exit **0**: `OK: 2 breaking change(s) accepted because the contract version moved`, with the blind-spot list printed |
| `make test-contract` | comparator: **16 tests OK**; error envelope: **13 passed** |
| `make client-check` | types regenerated (7.13.0) and `tsc --noEmit` exit 0 |
| Live contract through the proxy | `/api/healthz` 200 with the five contract fields; 404 and 405 both return the envelope with a `request_id`; `X-Request-ID` present |
| F0-01 checks after all changes | repository tree (41 dirs, 56 files, 3 executables), dependency boundaries, documentation links — all exit 0 |
| Executable-bit check (deliberate removal of `+x`) | exit 1, naming the script |

### Seven problems found and resolved

1. **The comparator compared nothing.** `compare_schema` recorded a schema name in `seen` before
   resolving it, and `_resolve` consulted that same set, so every `$ref` resolved to an unresolved
   marker and no referenced schema was ever compared. Found by the tests, not by reading.
2. **The deeper comparator bug.** Both sides were resolved against a **merged** component dictionary,
   so each `$ref` was compared with the candidate's own version of itself. Before the fix, 1 of 4
   breaking changes in the fixture was detected; after it, all of them. Also found by the tests.
3. **Component-only schemas have no determinable direction.** The first version labelled a required
   request-side property addition as "compatible" when the schema was compared outside an operation.
   Understating a break is worse than warning, so an unknown direction now produces a warning.
4. **Routing failures bypassed the envelope.** The handler was registered against FastAPI's
   `HTTPException`, but Starlette's router raises the **base** class for a 404 or 405. A handler
   registered on a subclass is never found in the base class's MRO, so those failures returned
   `{"detail":"Not Found"}` in plain text with no `X-Request-ID`. Found by the tests.
5. **The web image could not be built at all.** The `@rsvp/contracts` path mapping points outside
   `apps/web`, which the Docker build context of `apps/web` cannot see: `next build` failed with
   `Cannot find module '@rsvp/contracts'`. Because `make up` builds before it starts, it aborted and a
   **stale API container kept serving the previous code**, which is what made a live 404 look unfixed.
   **Retraction:** this was first diagnosed as "`make up` does not recreate containers". That was wrong.
   There is no such defect. The cause was the failing web build. Fixed by building the web image from
   the repository root and mirroring the source layout inside the image, so the relative path mapping
   resolves identically in both places.
6. **`scripts/check-contracts.sh` had no executable bit**, because the file-writing tool does not set
   one. `make contracts-check` failed with a bare `Permission denied`, which meant the drift check
   simply never ran while appearing to be wired up. Fixed with `chmod +x`, and the repository-tree
   check now verifies the executable bit for every script the Makefile invokes.
7. **`openapi-typescript --check` compares against its own `-o` path.** Pointing `-o` at `/dev/null`
   produced a permanent false "Generated types are not up-to-date".

### Known limitation of this branch

`make contracts-check` uses `main` as the compatibility baseline, and `main` does not contain a
contract yet, so the check reports bootstrapping and exits 0. **The breaking-change gate is therefore
inert until this workflow lands on `main`.** The gate itself is verified against the real contract with
an explicit baseline file (rows 4 and 5 above), and against the fixtures in the comparator's tests.

### Work-unit commit

| Field | Value |
| --- | --- |
| Hash | `a3704b5a272f390fb275b3c2a13664329d1765e3` |
| Short | `a3704b5` |
| Branch | `feature/f0-03-api-contract-workflow`, branched from `main` before the first write |
| Author | `RSVP Maintainers <maintainers@rsvp.invalid>` (repository-local placeholder identity) |
| Subject | `feat(contracts): establish the shared API-contract workflow` |
| Diff | 40 files changed, 3306 insertions(+), 56 deletions(-) |
| Working tree after commit | clean |

### Deliverable notes

- The generated contract is 5,527 bytes with four named schemas; generated TypeScript types are 159 lines.
- Full rebuild from the repository root took **86 s** on this host.
- The compile test earned its place immediately: it caught `details` being optional in the contract,
  which the hand-written client had assumed present.
- One warning remains in the API tests: Starlette deprecates `httpx` with `testclient` in favour of
  `httpx2`. It is a forward-compatibility notice, not a failure, and is left visible rather than
  suppressed.

### Work-unit commit

Pending authorisation.

## Blockers and notes

- Delegation to `gentle-ai-worker` remains unavailable from this session: the runtime rejects the
  bootstrap because the session root is not a repository. Implementation is executed inline and
  reported as a delegation fallback.
