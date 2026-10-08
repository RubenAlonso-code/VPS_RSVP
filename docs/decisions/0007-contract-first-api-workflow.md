# 0007. Contract-first API workflow with a committed golden specification

- **Status:** Accepted
- **Date:** 2026-10-08

## Context

The plan requires FastAPI's OpenAPI output to be "the reviewed source for typed web clients and event
schemas", with generated output that is reproducible and a compatibility check that fails on a
breaking change unless it was explicitly versioned (`docs/architecture/PLAN_RSVP.md`, F0-03).

Three questions had to be answered, and the plan does not answer them:

1. Where does the reviewed artifact live, and what makes it reproducible?
2. What does "explicitly versioned" mean, precisely, to a machine?
3. How does the check run, given that generating the specification requires the API's dependencies?

## Decision

**The committed `packages/contracts/openapi.json` is the reviewed artifact.** It is generated from the
application, committed, and compared byte for byte by `make contracts-check`. A change to the API
without a regenerated contract fails. The serialisation is canonical — sorted keys, sorted paths,
sorted parameters, stable indentation — because a comparison between two non-canonical documents would
report formatting noise as drift.

**"Explicitly versioned" means `info.version` changed.** That value comes from `API_CONTRACT_VERSION`.
The compatibility check compares the candidate against the golden file at a git ref (default `main`)
and:

- fails when breaking changes exist and the version is unchanged;
- passes when the version moved, printing the breaking changes and the version transition;
- always prints its own blind spots.

A machine-checkable definition matters more than a semantic one here: "the version moved" cannot be
argued with, whereas "this change is intentional" can.

**Generation runs inside the API container and writes to stdout.** The host therefore needs no Python
dependencies, no virtualenv, and no second source of truth. `make contracts` redirects that output into
the golden file.

**Generated TypeScript types are committed.** Reproducibility is only checkable if the generated output
is in the repository. `packages/contracts/README.md` states the never-hand-edit rule where a reader
will look for it.

**The compatibility check is dependency-free** and lives in `scripts/`, consistent with F0-01. Its
tests use `unittest` and are executed directly rather than through `unittest discover`, which requires
an `__init__.py` package and was verified to fail without one.

## Consequences

- The contract cannot drift silently from the code: drift is a failed check with a diff.
- A breaking change is impossible to merge quietly; it produces a loud list and requires a version bump
  that is visible in the diff.
- Committing generated files means the repository carries an artifact that must be regenerated. That is
  the intended cost of making the contract reviewable.
- The compatibility ruleset is finite and stated. Its blind spots are printed on every run, so the
  residual risk is assigned to review rather than hidden.
- Two version markers coexist (`info.version` and the `v1` path prefix) and answer different questions;
  a reader who confuses them will assume the check is weaker or stronger than it is. This is documented
  in `docs/architecture/api-contract.md`.
- Event schemas are not covered yet. The objective names them, but no producer exists before Phase 1A,
  and specifying payloads with no consumer would be speculation.

## Sources

- `docs/architecture/PLAN_RSVP.md:194-207` — F0-03 objective, steps, deliverables, acceptance criteria, and verification.
- `docs/architecture/README.md:669-715` — `packages/contracts` is "Generated/shared API types and schemas".
- `docs/architecture/README.md:598` — server-side authorization on every resource and event subscription.
- `docs/architecture/README.md:487` — the documented resource path shape `/api/v1/documents/{document_id}/content`.
