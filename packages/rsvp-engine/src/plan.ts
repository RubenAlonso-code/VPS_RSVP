/**
 * The timing plan's input and output contracts (package F3-02).
 *
 * The engine is deterministic and pure: no clocks, no randomness, no network, no adaptation. A plan
 * is a function of (tokens, versioned settings) alone, so the same inputs under the same plan
 * version always produce the same frames — the property every later layer (worker playback F3-03,
 * session persistence F3-04) relies on.
 */

/** One input token, mirroring the canonical model's token identity (F2-01). */
export interface TimingToken {
  node_stable_id: string;
  ordinal: number;
  normalized_text: string;
}

/** Fixed-mode settings. Every field is required: no hidden defaults. */
export interface TimingSettings {
  /** Presented words per minute, before punctuation and length adjustments. */
  wpm: number;
  /** Tokens per frame; 1 is classic single-word RSVP. */
  chunk_size: number;
  /** Versioned policy tag: which punctuation/length table the plan was built with. */
  policy: string;
}

/** Why a frame lasts what it lasts: the plan is explainable, not magical. */
export type FrameReason =
  | { kind: "base"; base_ms: number }
  | { kind: "length_adjusted"; base_ms: number; factor: number }
  | { kind: "punctuation_pause"; base_ms: number; factor: number }
  | { kind: "paragraph_end"; base_ms: number; factor: number };

export interface TimingFrame {
  /** Frame index, dense from 0. */
  index: number;
  /** The tokens presented together, in document order. */
  tokens: TimingToken[];
  /** Displayed duration in whole milliseconds (the scheduler rounds down never; >=1). */
  duration_ms: number;
  /** Index into `tokens`, then into the string, of the Optimal Recognition Point. */
  orp: { token_index: number; char_index: number } | null;
  /** The deterministic cause of the duration. */
  reason: FrameReason;
}

/** The plan's reported rates: presented WPM is the setting; effective WPM is what pauses really cost. */
export interface PlanRates {
  presented_wpm: number;
  effective_wpm: number;
}

export interface TimingPlan {
  /** Bumped on any behavioral change; a stored plan carries the version that produced it. */
  plan_version: number;
  settings: TimingSettings;
  frames: TimingFrame[];
  total_duration_ms: number;
  rates: PlanRates;
  /** SHA-256 over the canonical JSON of the inputs, for audit and cache identity. */
  settings_fingerprint: string;
  /** Set when frames [rebuilt_from_frame, end) were re-timed after the plan was first built (ADR 0044 pending). */
  rebuilt_from_frame?: number;
}

/** Raised for invalid configuration or impossible inputs; the plan is never silently "fixed". */
export class TimingConfigError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "TimingConfigError";
  }
}
