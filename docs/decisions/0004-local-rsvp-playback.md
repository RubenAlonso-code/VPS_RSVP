# 0004. Local RSVP playback driven by a versioned timing plan

- **Status:** Accepted
- **Date:** 2026-10-08

## Context

RSVP playback advances words at tens to hundreds of items per minute. Round-trip latency and network
jitter at that rate would visibly distort the presentation and make any timing measurement unreliable.
Reading sessions must also survive connectivity loss, because a session is long enough that a dropped
connection is expected rather than exceptional.

## Decision

Playback runs **locally on the client**, driven by a **versioned timing plan** that the server sends
once per session, instead of one network message per word.

From `docs/architecture/README.md:667`:

> For RSVP playback, the server sends a versioned timing plan, not one network message per word.
> Playback remains local and resilient to network jitter. Clients batch interaction events with
> sequence numbers; the API deduplicates and orders them.

A reading session starts with a timing plan (`docs/architecture/README.md:616`), and timing plans are
part of the reading domain data (`docs/architecture/README.md:159`).

## Consequences

- Timing accuracy does not depend on network conditions, and reading survives connectivity loss.
- The timing plan is a versioned contract, so changing its format is a versioned change, not an
  incidental one.
- Clients submit batched interaction events with sequence numbers, so the API must deduplicate and
  order them rather than trusting arrival order.
- The client holds real state (scheduler, offline event buffer), so the client-side worker layer is a
  genuine component rather than a thin view concern.
- The timing library is a separate package, `packages/rsvp-engine`, which must stay deterministic and
  free of UI frameworks. This is enforced by `scripts/check_dependency_boundaries.py`.
- Server-side SSE is a progress channel, never the source of truth: clients refetch after reconnection
  or gaps.

## Sources

- `docs/architecture/README.md:159` — reading domain data includes sessions, positions, events, and timing plans.
- `docs/architecture/README.md:616` — a session starts with a timing plan.
- `docs/architecture/README.md:667` — versioned timing plan, local playback, batched events with sequence numbers.
- `docs/architecture/PLAN_RSVP.md:166` — dependency rules that keep the timing library framework-free.
