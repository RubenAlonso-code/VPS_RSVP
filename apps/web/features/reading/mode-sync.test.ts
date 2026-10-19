import { describe, expect, it } from "vitest";

import { buildPlan } from "@rsvp/rsvp-engine";
import type { TimingToken } from "@rsvp/rsvp-engine";

import { frameToNodeAnchor, nodeToFrameIndex, otherModeHref } from "./mode-sync";

function tokens(): TimingToken[] {
  // Two heading nodes carry no tokens; three paragraphs do.
  const out: TimingToken[] = [];
  let ordinal = 0;
  const nodes: Array<[string, number]> = [
    ["heading-1", 0],
    ["para-1", 4],
    ["para-2", 4],
    ["para-3", 4],
  ];
  for (const [node, count] of nodes) {
    for (let i = 0; i < count; i += 1) {
      out.push({ node_stable_id: node, ordinal: ordinal++, normalized_text: `w${ordinal}` });
    }
  }
  return out;
}

const plan = buildPlan(tokens(), { wpm: 300, chunk_size: 1, policy: "orp-v2" });

describe("nodeToFrameIndex", () => {
  it("maps a token-bearing node to its first frame", () => {
    const index = nodeToFrameIndex(plan, "para-2");
    expect(plan.frames[index].tokens[0].node_stable_id).toBe("para-2");
  });

  it("maps a token-less node (heading) to the nearest following frame", () => {
    const index = nodeToFrameIndex(plan, "heading-1");
    expect(index).toBe(0);
    expect(plan.frames[index].tokens[0].node_stable_id).toBe("para-1");
  });

  it("an unknown node and the document start both land on frame 0", () => {
    expect(nodeToFrameIndex(plan, "missing-node")).toBe(0);
    expect(nodeToFrameIndex(plan, null)).toBe(0);
  });

  it("repeated mapping is stable: the same node always yields the same frame", () => {
    expect(nodeToFrameIndex(plan, "para-3")).toBe(nodeToFrameIndex(plan, "para-3"));
    expect(nodeToFrameIndex(plan, "para-3")).toBeGreaterThan(nodeToFrameIndex(plan, "para-1"));
  });
});

describe("frameToNodeAnchor", () => {
  it("maps a frame back to its node", () => {
    const index = nodeToFrameIndex(plan, "para-2");
    expect(frameToNodeAnchor(plan, index)).toBe("para-2");
  });

  it("round-trips through every token-bearing node", () => {
    for (const node of ["para-1", "para-2", "para-3"]) {
      const index = nodeToFrameIndex(plan, node);
      expect(frameToNodeAnchor(plan, index)).toBe(node);
    }
  });

  it("an out-of-range frame clamps instead of crashing", () => {
    expect(frameToNodeAnchor(plan, -5)).toBe("para-1");
    expect(frameToNodeAnchor(plan, 99_999)).toBe("para-3");
  });
});

describe("otherModeHref", () => {
  it("traditional → rsvp carries the anchor and version", () => {
    expect(otherModeHref("doc-1", "traditional", "para-2", 3)).toBe("/documents/doc-1/rsvp?at=para-2&v=3");
    expect(otherModeHref("doc-1", "traditional", "para-2")).toBe("/documents/doc-1/rsvp?at=para-2");
  });

  it("carries the token ordinal when given: the word-click refinement (F8-01 D9)", () => {
    expect(otherModeHref("doc-1", "traditional", "para-2", 3, 5)).toBe(
      "/documents/doc-1/rsvp?at=para-2&v=3&o=5",
    );
    expect(otherModeHref("doc-1", "traditional", "para-2", undefined, 5)).toBe(
      "/documents/doc-1/rsvp?at=para-2&o=5",
    );
  });

  it("rsvp → traditional carries the anchor", () => {
    expect(otherModeHref("doc-1", "rsvp", "para-1", null)).toBe("/documents/doc-1?at=para-1");
  });

  it("no anchor yields a clean URL without an empty query", () => {
    expect(otherModeHref("doc-1", "traditional", null, null)).toBe("/documents/doc-1/rsvp");
  });
});
