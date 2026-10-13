# F3-02 — Deterministic RSVP timing and ORP engine

## Goal

A framework-independent engine for fixed WPM, chunking, ORP, and bounded punctuation/word
adjustments (plan line 373). Same input + versioned settings → same plan; no adaptation in fixed
mode.

## Scope decisions

1. **Pure function, no adaptation inputs** (`buildPlan(tokens, settings) → TimingPlan`): workers own
   time; the engine owns the plan. ADR 0020.
2. **One cause per frame** (`max(lengthFactor, punctuationFactor)`, reason names the winner) and
   honest rates: `presented_wpm` + `effective_wpm`.
3. **Structural bounds, no runtime clamp**: factor caps keep every duration inside [30, 3000] ms for
   WPM 100..1500; a property test sweeps the whole range. Invalid settings raise
   `TimingConfigError`.
4. **Versioned policy**: `PLAN_VERSION` + `POLICY_VERSION` travel in the plan;
   `settings_fingerprint` is FNV-1a over canonical inputs (browser-safe, cache identity).
5. **Golden fixtures** pin plan bytes; behavior changes require a version bump + fixture regen.
6. ORP counts code points; abbreviations/decimals/URLs have explicit table rules.

## Tasks

- [x] F3-02-a — Package skeleton + plan contracts (`TimingPlan`, `TimingFrame`, reasons)
- [x] F3-02-b — ORP module (table, punctuation/abbreviation/URL policy, code-point counting)
- [x] F3-02-c — Plan builder (validation, durations, chunks, seek mapping, rates, fingerprint)
- [x] F3-02-d — Tests: unit + boundary + property (whole-WPM sweep) + golden fixtures (27)
- [x] V-1 — `make test` includes the engine suite; typecheck green; deliberate failure verified
- [x] C-1 — Work-unit commit + native review + merge + push

## Evidence

- 27 engine tests green (unit 11, boundary/property 14, golden 2); web typecheck green with the
  `@rsvp/rsvp-engine` alias.
- Deliberate failure verified: changing a punctuation factor breaks the golden fixture + unit tests;
  reverted.
