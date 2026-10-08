# Contributing

## Before you start

Read the architecture and the delivery plan before proposing changes:

- [docs/architecture/README.md](docs/architecture/README.md)
- [docs/architecture/PLAN_RSVP.md](docs/architecture/PLAN_RSVP.md)
- [docs/architecture/dependency-rules.md](docs/architecture/dependency-rules.md)

The plan is organised as numbered packages (`F0-01`, `F1-02`, ...). Work should map to a package and
respect its prerequisites; each package states its own acceptance criteria and verification method.

## Repository state

The repository is at Phase 0, package F0-01. Only the skeleton and the dependency rules exist.

## Contributor commands

> **Not implemented yet.** These commands are documented in the plan and arrive later in Phase 0.
> `make bootstrap`, `make up`, `make health`, and `make down` require the Compose environment
> (**F0-02**). `make lint`, `make typecheck`, and `make test` require the tooling and CI package
> (**F0-04**). Nothing in this list runs today.

```text
make bootstrap        # Check tools, create local buckets, install/build dependencies
make up               # Start the stack
make down             # Stop the stack without deleting data
make logs             # Follow application logs
make migrate          # Apply database migrations
make seed             # Load synthetic development fixtures
make lint             # Run format and static checks
make typecheck        # Type-check TypeScript and Python
make test             # Run unit and integration tests
make test-e2e         # Run browser acceptance tests
make test-smoke       # Validate the running stack
make clean-data       # Destructive: remove local volumes after confirmation
```

## Commands that work today

```bash
python3 scripts/check_repository_tree.py
python3 scripts/check_dependency_boundaries.py
python3 scripts/check_doc_links.py
```

All three exit non-zero on failure. They resolve paths relative to their own location, so they can be
run from the repository root or from anywhere else.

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
