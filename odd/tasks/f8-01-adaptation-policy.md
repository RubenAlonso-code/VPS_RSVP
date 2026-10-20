# F8-01 (plan) — Versioned adaptation policy and experiment boundary (essential verifiable)

Signals, evidence thresholds, bounds, cooldowns, exclusions, explanations, and experiment assignment are defined before any automatic pacing change is allowed (plan Phase 6). Scope per user choice: essential verifiable (no HTTP/UI/worker). ADR 0043. Note: distinct from our closed reader-experience package (ADR 0041) that shares the F8-01 number.

## Specs

- **S1** — "Specify signals, evidence thresholds, bounds, cooldowns, exclusions, explanations, and experiment assignment before automatic changes are allowed." Policy is versioned frozen data citing its version on every decision.
- **S2** — "Separate human-performance and device-performance signals": typed, individually-missing signals that never merge into one number.
- **S3** — "Define conservative decrease/increase rules": bounded steps (decrease allowance ≥ increase allowance), absolute wpm floor/ceiling, cooldown between changes.
- **S4** — "Forbid increase after 'too fast' or in protected study sections": protected contexts never adapt; a recent too-fast report caps at hold; increases additionally require human accuracy evidence.
- **S5** — "Add opt-in/disable/fixed mode": decisions exist only for adaptive mode; fixed mode is a complete path (function refuses with adaptation_disabled).
- **S6** — "Every action is reproducible from inputs and policy version": pure decide() returning a DecisionRecord with action, bounded delta, reason codes, evidence, policy id; byte-identical reruns.
- **S7** — "No single error causes an unbounded reaction": noisy/missing signals, wild inputs, and device-only degradation yield bounded deltas or hold/suspend; device signals can never raise the target.
- **S8** — "Policy unit/property tests; noisy/missing signals; oscillation simulations; device-drift cases": the simulation harness pins no-oscillation (bounded direction flips in a window) and bounded reaction as executable scenarios.
- **S9** — "Control-group contract": stable hash assignment per (experiment, reader); control never applies decisions (contract only).
- **S10** — Decision records are append-only and auditable per reader; application to playback plans is F8-02's job.

## Tasks

- **T1** [S1-S10] — ADR 0043 + this document.
- **T2** [S1,S2] — Domain: `AdaptationPolicy` (frozen, `adapt-v1`), `HumanSignal`/`DeviceSignal`/`SignalSnapshot`, `DecisionAction`, `DecisionRecord` shape. RED→GREEN.
- **T3** [S3-S7] — `decide()`: bounds, cooldown, protected contexts, too-fast cap, accuracy-gated increases, fixed-mode refusal, device firewall, suspend. Unit vectors. RED→GREEN.
- **T4** [S7,S8] — Simulation harness: missing/noisy signals hold, oscillation window bound, unbounded-reaction bound, device-drift drift cases. Scenario tests.
- **T5** [S9,S10] — Experiment assignment (stable hash, control contract) + `InMemoryDecisionLog` append-only audit. RED→GREEN.
- **T6** [S1-S10] — Gates (`make ci`), marks, merge FF, push, memory.

## Log

- **L1** (2026-10-19) — User: "F8-01" — the plan's F8-01 (adaptation policy boundary), first package of Phase 6. Scope chosen: "Esencial verificable (recomendado)" — policy schema + deterministic decision with auditable records + simulation harness as tests + control-group contract; no HTTP/UI/worker.
