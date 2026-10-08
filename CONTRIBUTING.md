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
```

These are documented in the plan but **do not exist yet**. Each fails with a message naming the
package that owns it, so a documented command can never silently do nothing:

```text
make migrate / make migration   # Alembic migrations — Phase 1A
make seed                       # development fixtures — F0-05 and Phase 1A
make lint / typecheck / test / test-e2e   # tooling and CI — F0-04
make test-smoke                 # end-to-end smoke tests — F0-04
```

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
