/**
 * Decision tests for the sync policy core (F6-02, ADR 0035 D4/D5).
 *
 * Two policies live here. The position policy restores the furthest-confirmed position on
 * reconnect, with an explicit bookmark always winning — a deliberate act, not a race winner.
 * The version-check policy is the annotation conflict rule before the entity exists (S7): a
 * mutation made against version N applies only against version N, and any mismatch surfaces a
 * conflict instead of silently overwriting.
 */
import { describe, expect, it } from "vitest";

import {
  checkVersionedMutation,
  resolveRestoredPosition,
  type PositionCandidate,
} from "./sync-policies";

const NODE_ORDER = ["n1", "n2", "n3", "n4"];

function candidate(
  node: string,
  token: number,
  overrides: Partial<Omit<PositionCandidate, "position">> = {},
): PositionCandidate {
  return {
    position: { node_stable_id: node, token_ordinal: token, version: 3 },
    source: "server",
    ...overrides,
  };
}

describe("resolveRestoredPosition", () => {
  it("returns no position when there is nothing to restore", () => {
    const result = resolveRestoredPosition([], { nodeOrder: NODE_ORDER });
    expect(result.winner).toBeNull();
    expect(result.rule).toBe("none");
  });

  it("the furthest-confirmed position wins: a deeper node beats an earlier one", () => {
    const result = resolveRestoredPosition([candidate("n1", 5), candidate("n3", 2)], {
      nodeOrder: NODE_ORDER,
    });
    expect(result.rule).toBe("furthest");
    expect(result.winner?.position.node_stable_id).toBe("n3");
  });

  it("within the same node, the deeper token ordinal wins", () => {
    const result = resolveRestoredPosition([candidate("n2", 1), candidate("n2", 9)], {
      nodeOrder: NODE_ORDER,
    });
    expect(result.rule).toBe("furthest");
    expect(result.winner?.position.token_ordinal).toBe(9);
  });

  it("an exact tie is deterministic: the first candidate (the server) keeps it", () => {
    const result = resolveRestoredPosition([candidate("n2", 4), candidate("n2", 4, { source: "device-x" })], {
      nodeOrder: NODE_ORDER,
    });
    expect(result.rule).toBe("furthest");
    expect(result.winner?.source).toBe("server");
  });

  it("an explicit bookmark always wins over the furthest-confirmed position", () => {
    const bookmark = { node_stable_id: "n1", token_ordinal: 0, version: 3 };
    const result = resolveRestoredPosition([candidate("n4", 9)], {
      nodeOrder: NODE_ORDER,
      bookmark,
    });
    expect(result.rule).toBe("bookmark");
    expect(result.winner?.position).toEqual(bookmark);
  });

  it("candidates with unknown nodes are skipped and reported, never silently trusted", () => {
    const result = resolveRestoredPosition(
      [candidate("n1", 1), candidate("ghost-node", 99, { source: "device-y" })],
      { nodeOrder: NODE_ORDER },
    );
    expect(result.rule).toBe("furthest");
    expect(result.winner?.source).toBe("server");
    expect(result.skippedUnresolvable).toBe(1);
  });
});

describe("checkVersionedMutation", () => {
  it("applies a mutation made against the current version", () => {
    expect(checkVersionedMutation({ expectedVersion: 4, currentVersion: 4 })).toEqual({
      outcome: "apply",
    });
  });

  it("surfaces a conflict on a version mismatch instead of overwriting", () => {
    expect(checkVersionedMutation({ expectedVersion: 3, currentVersion: 5 })).toEqual({
      outcome: "conflict",
      expectedVersion: 3,
      currentVersion: 5,
    });
  });

  it("treats a vanished current version as a conflict, never as an overwrite", () => {
    expect(checkVersionedMutation({ expectedVersion: 2, currentVersion: null })).toEqual({
      outcome: "conflict",
      expectedVersion: 2,
      currentVersion: null,
    });
  });
});
