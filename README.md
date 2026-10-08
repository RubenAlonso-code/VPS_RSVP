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

This repository is at **Phase 0, package F0-01**: repository skeleton and module boundaries only.
There is no runnable stack yet.

- Local Docker Compose environment, health checks, and `.env.example` — **F0-02**, not implemented.
- Shared API-contract workflow — **F0-03**, not implemented.
- Linting, typing, CI, and secret scanning — **F0-04**, not implemented.
- Test fixtures and golden formats — **F0-05**, not implemented.

The `make` commands documented in [CONTRIBUTING.md](CONTRIBUTING.md) therefore do not run yet.

## Validate boundaries

Requires Python 3 only: no third-party packages, no network access, no running services.

```bash
python3 scripts/check_repository_tree.py        # required paths of the documented tree exist
python3 scripts/check_dependency_boundaries.py  # no framework/ORM/queue/SDK imports in domain code
python3 scripts/check_doc_links.py              # no broken relative links in documentation
```

Each check prints a report and exits non-zero on failure, naming the offending paths.
See [docs/development/verification.md](docs/development/verification.md).
