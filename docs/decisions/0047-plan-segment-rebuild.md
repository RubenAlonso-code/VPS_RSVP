# ADR 0047: Segment rebuild of the timing plan at safe sentence boundaries

**Date:** 2026-10-19 · **Status:** Accepted · **Closes:** the ADR 0044 pending "engine/client segment rebuild at safe boundaries (the TS side)" · **Scope:** `packages/rsvp-engine` only.

## Context

The adaptive control loop (ADR 0044) can change a reader's pacing target server-side, and F8-03 gave the reader explicit controls. Applying a new target to a live plan was left as the explicit TS-side pending: `buildPlan` always rebuilds the whole document, so a target change would either jolt the sentence being read or re-time frames the reader already played.

## Decisions

- **D1 — Pure, additive, version-stable.** `rebuildPlanSegment(plan, fromFrame, settings)` and `nextSentenceBoundaryFrame(plan, fromFrame)` are pure functions in the engine. `PLAN_VERSION` stays 2: `buildPlan`'s behavior is untouched, and the only contract change is the optional `TimingPlan.rebuilt_from_frame` marker (absent on plans built by `buildPlan` alone).
- **D2 — The prefix is never rewritten.** Frames `[0, fromFrame)` are carried over verbatim — same objects, same durations, same reasons. A rate change explains itself going forward; played history is evidence.
- **D3 — The suffix is `buildPlan`, not a variant.** Frames `[fromFrame, end)` are rebuilt by the ordinary builder at the new settings and re-based onto dense indices. One timing semantics, no parallel implementation.
- **D4 — Safe boundary = sentence start.** `nextSentenceBoundaryFrame` returns the first frame after `fromFrame` whose previous frame ends a sentence, or `plan.frames.length` when the last frame ends one, or `null` when no boundary exists. Callers decide what to do with `null` (the engine does not guess).
- **D5 — Honesty over the hybrid.** `total_duration_ms` and `effective_wpm` are computed over the whole hybrid plan (prefix at the old rate, suffix at the new), and `settings_fingerprint` fingerprints the new settings over the full token stream — the plan still reports the real cost of its own pauses.
- **D6 — Errors stay loud.** Non-integer or out-of-range boundaries and invalid settings raise `TimingConfigError`; rebuilding at `plan.frames.length` is the identity (nothing left to re-time).

## Client wiring

Manual WPM changes in the reader stay instant (deliberate UX, unchanged). Programmatic application of an adaptation target remains a pending until the adaptation loop exposes an HTTP surface; when it lands, it must call these two functions — boundary first, rebuild second — and never rebuild the whole plan.

## Consequences

Golden and pinning tests are unaffected (verified: 51/51 engine tests). A stored plan with `rebuilt_from_frame` remains replayable by existing consumers, which ignore the optional field.
