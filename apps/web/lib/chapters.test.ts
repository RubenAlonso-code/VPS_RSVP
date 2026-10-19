/**
 * Chapter-map contracts (F8-01, ADR 0041 D6).
 *
 * Headings carry no RSVP tokens, so chapters arrive as node ranges: the reader feeds the
 * document-order node list and the plan, and the map assigns every tokenized node to the chapter
 * of the last heading seen before it. Nodes before any heading are the untitled preamble of
 * chapter 1. Without heading data — or with an incomplete node list (pagination mid-book) — the
 * map is `null` and the bar degrades honestly to a plain scrubber.
 */

import { describe, expect, it } from "vitest";

import { buildPlan, type TimingToken } from "@rsvp/rsvp-engine";

import { chapterMap } from "./chapters";

function planOfNodes(words: [string, string][]): ReturnType<typeof buildPlan> {
  const tokens: TimingToken[] = words.map(([node, normalized_text], ordinal) => ({
    node_stable_id: node,
    ordinal,
    normalized_text,
  }));
  return buildPlan(tokens, { wpm: 600, chunk_size: 1, policy: "orp-v2" });
}

const NODES = [
  { stable_id: "h1", type: "heading" },
  { stable_id: "p1", type: "paragraph" },
  { stable_id: "p2", type: "paragraph" },
  { stable_id: "h2", type: "heading" },
  { stable_id: "p3", type: "paragraph" },
];

const PLAN = planOfNodes([
  ["p1", "uno"],
  ["p1", "dos."],
  ["p2", "tres"],
  ["p3", "cuatro"],
  ["p3", "cinco."],
]);

describe("chapterMap", () => {
  it("assigns each frame to the chapter of its node's heading", () => {
    const map = chapterMap(NODES, PLAN);
    expect(map).not.toBeNull();
    expect(map?.count).toBe(2);
    for (let frame = 0; frame <= 2; frame += 1) {
      expect(map?.chapterOfFrame(frame)).toBe(0);
    }
    for (let frame = 3; frame <= 4; frame += 1) {
      expect(map?.chapterOfFrame(frame)).toBe(1);
    }
  });

  it("places chapter ticks at the first frame of each later chapter", () => {
    const map = chapterMap(NODES, PLAN);
    // Chapter 2 starts at frame 3 of 5: 3/4 of the bar.
    expect(map?.tickPercents).toEqual([75]);
  });

  it("treats nodes before any heading as the preamble of chapter 1", () => {
    const plan = planOfNodes([
      ["p0", "preámbulo"],
      ["p1", "uno"],
    ]);
    const map = chapterMap(
      [
        { stable_id: "p0", type: "paragraph" },
        { stable_id: "h1", type: "heading" },
        { stable_id: "p1", type: "paragraph" },
      ],
      plan,
    );
    expect(map?.count).toBe(2);
    expect(map?.chapterOfFrame(0)).toBe(0);
    expect(map?.chapterOfFrame(1)).toBe(1);
  });

  it("is null without headings: the bar degrades to a plain scrubber", () => {
    const plan = planOfNodes([
      ["p1", "uno"],
      ["p1", "dos"],
    ]);
    expect(chapterMap([{ stable_id: "p1", type: "paragraph" }], plan)).toBeNull();
  });

  it("is null when the node list is incomplete (pagination mid-book)", () => {
    expect(chapterMap(NODES, PLAN, { complete: false })).toBeNull();
  });
});
