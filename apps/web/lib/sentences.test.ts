/**
 * Sentence-map contracts (F8-01, ADR 0041 D5).
 *
 * Sentences derive from the plan's own frames using the engine's `isSentenceEnd` — no second
 * tokenizer. A sentence starts at frame 0 and at every frame that follows a sentence-ending
 * frame. Navigation mirrors the maqueta: backward goes to the current sentence's start unless we
 * are already at (or one frame past) it, in which case it goes to the previous sentence's start;
 * forward goes to the next sentence's start and stays put at the last sentence.
 */

import { describe, expect, it } from "vitest";

import { buildPlan, type TimingPlan, type TimingToken } from "@rsvp/rsvp-engine";

import {
  currentSentenceRange,
  nextSentenceFrame,
  previousSentenceFrame,
  sentenceStartFrames,
} from "./sentences";

function planOf(words: [string, string][]): TimingPlan {
  const tokens: TimingToken[] = words.map(([node, normalized_text], ordinal) => ({
    node_stable_id: node,
    ordinal,
    normalized_text,
  }));
  return buildPlan(tokens, { wpm: 300, chunk_size: 1, policy: "orp-v2" });
}

// hola mundo, qué tal. | todo bien?  -> sentences start at frames 0, 4.
const PLAN = planOf([
  ["n1", "hola"],
  ["n1", "mundo,"],
  ["n1", "qué"],
  ["n1", "tal."],
  ["n2", "todo"],
  ["n2", "bien?"],
]);

describe("sentenceStartFrames", () => {
  it("marks frame 0 and every frame after a sentence-ending frame", () => {
    expect(sentenceStartFrames(PLAN)).toEqual([0, 4]);
  });

  it("reports a single sentence when nothing ends one", () => {
    const plan = planOf([
      ["n1", "uno"],
      ["n1", "dos"],
    ]);
    expect(sentenceStartFrames(plan)).toEqual([0]);
  });
});

describe("previousSentenceFrame", () => {
  it("returns to the sentence's own start when we are deeper than one frame into it", () => {
    expect(previousSentenceFrame(PLAN, 2)).toBe(0);
  });

  it("goes to the previous sentence when we are at (or one past) its start", () => {
    expect(previousSentenceFrame(PLAN, 4)).toBe(0);
    expect(previousSentenceFrame(PLAN, 5)).toBe(0);
  });

  it("stays at the top of the first sentence", () => {
    expect(previousSentenceFrame(PLAN, 0)).toBe(0);
    expect(previousSentenceFrame(PLAN, 1)).toBe(0);
  });
});

describe("currentSentenceRange", () => {
  it("returns the frame range of the sentence containing the index, end-exclusive", () => {
    expect(currentSentenceRange(PLAN, 0)).toEqual([0, 4]);
    expect(currentSentenceRange(PLAN, 3)).toEqual([0, 4]);
    expect(currentSentenceRange(PLAN, 4)).toEqual([4, 6]);
    expect(currentSentenceRange(PLAN, 5)).toEqual([4, 6]);
  });
});

describe("nextSentenceFrame", () => {
  it("jumps to the next sentence's start", () => {
    expect(nextSentenceFrame(PLAN, 0)).toBe(4);
    expect(nextSentenceFrame(PLAN, 2)).toBe(4);
  });

  it("stays put on the last sentence", () => {
    expect(nextSentenceFrame(PLAN, 4)).toBe(4);
    expect(nextSentenceFrame(PLAN, 5)).toBe(5);
  });
});
