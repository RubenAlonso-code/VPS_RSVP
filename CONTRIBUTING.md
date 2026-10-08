# Contributing

## Before you start

Read the architecture and the delivery plan before proposing changes:

- [docs/architecture/README.md](docs/architecture/README.md)
- [docs/architecture/PLAN_RSVP.md](docs/architecture/PLAN_RSVP.md)
- [docs/architecture/dependency-rules.md](docs/architecture/dependency-rules.md)

The plan is organised as numbered packages (`F0-01`, `F1-02`, ...). Work should map to a package and
respect its prerequisites; each package states its own acceptance criteria and verification method.

## Repository state

The repository is at Phase 0. F0-01 (skeleton and module boundaries) and F0-02 (local Compose
environment) are implemented. The web client is a placeholder shell and the API serves only a health
endpoint; the reading features arrive in Phase 1C.

## Contributor commands

These work today:

```bash
make bootstrap        # Check prerequisites, create .env with locally generated secrets
make up               # Build and start the stack
make down             # Stop the stack without deleting data
make logs             # Follow application logs
make ps               # List services and their state
make health           # Per-service health report plus an end-to-end check
make shell-api        # Open a shell in the API container
make clean-data       # Destructive: remove local volumes after confirmation
make contracts        # Regenerate the golden OpenAPI contract
make contracts-check  # Drift check plus compatibility classification
make client           # Regenerate the TypeScript types
make client-check     # Typecheck the web app against the generated types
make test-contract    # Comparator tests and API error-envelope tests
make ci               # Every quality gate, exactly as CI runs them
make checks           # Repository tree, dependency boundaries, documentation links
make lint             # ruff check, ruff format --check, eslint
make format           # Apply Python formatting (mutates files)
make typecheck        # mypy and tsc
make test             # All test suites
make secrets          # Scan git history for committed secrets
make audit            # Dependency advisories
make scan-images      # Image vulnerabilities (needs the images built)
make tools            # Install the pinned tooling without running anything
```

These are documented in the plan but **do not exist yet**. Each fails with a message naming the
package that owns it, so a documented command can never silently do nothing:

```text
make migrate / make migration   # Alembic migrations — Phase 1A
make seed                       # development fixtures — F0-05 and Phase 1A
make test-e2e                   # browser acceptance — Phase 1C
make test-smoke                 # end-to-end smoke tests — Phase 1C
```

## Before you open a review

Run `make ci`. It is the same gate CI runs.

Formatting is applied by `make format`, which rewrites files. Run it **before** creating a review
candidate, never after: a rewrite afterwards makes the reviewed artifact differ from what was approved.
The pre-commit hooks are check-only for the same reason. Install them with `pre-commit install`.

## Reaching data services

Only the entrypoint (`127.0.0.1:8080`) is published on the host. PostgreSQL, Redis, and Garage are on
the internal Compose network and publish nothing, so use `docker compose exec`:

```bash
docker compose -f compose.yaml -f infra/compose/local.yaml exec postgres psql -U rsvp -d rsvp
```

## Commands that work today

```bash
python3 scripts/check_repository_tree.py
python3 scripts/check_dependency_boundaries.py
python3 scripts/check_doc_links.py
```

All three exit non-zero on failure. They resolve paths relative to their own location, so they can be
run from the repository root or from anywhere else.

## Adding a test fixture

Fixtures live in [packages/test-fixtures](packages/test-fixtures/README.md), and adding one is a reviewed
change rather than a copy-paste: it needs a declared purpose, taxonomy classes, provenance, and an
expected policy outcome. The manifest carries computed digests and is regenerated, not edited by hand.

Never add real or private data, and never add a binary fixture: the plan requires binary fixtures to stay
out of history, so those classes carry an external recipe instead.

## Changing the API contract

`packages/contracts/openapi.json` is generated from the API and committed. It is not edited by hand.

1. Change the API.
2. `make contracts` and review the diff.
3. `make contracts-check`. A breaking change fails unless `API_CONTRACT_VERSION` was bumped.
4. `make client` and commit the regenerated types.

Generated files under `packages/contracts/generated/` are never hand-edited. See
[docs/architecture/api-contract.md](docs/architecture/api-contract.md) for the conventions, and
[packages/contracts/README.md](packages/contracts/README.md) for what generates what.

## Dependency rules

Do not add framework, ORM, queue, or provider-SDK imports to domain code. The rules and their
enforcement are defined in
[docs/architecture/dependency-rules.md](docs/architecture/dependency-rules.md), and
`scripts/check_dependency_boundaries.py` fails when they are violated.

## Decisions

Record significant decisions as an architecture decision record in `docs/decisions/`, following the
existing numbering (`NNNN-short-title.md`), and cite the source documents with `path:line` references.

## Commits

Work in reviewable units: keep tests and documentation with the behaviour they describe, and use a
Conventional Commit message.
