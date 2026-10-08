# 0001. Modular monolith with isolated workers

- **Status:** Accepted
- **Date:** 2026-10-08

## Context

The platform serves several distinct workloads: synchronous HTTP and SSE traffic for readers,
CPU-bound and long-running document work, and optional AI calls that may fail or be budgeted. It is
early in delivery and the domain boundaries are still being validated.

`docs/architecture/README.md:972` records the tradeoff the project accepted:

> The initial modular monolith plus isolated workers is deliberate. Splitting every module into a
> service too early increases deployment, consistency, and debugging costs without improving the
> learner experience.

## Decision

Build a **modular monolith with isolated workers**: one deployable API process plus separate worker
processes, organised internally by the domain/application/adapters/transports split described in
`docs/architecture/README.md` (section "Repository Structure").

Framework and provider choices stay replaceable because dependencies point inward
(`docs/architecture/README.md:141`, `docs/architecture/README.md:165`).

Deployable services are not split prematurely. `services/model-gateway` and `services/ocr` remain
optional separations that arrive with their phases.

## Consequences

- One repository, one set of contracts, one migration path, and one test suite to reason about.
- Boundaries are enforced by rule and by test rather than by network distance, so a boundary violation
  is a review and check failure rather than an impossibility.
- Scaling is coarse-grained: whole worker classes scale, not individual functions.
- Extracting a module into a service later stays possible precisely because the domain does not import
  outward.

## Sources

- `docs/architecture/README.md:141` — modular/hexagonal boundaries keep framework and provider choices replaceable.
- `docs/architecture/README.md:165` — dependencies point inward toward domain contracts.
- `docs/architecture/README.md:972` — the modular monolith plus isolated workers is deliberate.
- `docs/architecture/PLAN_RSVP.md:166` — dependency rules: domain → ports; adapters → domain/application; transports → application.
