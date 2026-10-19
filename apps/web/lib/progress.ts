/**
 * Reader progress math (F8-01, ADR 0041 D6).
 *
 * Time remaining comes from the plan's own per-frame durations — the plan never estimates its own
 * cost. The measured rate is *real*: presented words over actually elapsed play time, and it is
 * `null` below the maqueta's 3-second threshold, where the number is noise rather than evidence.
 */

import type { TimingPlan } from "@rsvp/rsvp-engine";

/** Exact time remaining from `frameIndex` to the end, in milliseconds. */
export function remainingMs(plan: TimingPlan, frameIndex: number): number {
  let total = 0;
  for (let index = Math.max(0, frameIndex); index < plan.frames.length; index += 1) {
    total += plan.frames[index].duration_ms;
  }
  return total;
}

/** Below this much real play time, a measured rate says nothing (the maqueta's threshold). */
const MEASURED_MIN_ELAPSED_MS = 3_000;

/**
 * Real measured rate: presented words over actually elapsed play time, rounded to whole ppm —
 * or `null` when the run is too short to mean anything.
 */
export function measuredWpm(words: number, elapsedMs: number): number | null {
  if (elapsedMs < MEASURED_MIN_ELAPSED_MS) {
    return null;
  }
  return Math.round(words / (elapsedMs / 60_000));
}
