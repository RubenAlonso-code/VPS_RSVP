# ADR 0043: Versioned adaptation policy and experiment boundary (F8-01, essential verifiable)

**Status:** Accepted
**Date:** 2026-10-19
**Related:** ADR 0028 (calibration sessions/profiles), ADR 0030 (training plans/mode profiles), ADR 0031 (transparent insights), ADR 0039 (deterministic NLP features), ADR 0041 (reader experience), F5-01..F5-04, F7-02, F8-01..F8-03 of `docs/architecture/PLAN_RSVP.md`.

## Context

Phase 6 begins: automatic pacing changes are only allowed after the boundary that governs them exists. F8-01 defines that boundary — signals, evidence thresholds, bounds, cooldowns, exclusions, explanations, and experiment assignment — before F8-02 wires the control loop and F8-03 adds explanation/undo/fixed-mode UX. The user chose the **essential verifiable scope** (same pattern as F7-03/F7-04): policy schema, deterministic decision function with an auditable decision record, simulation harness as tests, and the control-group contract — no HTTP, no UI, no worker.

Fixed RSVP pacing stays the default and complete product path (PLAN_RSVP risk note): adaptation is opt-in, and no efficacy claim is made without controlled evidence.

## Decisions

**D1 — The policy is versioned frozen data.** `AdaptationPolicy` carries `policy_id` (e.g. `adapt-v1`) and every threshold as named fields: step bounds, absolute wpm floor/ceiling, cooldown window, evidence thresholds, exclusion contexts. Changing any value is a new policy version, never a silent edit. Every decision cites the policy version that produced it.

**D2 — Human and device signals are separate types.** `HumanSignal` carries reader performance evidence (accuracy, self-reported pacing, measured-vs-target wpm) with an `observed_at` timestamp. `DeviceSignal` carries playback health (frame drops, latency, retries). A `SignalSnapshot` may hold any of them as missing. They never merge into one number.

**D3 — The decision is a pure, reproducible function.** `decide(policy, snapshot, context, now) -> DecisionRecord` deterministically maps inputs to one of `hold | decrease | increase | suspend`, with a bounded `delta_wpm`, reason codes, and the evidence used. Reproducibility contract: same inputs + same policy version ⇒ same record, byte-identical.

**D4 — Conservative bounds and cooldown.** One decision moves the target at most `max_decrease_wpm` (larger, protects comprehension) or `max_increase_wpm` (smaller) per step, clamped to `[min_wpm, max_wpm]`. A reader whose target changed less than `cooldown_days` ago receives `hold` with reason `cooldown`. No single error can cause an unbounded reaction: every path returns a bounded delta or a hold.

**D5 — Increases are forbidden on the risk paths.** `increase` requires human evidence above the accuracy threshold AND no recent `too_fast` report AND a non-protected context. Protected contexts (calibration, assessment, training sessions) never adapt — they return `hold` with reason `protected_context`. A recent `too_fast` report forces at most `hold`.

**D6 — Fixed mode is the complete path; adaptation is opt-in.** Decisions are only computed for `mode: adaptive`. A fixed-mode reader gets no decision at all (the function refuses with `adaptation_disabled`). Suspending (`suspend`) is the escape hatch when signals look unreliable; resuming is explicit.

**D7 — Device signals can never raise the target.** Device-only degradation (drift, frame drops) yields `hold` or `suspend` with a device reason. Elevation of the reading target requires human-performance evidence; this is the device-drift firewall.

**D8 — Experiment assignment is stable hashing.** `assign(reader_key, experiment_id, buckets)` maps deterministically (SHA-256 of `experiment_id:reader_key`) to a bucket; the control bucket means decisions may be computed and logged but never applied. The contract exposes `is_control(reader_key, experiment_id)`; no experiment infrastructure beyond that.

**D9 — Decisions are recorded, never auto-applied.** An `InMemoryDecisionLog` stores every `DecisionRecord` append-only per reader. Application to a playback plan is F8-02's job; this package only produces and stores records.

## Scope boundary

In scope: policy schema, signal snapshot, decision function, decision log, experiment assignment, simulation harness (noise/missing/oscillation/device-drift scenarios as tests). Out of scope (honest pendings): HTTP API, UI, the F8-02 control loop that applies deltas to plans, persistent storage, undo/fixed-mode UX (F8-03), and any efficacy claim.

## Consequences

- Nothing adaptive can happen before this boundary says so: opt-in, bounded, cooldown-gated, protected-context-excluded, device-firewalled (D4-D7).
- Every adaptation is explainable from its record (action, delta, reasons, evidence, policy version) — the substrate for F8-03's explanation and undo.
- Control-group readers keep a complete fixed-mode product experience (D8/D6).
- The simulation harness pins the no-oscillation and no-unbounded-reaction properties as executable tests.
