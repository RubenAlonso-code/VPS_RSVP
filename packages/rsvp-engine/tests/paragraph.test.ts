/**
 * Paragraph-end pause contracts (F8-01, ADR 0041 D8).
 *
 * A frame whose last token is the last token of its node breathes 1.6x — taking `max` with the
 * other factors, so one cause wins per frame exactly as before. Node boundaries are visible in
 * the token list: a `node_stable_id` change starts a new node. The bump is versioned:
 * PLAN_VERSION 2 with policy orp-v2, and the previous policy is refused, never silently accepted.
 */

import { describe, expect, it } from "vitest";

import { buildPlan, PLAN_VERSION, POLICY_VERSION, TimingConfigError, type TimingToken } from "../src";

const SETTINGS = { wpm: 600, chunk_size: 1, policy: "orp-v2" } as const;

function tokensByNode(words: [string, string][]): TimingToken[] {
  return words.map(([node, normalized_text], ordinal) => ({ node_stable_id: node, ordinal, normalized_text }));
}

describe("paragraph-end pause", () => {
  it("bumps the plan and policy versions", () => {
    expect(PLAN_VERSION).toBe(2);
    expect(POLICY_VERSION).toBe("orp-v2");
  });

  it("refuses the retired policy instead of silently accepting it", () => {
    expect(() => buildPlan(tokensByNode([["a", "hola"]]), { ...SETTINGS, policy: "orp-v1" })).toThrow(
      TimingConfigError,
    );
  });

  it("breathes after the last token of a node", () => {
    const plan = buildPlan(
      tokensByNode([
        ["a", "Fin"],
        ["a", "del"],
        ["a", "párrafo"],
        ["b", "Nuevo"],
        ["b", "inicio"],
      ]),
      SETTINGS,
    );
    expect(plan.frames[0].duration_ms).toBe(100); // not node-final
    expect(plan.frames[1].duration_ms).toBe(100);
    expect(plan.frames[2].duration_ms).toBe(160); // last token of node a: 100 * 1.6
    expect(plan.frames[2].reason).toEqual({ kind: "paragraph_end", base_ms: 100, factor: 1.6 });
    expect(plan.frames[3].duration_ms).toBe(100);
    expect(plan.frames[4].duration_ms).toBe(160); // the final token ends its node too
  });

  it("keeps one cause per frame: sentence punctuation still wins over the paragraph end", () => {
    const plan = buildPlan(
      tokensByNode([
        ["a", "Cierre."],
        ["b", "Sigue"],
      ]),
      SETTINGS,
    );
    expect(plan.frames[0].duration_ms).toBe(220); // 2.2 sentence > 1.6 paragraph
    expect(plan.frames[0].reason).toEqual({ kind: "punctuation_pause", base_ms: 100, factor: 2.2 });
  });

  it("outweighs the comma but not the sentence: paragraph end beats a comma", () => {
    const plan = buildPlan(
      tokensByNode([
        ["a", "corte,"],
        ["b", "sigue"],
      ]),
      SETTINGS,
    );
    expect(plan.frames[0].duration_ms).toBe(160); // 1.6 paragraph > 1.4 comma
    expect(plan.frames[0].reason).toEqual({ kind: "paragraph_end", base_ms: 100, factor: 1.6 });
  });

  it("loses to longer-word slowdowns only when the length factor is larger", () => {
    const long = "extraordinariamente"; // 19 letters: length factor 2 (cap)
    const plan = buildPlan(
      tokensByNode([
        ["a", long],
        ["b", "sigue"],
      ]),
      SETTINGS,
    );
    expect(plan.frames[0].duration_ms).toBe(200); // length 2.0 > paragraph 1.6
    expect(plan.frames[0].reason).toEqual({ kind: "length_adjusted", base_ms: 100, factor: 2 });
  });

  it("never applies the pause mid-node with chunking across boundaries", () => {
    const plan = buildPlan(
      tokensByNode([
        ["a", "Fin"],
        ["b", "del"],
        ["b", "otro"],
      ]),
      { ...SETTINGS, chunk_size: 2 },
    );
    // Frame 0 groups [a:Fin, b:del] — its last token is not node-final, so no paragraph pause.
    expect(plan.frames[0].duration_ms).toBe(100);
    expect(plan.frames[1].duration_ms).toBe(160); // [b:otro] ends its node
  });
});
