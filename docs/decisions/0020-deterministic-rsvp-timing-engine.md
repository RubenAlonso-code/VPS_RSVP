# 20. Deterministic RSVP timing and ORP engine

Date: 2026-10-12

## Status

Accepted (package F3-02)

## Context

Fixed-mode RSVP needs a timing engine that can never disagree with itself: the same tokens under the
same settings must produce the same presentation plan on every device, in every session, forever —
playback (F3-03), persistence (F3-04), and mode sync (F3-05) all consume that plan as an input they
must not re-derive. The plan's F3-02 acceptance criteria require: same input + versioned settings →
same plan; every token mapping valid; **no adaptation in fixed mode**; boundary cases for zero/invalid
WPM, abbreviations, decimals, dates, URLs, and multilingual text.

## Decision

**The engine is a pure function.** `buildPlan(tokens, settings) → TimingPlan` has no clock, no
randomness, no network, and no adaptation inputs. Fixed mode contains no adaptation *by
construction* — there is no input a controller could inject. Workers own time (F3-03); the engine
owns only the plan.

**One cause per frame.** A frame's duration is `base(wpm) × max(lengthFactor, punctuationFactor)`,
and its `reason` names the winning cause. Multiplying factors would make "why was this frame
2.3 seconds?" unanswerable; the max keeps every frame explainable and lets the plan expose both
`presented_wpm` (the setting) and `effective_wpm` (what pauses really cost) — the plan never hides
its own policy.

**Bounds are structural, not clamped.** Factor caps (2× length, 2.2× sentence, 1.4× comma, 1.3× URL)
are chosen so `base × factor` stays inside [30 ms, 3000 ms] for every WPM in [100, 1500]. A runtime
clamp that silently rewrites durations would mask policy bugs; instead a property test sweeps the
entire WPM range and proves the bounds hold. Invalid configurations (WPM out of range, unknown
policy tag, zero tokens) raise `TimingConfigError` — never a silently "fixed" plan.

**Policy is versioned and travels with the plan.** `PLAN_VERSION` bumps on behavioral change;
`POLICY_VERSION` (the ORP table + punctuation/abbreviation lists) travels inside every plan's
settings; `settings_fingerprint` (FNV-1a over the canonical inputs — a cache identity, not a secret,
so the engine runs unmodified in the browser with no Node built-ins) identifies the exact inputs.
Golden fixtures pin the plan bytes: any behavioral change fails the golden test until versions are
bumped and fixtures regenerated together.

**Punctuation policy is a table, not a heuristic.** Sentence-final punctuation pauses 2.2×, commas
1.4×. Abbreviations are a fixed list ("Dr.", "etc.", "vs.", …) and any period after a digit
(decimals `3.14`, dates `12.10.2026`) is never a sentence end. URLs are length-adjusted, never ORP
showcases. ORP selection counts **code points**, not UTF-16 units, so multilingual text is correct
by construction.

## Consequences

- Playback, persistence, and sync can store a plan (or re-derive it) with a guarantee of identity —
  the deterministic core the whole phase relies on.
- Presented vs effective WPM are both public: the plan is honest about what pauses cost (the plan's
  risk note), which later becomes the transparent basis for adaptation signals (F8).
- The engine ships as source (`@rsvp/rsvp-engine`), consumed by the web app through path aliases;
  no build step exists yet — the cost of the missing bundler story is deferred to the design-system
  package decision, and the golden tests are what make that safe.
