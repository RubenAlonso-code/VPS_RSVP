# RSVP

Adaptive RSVP Learning Platform: an AI-assisted platform for learning, practising, and measuring
reading with Rapid Serial Visual Presentation and traditional page reading. Its goal is a sustainable
personal reading range that balances speed, comprehension, retention, and fatigue — not maximum words
per minute.

RSVP is an educational and productivity tool. It is not a medical device, and AI output is treated as a
hypothesis, never a diagnosis.

## Documentation

| Document | Contents |
| --- | --- |
| [docs/architecture/README.md](docs/architecture/README.md) | Product scope, architecture, data model, roadmap |
| [docs/architecture/PLAN_RSVP.md](docs/architecture/PLAN_RSVP.md) | Executable delivery plan (phases, packages, gates) |
| [docs/architecture/dependency-rules.md](docs/architecture/dependency-rules.md) | Dependency rules and how they are enforced |
| [docs/decisions/](docs/decisions/) | Architecture decision records |
| [docs/development/verification.md](docs/development/verification.md) | What the verification checks do |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Contribution flow and required commands |

## Repository status

This repository is at **Phase 0**. Two packages are implemented: F0-01 (repository skeleton and module
boundaries) and F0-02 (local Compose environment).

- Local Docker Compose environment, health checks, and configuration template — **F0-02**, done.
- Shared API-contract workflow — **F0-03**, done.
- Linting, typing, CI, and secret scanning — **F0-04**, done.
- Test fixtures and quality conventions — **F0-05**, done.

**Phase 0 is complete.** There is no reading interface yet: the web client is a placeholder shell and the
API serves a health endpoint. Extraction arrives in Phase 1B and the readers in Phase 1C.

## Run the stack locally

```bash
make bootstrap   # check prerequisites, create .env with locally generated secrets
make up          # build and start the stack
make health      # per-service health report plus an end-to-end check
make down        # stop the stack without deleting data
```

Then open <http://127.0.0.1:8080>. The API is served from the same origin at `/api`.

Notes:

- The committed configuration template is `env.example`. The upstream documents call it
  `.env.example`, which this repository cannot use; the deviation is recorded in
  [odd/tasks/f0-02-compose-environment.md](odd/tasks/f0-02-compose-environment.md).
- **Only the entrypoint on `127.0.0.1:8080` is published.** PostgreSQL, Redis, and Garage are reachable
  only on the internal Compose network. Use `docker compose exec postgres psql -U rsvp -d rsvp` for
  host-side access.
- External access and TLS are handled by `tailscale serve`, not by this stack.
- Object storage is Garage, not MinIO: `minio/minio` is not anonymously pullable. See
  [docs/decisions/0006-object-storage-provider.md](docs/decisions/0006-object-storage-provider.md).

## Quality gates

```bash
make ci     # repository checks, lint, typecheck, test, contract check, secret scan, dependency audit
```

Individually: `make checks`, `make lint`, `make typecheck`, `make test`, `make contracts-check`,
`make secrets`, `make audit`, and `make scan-images` (which needs the images built). `make lint` verifies
formatting and never rewrites a file; `make format` applies formatting and is meant to be run before a
review candidate exists.

Every gate is described in [docs/development/tooling.md](docs/development/tooling.md), and the policy —
including what is deliberately **not** gated — is in [ADR 0008](docs/decisions/0008-quality-gates.md).

CI calls these same targets, so a command that works locally works in CI by construction. Execution
history lives in the repository's Actions tab: whether the workflow has run is deliberately not stated
here, because a status written into a file is stale the moment it is committed.

## Test fixtures

Sample documents and the vocabulary that describes them live in
[packages/test-fixtures](packages/test-fixtures/README.md): a generated manifest with provenance and an
expected policy outcome per fixture, an adversarial taxonomy whose uncommitted classes carry
reproducible recipes, a canonical golden format, and validators for personal data and credentials.

Nothing there is real. Every fixture is authored in this repository, licensed `CC0-1.0`, and references
only reserved `.invalid` domains.

## API contract

The OpenAPI document is generated from the API and committed at `packages/contracts/openapi.json`. It
is the reviewed source for the typed client in `apps/web`. The conventions it follows — versioning, the
error envelope, opaque identifiers, cursors, idempotency, conditional requests, and request
identifiers — are in [docs/architecture/api-contract.md](docs/architecture/api-contract.md).

```bash
make contracts        # regenerate the golden contract from the application
make client           # regenerate the TypeScript types
make contracts-check  # drift check, then compatibility classification
make client-check     # regenerate types and type-check the web app against them
make test-contract    # contract tests: comparator fixtures and the API error envelope
```

A breaking change fails `make contracts-check` unless `API_CONTRACT_VERSION` was bumped. The check
prints its own blind spots on every run; those gaps are review responsibility, not a guarantee.

Generated files under `packages/contracts/generated/` are never hand-edited.

## Validate boundaries

Requires Python 3 only: no third-party packages, no network access, no running services.

```bash
python3 scripts/check_repository_tree.py        # required paths of the documented tree exist
python3 scripts/check_dependency_boundaries.py  # no framework/ORM/queue/SDK imports in domain code
python3 scripts/check_doc_links.py              # no broken relative links in documentation
```

Each check prints a report and exits non-zero on failure, naming the offending paths.
See [docs/development/verification.md](docs/development/verification.md).
