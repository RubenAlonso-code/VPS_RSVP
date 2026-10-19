/**
 * Decision tests for the offline sync mutation store's pure core (F6-02, ADR 0035 D2/D3).
 *
 * The queue is the durable heart of offline sync: client mutation IDs make every mutation
 * idempotent, the per-device sequence orders the flush, confirming removes exactly one
 * mutation, and the queue is bounded with an honest visible drop count. The IndexedDB wrapper
 * stays thin; these tests pin the rules.
 */
import { describe, expect, it } from "vitest";

import {
  MAX_SYNC_MUTATIONS,
  confirmMutation,
  enqueueMutation,
  flushBatchForDevice,
  nextSequenceFor,
  pendingForDevice,
  type QueuedMutation,
} from "./sync-store-core";

function mutation(overrides: Partial<QueuedMutation> = {}): Omit<QueuedMutation, "sequence"> {
  return {
    client_mutation_id: "mut-1",
    device_id: "device-A",
    kind: "reading-event",
    payload: { event_type: "position_report" },
    created_at: "2026-10-19T10:00:00Z",
    ...overrides,
  };
}

function queued(sequence: number, overrides: Partial<QueuedMutation> = {}): QueuedMutation {
  return { ...mutation(overrides), sequence };
}

describe("nextSequenceFor", () => {
  it("numbers mutations per device, starting at 1", () => {
    const queue = [queued(1), queued(2, { client_mutation_id: "mut-2" })];
    expect(nextSequenceFor(queue, "device-A")).toBe(3);
    expect(nextSequenceFor(queue, "device-B")).toBe(1);
  });
});

describe("enqueueMutation", () => {
  it("assigns the next per-device sequence and appends", () => {
    const result = enqueueMutation([], mutation());
    expect(result.mutation.sequence).toBe(1);
    expect(result.queue).toHaveLength(1);
    expect(result.dropped).toBe(0);
  });

  it("is idempotent on the client mutation ID: the same ID never enqueues twice", () => {
    const first = enqueueMutation([], mutation());
    const second = enqueueMutation(first.queue, mutation());
    expect(second.queue).toHaveLength(1);
    expect(second.mutation).toBe(first.mutation);
  });

  it("drops the oldest mutation when the bound is exceeded and reports the drop honestly", () => {
    let queue: QueuedMutation[] = [];
    for (let i = 0; i < MAX_SYNC_MUTATIONS; i += 1) {
      queue = enqueueMutation(queue, mutation({ client_mutation_id: `mut-${i}` })).queue;
    }
    const result = enqueueMutation(queue, mutation({ client_mutation_id: "mut-new" }));
    expect(result.queue).toHaveLength(MAX_SYNC_MUTATIONS);
    expect(result.dropped).toBe(1);
    expect(result.queue.some((m) => m.client_mutation_id === "mut-0")).toBe(false);
    expect(result.queue.some((m) => m.client_mutation_id === "mut-new")).toBe(true);
  });
});

describe("confirmMutation", () => {
  it("removes exactly the confirmed mutation", () => {
    const { queue } = enqueueMutation([], mutation());
    const result = confirmMutation(queue, "mut-1");
    expect(result.removed).toBe(true);
    expect(result.queue).toHaveLength(0);
  });

  it("is idempotent: confirming an unknown ID changes nothing", () => {
    const { queue } = enqueueMutation([], mutation());
    const result = confirmMutation(queue, "never-queued");
    expect(result.removed).toBe(false);
    expect(result.queue).toHaveLength(1);
  });
});

describe("flushBatchForDevice", () => {
  it("returns only that device's mutations in strict sequence order", () => {
    const queue = [
      queued(2, { client_mutation_id: "a-2" }),
      queued(1, { client_mutation_id: "b-1", device_id: "device-B" }),
      queued(1, { client_mutation_id: "a-1" }),
    ];
    const batch = flushBatchForDevice(queue, "device-A", 10);
    expect(batch.map((m) => m.client_mutation_id)).toEqual(["a-1", "a-2"]);
  });

  it("respects the batch size limit", () => {
    const queue = [queued(1), queued(2, { client_mutation_id: "a-2" }), queued(3, { client_mutation_id: "a-3" })];
    const batch = flushBatchForDevice(queue, "device-A", 2);
    expect(batch.map((m) => m.client_mutation_id)).toEqual(["mut-1", "a-2"]);
  });
});

describe("pendingForDevice", () => {
  it("lists everything still queued for the device, in sequence order", () => {
    const queue = [
      queued(2, { client_mutation_id: "a-2" }),
      queued(1, { client_mutation_id: "b-1", device_id: "device-B" }),
      queued(1, { client_mutation_id: "a-1" }),
    ];
    expect(pendingForDevice(queue, "device-A").map((m) => m.client_mutation_id)).toEqual(["a-1", "a-2"]);
  });
});
