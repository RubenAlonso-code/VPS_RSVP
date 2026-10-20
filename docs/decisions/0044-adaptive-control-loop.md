# ADR 0044: Adaptive timing control loop (F8-02, essential verifiable scope)

**Status:** Accepted
**Date:** 2026-10-19
**Related:** ADR 0043 (adaptation policy boundary), ADR 0041 (reader experience, engine orp-v2), F3-02, F8-01..F8-03 of `docs/architecture/PLAN_RSVP.md`.

## Context

F8-01 defined the boundary (policy, signals, `decide()`, control-group contract, decision log). F8-02 closes the loop: a controller that evaluates at defined checkpoints, persists decisions with cooldown bookkeeping, and never lets stale or extreme signals cause unbounded changes — while playback stays deterministic once issued. The user chose the **essential verifiable scope** (fifth consecutive): controller + decision store + staleness/replay/fuzzing tests, server-side only.

The playback plan itself is built client-side by `packages/rsvp-engine` from API tokens. Applying a new target there (segment rebuild at a safe boundary) is the explicit pending of this scope.

## Decisions

**D1 — Evaluation happens only at checkpoints.** A `Checkpoint(at, index)` is the only entry point; `index` must be strictly increasing per reader. Late, duplicate, or out-of-order checkpoints (concurrent event arrival) are ignored: the controller returns nothing and the store stays untouched. Between checkpoints nothing evaluates.

**D2 — Stale signals can never trigger an increase.** A snapshot whose human signal is older than the controller's `max_signal_age_days` (7 by default, controller-level guard — the policy schema stays `adapt-v1`) is stale: the controller answers `hold` with reason `stale_signal` and never feeds it to `decide()`. Offline resume therefore degrades to hold until fresh signals arrive.

**D3 — Extreme signals cannot crash or unbound the loop.** Out-of-range values (accuracy outside [0, 1], negative/absurd wpm, frame-drop or retry rates outside [0, 1]) answer `hold` with reason `invalid_signal`. Every path still returns a bounded record (F8-01 D4 guarantees the clamp).

**D4 — The decision store owns cooldown bookkeeping.** The store persists, per reader, the last evaluated checkpoint index, the `last_change_at` (updated only by `increase`/`decrease`), and the append-only record list. The controller reads `last_change_at` from the store and injects it into `DecisionInput` — cooldown survives restarts within the store's lifetime and callers cannot forge it.

**D5 — The control gate decides application, not computation.** Control-bucket readers (ADR 0043 D8) get computed and logged decisions like everyone else; the returned outcome carries `applies: bool` (`False` for control). Applying a decision to a playback plan remains F8-03/future wiring; nothing here mutates plans.

**D6 — Replay is byte-identical.** Feeding the same checkpoint sequence with the same inputs to a fresh controller reproduces the identical record sequence. This is pinned as a test (replay determinism, F8-01 D3 extended across a session).

**D7 — The controller stays simple and observable.** No statistics, no learning, no heuristics beyond the boundary: every decision is explainable from its record (policy id, reasons, evidence, checkpoint index). Plan risk honored.

## Scope boundary

In scope: `AdaptationController`, `DecisionStore`, checkpoint gating, staleness/invalid-signal guards, control gate, replay/fuzzing scenarios as tests. Out of scope (honest pendings): HTTP API, engine/client segment rebuild at safe boundaries (the TS side), persistent storage, undo/fixed-mode UX (F8-03), statistical or learned policies.

## Consequences

- Playback determinism is preserved by construction: the loop only produces records; nothing rewrites an issued plan (D5/D7).
- Stale and extreme data degrade to bounded holds (D2/D3); concurrent duplicate checkpoints are no-ops (D1).
- Cooldown is durable state owned by the store, not caller trust (D4).
- F8-03 can build explanation/undo directly on the store's records (D7).
