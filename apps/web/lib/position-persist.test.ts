/**
 * Decision tests for the resilient position persistence (F6-02, ADR 0035 D2, S1/S4).
 *
 * F3-04 persists the resumable position best-effort: a failed PUT vanished silently. The
 * resilient capture queues the position report durably when the network fails, so the sync
 * loop replays it on reconnect — the position is never lost to an offline moment.
 */
import { describe, expect, it, vi } from "vitest";

import { persistPositionResilient, type PositionBody } from "./position-persist";

const BODY: PositionBody = {
  device_id: "device-A",
  version: 3,
  node_stable_id: "n2",
  token_ordinal: 7,
  mode: "rsvp",
};

function deps(overrides: Partial<Parameters<typeof persistPositionResilient>[1]> = {}) {
  return {
    post: vi.fn(async () => {}),
    enqueue: vi.fn(async () => {}),
    newId: () => "mut-fixed",
    now: () => "2026-10-19T10:00:00Z",
    ...overrides,
  };
}

describe("persistPositionResilient", () => {
  it("does not queue anything when the PUT succeeds", async () => {
    const d = deps();
    const result = await persistPositionResilient({ documentId: "doc-1", body: BODY }, d);
    expect(result.queued).toBe(false);
    expect(d.enqueue).not.toHaveBeenCalled();
  });

  it("queues the report durably when the network fails, enveloped with its document", async () => {
    const d = deps({ post: vi.fn(async () => { throw new Error("sin conexión"); }) });
    const result = await persistPositionResilient({ documentId: "doc-1", body: BODY }, d);
    expect(result.queued).toBe(true);
    // The envelope carries the document: the drain must know which position endpoint to replay.
    expect(d.enqueue).toHaveBeenCalledWith({
      client_mutation_id: "mut-fixed",
      device_id: "device-A",
      kind: "position",
      payload: { document_id: "doc-1", position: BODY },
      created_at: "2026-10-19T10:00:00Z",
    });
  });

  it("a queue failure is not swallowed: it propagates to the caller", async () => {
    const d = deps({
      post: vi.fn(async () => { throw new Error("sin conexión"); }),
      enqueue: vi.fn(async () => { throw new Error("almacén lleno"); }),
    });
    await expect(persistPositionResilient({ documentId: "doc-1", body: BODY }, d)).rejects.toThrow("almacén lleno");
  });
});
