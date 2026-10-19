/**
 * The sync policy core (F6-02, ADR 0035 D4/D5).
 *
 * Two pure policies. The position policy restores the furthest-confirmed position on reconnect;
 * an explicit bookmark always wins — a deliberate act, not a race winner. The version-check
 * policy is the annotation conflict rule before the entity exists (S7): a mutation made against
 * version N applies only against version N, and any mismatch surfaces a conflict instead of
 * silently overwriting. Positions reference canonical token identity, the F3-05 anchor.
 */

export interface PositionAnchor {
  node_stable_id: string;
  token_ordinal: number;
  version: number;
}

export interface PositionCandidate {
  position: PositionAnchor;
  source: string;
}

export type RestoredPositionRule = "bookmark" | "furthest" | "none";

export interface RestoredPosition {
  winner: { position: PositionAnchor; source: string } | null;
  rule: RestoredPositionRule;
  skippedUnresolvable: number;
}

export function resolveRestoredPosition(
  candidates: PositionCandidate[],
  options: { nodeOrder: string[]; bookmark?: PositionAnchor | null },
): RestoredPosition {
  const orderIndex = new Map(options.nodeOrder.map((id, index) => [id, index]));
  if (options.bookmark !== undefined && options.bookmark !== null) {
    // D4: a bookmark is a deliberate user act; it overrides the furthest-confirmed rule.
    return { winner: { position: options.bookmark, source: "bookmark" }, rule: "bookmark", skippedUnresolvable: 0 };
  }
  let best: { candidate: PositionCandidate; index: number } | null = null;
  let skippedUnresolvable = 0;
  // A for-of (not forEach) keeps control-flow tracking of `best` inside this function, so the
  // null check below needs no cast (R2-best-cast).
  for (const [index, candidate] of candidates.entries()) {
    const nodeIndex = orderIndex.get(candidate.position.node_stable_id);
    if (nodeIndex === undefined) {
      // An anchor the document cannot resolve proves nothing: skip and report, never trust.
      skippedUnresolvable += 1;
      continue;
    }
    if (best === null) {
      best = { candidate, index };
      continue;
    }
    const bestIndex = orderIndex.get(best.candidate.position.node_stable_id) ?? -1;
    if (nodeIndex !== bestIndex) {
      if (nodeIndex > bestIndex) best = { candidate, index };
      continue;
    }
    if (candidate.position.token_ordinal > best.candidate.position.token_ordinal) {
      best = { candidate, index };
    }
    // An exact tie stays with the first candidate (callers list the server position first):
    // deterministic, no hidden preference for either side.
  }
  if (best === null) {
    return { winner: null, rule: "none", skippedUnresolvable };
  }
  return { winner: { position: best.candidate.position, source: best.candidate.source }, rule: "furthest", skippedUnresolvable };
}

export type VersionedMutationOutcome =
  | { outcome: "apply" }
  | { outcome: "conflict"; expectedVersion: number; currentVersion: number | null };

export function checkVersionedMutation(input: {
  expectedVersion: number;
  currentVersion: number | null;
}): VersionedMutationOutcome {
  if (input.currentVersion !== null && input.currentVersion === input.expectedVersion) {
    return { outcome: "apply" };
  }
  return { outcome: "conflict", expectedVersion: input.expectedVersion, currentVersion: input.currentVersion };
}
