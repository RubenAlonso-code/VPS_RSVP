# F8-02 — Adaptive timing control loop (essential verifiable)

Apply bounded timing-plan changes at safe boundaries while preserving deterministic session playback (plan Phase 6). Scope per user choice: essential verifiable (controller + store server-side; engine/client rewiring pending). ADR 0044.

## Specs

- **S1** — "Evaluate only at defined checkpoints": `Checkpoint(at, index)` strictly increasing per reader; late/duplicate/out-of-order checkpoints are ignored no-ops.
- **S2** — "Stale data cannot trigger an increase": human signals older than `max_signal_age_days` answer `hold`/`stale_signal` and never reach `decide()`.
- **S3** — "Persist inputs/action/explanation": the decision store keeps the append-only record list per reader, the last checkpoint index, and the cooldown source (`last_change_at`, updated only by increase/decrease).
- **S4** — "Implement cooldown": the controller injects the store's `last_change_at` into the decision input; callers cannot forge it.
- **S5** — "Handle stale/offline signals": offline resume degrades to holds until fresh signals arrive; extreme/out-of-range signal values answer `hold`/`invalid_signal` without crashing.
- **S6** — "Playback plan stays deterministic once issued": the loop only produces records with an `applies` flag (control gate); it never rewrites a plan.
- **S7** — "Replay tests": the same checkpoint sequence with the same inputs reproduces the identical record sequence on a fresh controller.
- **S8** — "Concurrent event arrival": out-of-order/duplicate checkpoint indices are safe no-ops.
- **S9** — "Extreme signal fuzzing": adversarial values (accuracy outside [0,1], absurd wpm, rates outside [0,1]) always yield bounded holds or bounded deltas, never exceptions.

## Tasks

- **T1** [S1-S9] — ADR 0044 + this document.
- **T2** [S3,S4] — `DecisionStore`: checkpoint index tracking, cooldown persistence (only increase/decrease move `last_change_at`), append-only records with copies. RED→GREEN.
- **T3** [S1,S2,S5,S6] — `AdaptationController`: checkpoint gating, staleness firewall, invalid-signal guard, control gate (`applies`), cooldown injection. RED→GREEN.
- **T4** [S7,S8,S9] — Replay, concurrent-arrival, and extreme-signal fuzzing scenarios over the built loop.
- **T5** [S1-S9] — Gates (`make ci`), marks, merge FF, push, memory.

## Log

- **L1** (2026-10-19) — User: "F8-02" — the plan's F8-02 (adaptive timing control loop). Scope chosen: "Esencial verificable (recomendado)" — controller + decision store server-side with staleness/replay/fuzzing tests; engine/client segment rebuild, HTTP, and persistent storage stay explicit pendings.
