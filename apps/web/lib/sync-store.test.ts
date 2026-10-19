/**
 * Decision tests for the IndexedDB wrapper's transaction shapes (F6-02 advisories S1/S3/S9).
 *
 * The wrapper's decisions live in sync-store-core (tested there); these tests pin the wrapper's
 * own guarantees against a real IndexedDB implementation (fake-indexeddb): an enqueue is one
 * read-modify-write transaction, so a concurrent enqueue can never be erased by the bound's
 * drop-rewrite, and a removal decides and deletes in the same transaction. Each test starts
 * from a wiped database.
 */
import "fake-indexeddb/auto";

import { beforeEach, describe, expect, it } from "vitest";

import { MAX_SYNC_MUTATIONS } from "./sync-store-core";
import type { EnqueuedMutation, QueuedMutation } from "./sync-store-core";
import {
  MUTATIONS_STORE,
  SYNC_DB_NAME,
  SYNC_DB_VERSION,
  enqueueSyncEvents,
  enqueueSyncMutation,
  listSyncMutations,
  removeSyncMutation,
  wipeSyncStore,
} from "./sync-store";

function entry(clientMutationId: string, createdAt: string): EnqueuedMutation {
  return {
    client_mutation_id: clientMutationId,
    device_id: "device-A",
    kind: "position",
    payload: { document_id: "doc-1", position: { index: 1 } },
    created_at: createdAt,
  };
}

function queuedRow(clientMutationId: string): QueuedMutation {
  return { ...entry(clientMutationId, "2026-10-19T09:00:00Z"), sequence: 0 };
}

/** Seed many rows in one bulk transaction: the public enqueue is deliberately one-IO-per-call. */
async function seedRows(rows: QueuedMutation[]): Promise<void> {
  const db = await new Promise<IDBDatabase>((resolve, reject) => {
    const request = indexedDB.open(SYNC_DB_NAME, SYNC_DB_VERSION);
    request.onupgradeneeded = () => {
      if (!request.result.objectStoreNames.contains(MUTATIONS_STORE)) {
        request.result.createObjectStore(MUTATIONS_STORE, { keyPath: "client_mutation_id" });
      }
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error ?? new Error("indexedDB unavailable"));
  });
  try {
    await new Promise<void>((resolve, reject) => {
      const transaction = db.transaction(MUTATIONS_STORE, "readwrite");
      const store = transaction.objectStore(MUTATIONS_STORE);
      for (const row of rows) {
        store.put(row);
      }
      transaction.oncomplete = () => resolve();
      transaction.onerror = () => reject(transaction.error ?? new Error("indexedDB write failed"));
      transaction.onabort = () => reject(transaction.error ?? new Error("indexedDB write aborted"));
    });
  } finally {
    db.close();
  }
}

beforeEach(async () => {
  await wipeSyncStore();
});

describe("enqueueSyncMutation transaction shape (S1)", () => {
  it("a drop-rewrite cannot erase a concurrent enqueue", async () => {
    await seedRows(
      Array.from({ length: MAX_SYNC_MUTATIONS - 1 }, (_, i) => queuedRow(`seed-${i}`)),
    );
    // Both enqueues start in the same tick: their reads interleave with their writes. The old
    // two-transaction shape let the second's clear+rewrite erase the first's put.
    const first = enqueueSyncMutation(entry("new-x", "2026-10-19T10:00:00Z"));
    const second = enqueueSyncMutation(entry("new-y", "2026-10-19T10:00:01Z"));
    await Promise.all([first, second]);
    const ids = (await listSyncMutations()).map((m) => m.client_mutation_id);
    expect(ids).toContain("new-x");
    expect(ids).toContain("new-y");
    expect(ids).toHaveLength(MAX_SYNC_MUTATIONS);
  });

  it("enqueuing the same mutation twice is idempotent and drops nothing", async () => {
    const first = await enqueueSyncMutation(entry("same-1", "2026-10-19T10:00:00Z"));
    const second = await enqueueSyncMutation(entry("same-1", "2026-10-19T10:00:00Z"));
    expect(first.dropped).toBe(0);
    expect(second.dropped).toBe(0);
    expect(await listSyncMutations()).toHaveLength(1);
  });
});

describe("removeSyncMutation transaction shape (S3/S9)", () => {
  it("removes exactly once: true, then an honest false", async () => {
    await enqueueSyncMutation(entry("gone-1", "2026-10-19T10:00:00Z"));
    expect(await removeSyncMutation("gone-1")).toBe(true);
    expect(await removeSyncMutation("gone-1")).toBe(false);
    expect(await listSyncMutations()).toHaveLength(0);
  });
});

describe("enqueueSyncEvents (S8)", () => {
  it("one rejection never abandons the rest of the batch", async () => {
    // The recorder's durable capture must not lose events after the first storage failure: the
    // server dedups on client IDs, so capturing the rest of a partially-failed batch is safe.
    const attempted: string[] = [];
    const outcome = await enqueueSyncEvents(
      [
        entry("e-1", "2026-10-19T10:00:00Z"),
        entry("e-2", "2026-10-19T10:00:01Z"),
        entry("e-3", "2026-10-19T10:00:02Z"),
      ],
      async (candidate) => {
        attempted.push(candidate.client_mutation_id);
        if (candidate.client_mutation_id === "e-2") {
          throw new Error("indexedDB write failed");
        }
      },
    );
    expect(attempted).toEqual(["e-1", "e-2", "e-3"]);
    expect(outcome).toEqual({ captured: 2, failed: 1 });
  });
});
