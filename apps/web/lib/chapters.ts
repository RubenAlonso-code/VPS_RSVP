/**
 * Chapter mapping for the reader progress bar (F8-01, ADR 0041 D6).
 *
 * Headings carry no RSVP tokens, so chapters arrive as node ranges: the reader feeds the
 * document-order node list and the plan, and the map assigns every tokenized node to the chapter
 * of the last heading seen before it. Nodes before any heading are the untitled preamble of
 * chapter 1. Without heading data — or with an incomplete node list (pagination mid-book) — the
 * map is `null` and the bar degrades honestly to a plain scrubber.
 */

import type { TimingPlan } from "@rsvp/rsvp-engine";

export interface ChapterMap {
  /** How many chapters the map covers (1-based for display). */
  count: number;
  /** The 0-based chapter of a plan frame index. */
  chapterOfFrame: (frameIndex: number) => number;
  /** Percent position of each chapter boundary after the first, for the bar's ticks. */
  tickPercents: number[];
}

export interface ChapterMapOptions {
  /** False while content pagination has not reached the end: an incomplete map would lie. */
  complete?: boolean;
}

interface NodeLike {
  stable_id: string;
  type: string;
}

export function chapterMap(
  nodes: readonly NodeLike[],
  plan: TimingPlan,
  options: ChapterMapOptions = {},
): ChapterMap | null {
  if (options.complete === false) {
    return null;
  }
  // First-occurrence frame index of every tokenized node, in plan order.
  const firstFrameOfNode = new Map<string, number>();
  for (let index = 0; index < plan.frames.length; index += 1) {
    for (const token of plan.frames[index].tokens) {
      if (!firstFrameOfNode.has(token.node_stable_id)) {
        firstFrameOfNode.set(token.node_stable_id, index);
      }
    }
  }
  if (firstFrameOfNode.size === 0) {
    return null;
  }

  // Walk the document: every tokenized node belongs to the chapter of the last heading seen.
  let chapter = 0;
  let count = 0;
  const chapterOfNode = new Map<string, number>();
  const chapterFirstFrame: number[] = [];
  let sawHeading = false;
  for (const node of nodes) {
    if (node.type === "heading") {
      if (sawHeading || chapterFirstFrame.length > 0) {
        chapter += 1;
      }
      sawHeading = true;
      continue;
    }
    const firstFrame = firstFrameOfNode.get(node.stable_id);
    if (firstFrame === undefined) {
      continue; // a node without tokens (or from another version): it carries no frames
    }
    if (chapterOfNode.has(node.stable_id)) {
      continue;
    }
    count = Math.max(count, chapter + 1);
    if (chapterFirstFrame.length <= chapter) {
      chapterFirstFrame.push(firstFrame);
    }
    chapterOfNode.set(node.stable_id, chapter);
  }
  if (count === 0 || !sawHeading) {
    return null; // no headings at all: chapters do not exist, a plain scrubber is the honest answer
  }
  const total = plan.frames.length;
  const chapterOfFrame = (frameIndex: number): number => {
    let current = 0;
    for (let boundary = 0; boundary < chapterFirstFrame.length; boundary += 1) {
      if (frameIndex >= chapterFirstFrame[boundary]) {
        current = boundary;
      }
    }
    return current;
  };
  const tickPercents = chapterFirstFrame
    .slice(1)
    .map((frame) => (total > 1 ? (frame / (total - 1)) * 100 : 0));
  return { count, chapterOfFrame, tickPercents };
}
