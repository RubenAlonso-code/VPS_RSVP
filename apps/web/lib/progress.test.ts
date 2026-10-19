/**
 * Reader progress contracts (F8-01, ADR 0041 D6).
 *
 * Time remaining comes from the plan's own per-frame durations — the plan never estimates its own
 * cost. The measured rate is *real*: presented words over actually elapsed play time, and it is
 * `null` below the maqueta's 3-second threshold, where the number is noise.
 */

import { describe, expect, it } from "vitest";

import { buildPlan, type TimingToken } from "@rsvp/rsvp-engine";

import { measuredWpm, remainingMs } from "./progress";

function planOf(words: string[]): ReturnType<typeof buildPlan> {
  const tokens: TimingToken[] = words.map((normalized_text, ordinal) => ({
    node_stable_id: "n1",
    ordinal,
    normalized_text,
  }));
  return buildPlan(tokens, { wpm: 600, chunk_size: 1, policy: "orp-v2" });
}

describe("remainingMs", () => {
  it("sums the exact durations from the current frame to the end", () => {
    const plan = planOf(["uno", "dos", "tres."]); // 100 + 100 + 220 ms at wpm 600
    expect(remainingMs(plan, 0)).toBe(420);
    expect(remainingMs(plan, 2)).toBe(220);
    expect(remainingMs(plan, 3)).toBe(0); // past the end: nothing remains
  });
});

describe("measuredWpm", () => {
  it("is null below the 3-second threshold: the number would be noise", () => {
    expect(measuredWpm(100, 2_999)).toBeNull();
  });

  it("computes presented words over actually elapsed minutes, rounded", () => {
    // 150 words in 30 s = 300 ppm.
    expect(measuredWpm(150, 30_000)).toBe(300);
    expect(measuredWpm(10, 60_000)).toBe(10);
  });
});
