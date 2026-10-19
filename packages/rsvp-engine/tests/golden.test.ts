/**
 * Golden-plan tests (package F3-02).
 *
 * The fixtures pin the exact plan bytes for a representative sentence: any behavioral change —
 * ORP table, punctuation policy, rounding, fingerprint — fails these tests, and the fix is a
 * `PLAN_VERSION`/`POLICY_VERSION` bump with a regenerated fixture, never a silent plan drift.
 */

import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

import { buildPlan, PLAN_VERSION, type TimingPlan, type TimingToken } from "../src";

const HERE = dirname(fileURLToPath(import.meta.url));
const WORDS = [
  "El",
  "tiempo",
  "determinista",
  "es",
  "la",
  "base.",
  "Una",
  "frase,",
  "luego",
  "otra",
  "frase.",
  "https://ejemplo.org/ruta",
];

function goldenTokens(): TimingToken[] {
  return WORDS.map((normalized_text, ordinal) => ({ node_stable_id: "n1", ordinal, normalized_text }));
}

describe("golden plans", () => {
  it("reproduces the wpm=600 golden plan byte for byte", () => {
    const golden = JSON.parse(
      readFileSync(join(HERE, "fixtures", "golden-plan-orp-v2-wpm600.json"), "utf8"),
    ) as TimingPlan;
    const rebuilt = buildPlan(goldenTokens(), { wpm: 600, chunk_size: 1, policy: "orp-v2" });
    expect(rebuilt).toEqual(golden);
    expect(rebuilt.plan_version).toBe(PLAN_VERSION);
  });

  it("keeps the golden plan's invariants: totals, coverage, and ORP sanity", () => {
    const golden = JSON.parse(
      readFileSync(join(HERE, "fixtures", "golden-plan-orp-v2-wpm600.json"), "utf8"),
    ) as TimingPlan;
    expect(golden.frames.reduce((sum, frame) => sum + frame.duration_ms, 0)).toBe(golden.total_duration_ms);
    expect(golden.frames.flatMap((frame) => frame.tokens)).toHaveLength(WORDS.length);
    for (const frame of golden.frames) {
      if (frame.orp !== null) {
        const word = frame.tokens[frame.orp.token_index].normalized_text;
        expect(frame.orp.char_index).toBeLessThan([...word].length);
        expect(frame.orp.char_index).toBeGreaterThanOrEqual(0);
      }
    }
  });
});
