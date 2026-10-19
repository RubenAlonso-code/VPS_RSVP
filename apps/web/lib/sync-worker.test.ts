/**
 * Decision tests for the sync worker's drain core (F6-02, ADR 0035 D3/D6).
 *
 * The drain flushes one device's queue in strict per-device sequence order, one batch at a
 * time, against the F3-04 endpoints (idempotent by client IDs, so a replay never duplicates).
 * A confirmed mutation leaves the queue; the first failure stops that device's drain and stays
 * queued with its reason — visible, retried on the next drain, never silently dropped.
 */
import { describe, expect, it } from "vitest";

import { drainDeviceQueue, type SyncSender } from "./sync-worker";
import type { QueuedMutation } from "./sync-store-core";

function queued(
  clientMutationId: string,
  sequence: number,
  deviceId = "device-A",
): QueuedMutation {
  return {
    client_mutation_id: clientMutationId,
    device_id: deviceId,
    sequence,
    kind: "reading-event",
    payload: { event_type: "position_report" },
    created_at: "2026-10-19T10:00:00Z",
  };
}

const okSender: SyncSender = async () => ({ ok: true });

describe("drainDeviceQueue", () => {
  it("sends nothing for an empty queue", async () => {
    const sent: string[] = [];
    const result = await drainDeviceQueue([], "device-A", async (m) => {
      sent.push(m.client_mutation_id);
      return { ok: true };
    });
    expect(sent).toEqual([]);
    expect(result.confirmedIds).toEqual([]);
    expect(result.failed).toEqual([]);
    expect(result.remaining).toEqual([]);
  });

  it("drains only that device's mutations in strict sequence order", async () => {
    const queue = [
      queued("b-1", 1, "device-B"),
      queued("a-2", 2),
      queued("a-1", 1),
      queued("a-3", 3),
    ];
    const sent: string[] = [];
    const result = await drainDeviceQueue(queue, "device-A", async (m) => {
      sent.push(m.client_mutation_id);
      return { ok: true };
    });
    expect(sent).toEqual(["a-1", "a-2", "a-3"]);
    expect(result.confirmedIds).toEqual(["a-1", "a-2", "a-3"]);
    expect(result.failed).toEqual([]);
    expect(result.remaining.map((m) => m.client_mutation_id)).toEqual(["b-1"]);
  });

  it("respects the batch size: only batchSize mutations leave per drain", async () => {
    const queue = [queued("a-1", 1), queued("a-2", 2), queued("a-3", 3)];
    const sent: string[] = [];
    const result = await drainDeviceQueue(queue, "device-A", async (m) => {
      sent.push(m.client_mutation_id);
      return { ok: true };
    }, { batchSize: 2 });
    expect(sent).toEqual(["a-1", "a-2"]);
    expect(result.remaining.map((m) => m.client_mutation_id)).toEqual(["a-3"]);
  });

  it("stops at the first failure: the failed mutation and the rest stay queued with the reason", async () => {
    const queue = [queued("a-1", 1), queued("a-2", 2), queued("a-3", 3)];
    const sender: SyncSender = async (m) =>
      m.client_mutation_id === "a-2" ? { ok: false, reason: "503 del servidor" } : { ok: true };
    const result = await drainDeviceQueue(queue, "device-A", sender);
    expect(result.confirmedIds).toEqual(["a-1"]);
    expect(result.failed).toEqual([{ client_mutation_id: "a-2", reason: "503 del servidor" }]);
    expect(result.remaining.map((m) => m.client_mutation_id)).toEqual(["a-2", "a-3"]);
  });

  it("a failed mutation is retried on the next drain (server dedup makes replays safe)", async () => {
    const queue = [queued("a-1", 1)];
    let attempts = 0;
    const flaky: SyncSender = async () => {
      attempts += 1;
      return attempts === 1 ? { ok: false, reason: "sin conexión" } : { ok: true };
    };
    const first = await drainDeviceQueue(queue, "device-A", flaky);
    expect(first.failed).toHaveLength(1);
    const second = await drainDeviceQueue(first.remaining, "device-A", flaky);
    expect(second.confirmedIds).toEqual(["a-1"]);
    expect(second.remaining).toEqual([]);
  });

  it("an ok-only drain leaves nothing behind", async () => {
    const queue = [queued("a-1", 1), queued("b-1", 1, "device-B")];
    const result = await drainDeviceQueue(queue, "device-A", okSender);
    expect(result.remaining.map((m) => m.client_mutation_id)).toEqual(["b-1"]);
  });
});
