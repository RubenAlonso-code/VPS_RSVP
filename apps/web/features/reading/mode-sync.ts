/**
 * The mode-sync contract (package F3-05): switch between the traditional reader and RSVP playback
 * without losing the semantic position.
 *
 * The canonical position is `(version, node_stable_id, token_ordinal, mode)`. The traditional
 * reader's anchor is the topmost visible block's `stable_id` (a node); RSVP's position is a plan
 * frame whose FIRST token carries `(node_stable_id, ordinal)`. Mapping is therefore node-anchored
 * in both directions, and layout changes or pagination never change the stored identity.
 *
 * "Furthest position wins" is deliberately NOT used: rereading would lose the user's place. The
 * switch keeps exactly the position the user is looking at.
 */

import type { TimingPlan } from "@rsvp/rsvp-engine";

/** The frame presenting the first token of `nodeStableId`, its first frame presenting any of the
 * node's tokens (glued chunks), or 0 for an unknown node — the recorded decision: an anchor the
 * plan cannot resolve honestly falls back to the top (review advisory fallback-doc-mismatch). */
export function nodeToFrameIndex(plan: TimingPlan, nodeStableId: string | null): number {
  if (plan.frames.length === 0) {
    return 0;
  }
  // Exact: the node's own first token starts a frame.
  const exact = plan.frames.findIndex(
    (frame) => frame.tokens.length > 0 && frame.tokens[0].node_stable_id === nodeStableId,
  );
  if (exact >= 0) {
    return exact;
  }
  // Nearest following: the first frame that presents any token of the node (e.g. the node's first
  // token is glued to the previous chunk). A node with no frames at all is unknown: 0.
  const anyToken = plan.frames.findIndex((frame) => frame.tokens.some((token) => token.node_stable_id === nodeStableId));
  if (anyToken >= 0) {
    return anyToken;
  }
  return 0;
}

/** The node anchor a plan frame restores in the traditional reader: its first token's node. */
export function frameToNodeAnchor(plan: TimingPlan, frameIndex: number): string | null {
  const frame = plan.frames[Math.min(Math.max(frameIndex, 0), plan.frames.length - 1)];
  const token = frame?.tokens[0];
  return token?.node_stable_id ?? null;
}

/** The reading URL for the other mode, carrying the semantic anchor (`?at=`) and version pin.
 *
 * The optional `ordinal` refines the anchor to one exact token (F8-01 D9): the traditional
 * reader's word clicks link to the RSVP frame presenting that word, not just its node.
 */
export function otherModeHref(
  documentId: string,
  currentMode: "traditional" | "rsvp",
  anchor: string | null,
  version?: number | null,
  ordinal?: number | null,
): string {
  const base =
    currentMode === "traditional"
      ? `/documents/${encodeURIComponent(documentId)}/rsvp`
      : `/documents/${encodeURIComponent(documentId)}`;
  const params = new URLSearchParams();
  if (anchor !== null) {
    params.set("at", anchor);
  }
  if (version != null) {
    params.set("v", String(version));
  }
  if (ordinal != null) {
    params.set("o", String(ordinal));
  }
  const query = params.toString();
  return query === "" ? base : `${base}?${query}`;
}
