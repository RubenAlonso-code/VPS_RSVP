/**
 * The offline sync mutation store's IndexedDB wrapper (F6-02, ADR 0035 D2/D3).
 *
 * Deliberately thin, like `offline-store.ts`: every decision (idempotency, sequencing, bounds)
 * lives in `sync-store-core.ts`, which vitest reviews. This module only wires those decisions to
 * the real IndexedDB, so a reload or a service-worker update finds the queue exactly as the page
 * left it. The queue lives in its own database, separate from the F6-01 read-payload store.
 */
import {
  confirmMutation,
  enqueueMutation,
  type EnqueuedMutation,
  type QueuedMutation,
} from "./sync-store-core";

export const SYNC_DB_NAME = "rsvp-offline-sync";
export const SYNC_DB_VERSION = 1;
export const MUTATIONS_STORE = "mutations";

function openDatabase(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(SYNC_DB_NAME, SYNC_DB_VERSION);
    request.onupgradeneeded = () => {
      const db = request.result;
      if (!db.objectStoreNames.contains(MUTATIONS_STORE)) {
        db.createObjectStore(MUTATIONS_STORE, { keyPath: "client_mutation_id" });
      }
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error ?? new Error("indexedDB unavailable"));
  });
}

async function withStore<T>(
  mode: IDBTransactionMode,
  run: (store: IDBObjectStore) => IDBRequest<T>,
): Promise<T> {
  const db = await openDatabase();
  try {
    return await new Promise<T>((resolve, reject) => {
      const transaction = db.transaction(MUTATIONS_STORE, mode);
      const request = run(transaction.objectStore(MUTATIONS_STORE));
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error ?? new Error("indexedDB request failed"));
    });
  } finally {
    db.close();
  }
}

export async function listSyncMutations(): Promise<QueuedMutation[]> {
  const rows = await withStore("readonly", (store) => store.getAll() as IDBRequest<QueuedMutation[]>);
  return rows ?? [];
}

export async function enqueueSyncMutation(
  enqueued: EnqueuedMutation,
): Promise<{ mutation: QueuedMutation; dropped: number }> {
  const db = await openDatabase();
  try {
    return await new Promise<{ mutation: QueuedMutation; dropped: number }>((resolve, reject) => {
      const transaction = db.transaction(MUTATIONS_STORE, "readwrite");
      const store = transaction.objectStore(MUTATIONS_STORE);
      const getAll = store.getAll();
      let outcome: { mutation: QueuedMutation; dropped: number } | null = null;
      getAll.onsuccess = () => {
        // One read-modify-write transaction (S1): the read, the bound's drop-rewrite and the
        // write can no longer interleave with a concurrent enqueue, so a drop-rewrite can
        // never erase one and the MAX bound can never be silently exceeded.
        const current = getAll.result ?? [];
        const result = enqueueMutation(current, enqueued);
        if (current.length === result.queue.length && result.dropped === 0) {
          // Idempotent: the ID was already queued; nothing to write.
          outcome = { mutation: result.mutation, dropped: 0 };
          return;
        }
        if (result.dropped > 0) {
          // The bound dropped the oldest: rewrite the surviving queue in this same transaction.
          store.clear();
          for (const mutation of result.queue) {
            store.put(mutation);
          }
        } else {
          store.put(result.mutation);
        }
        outcome = { mutation: result.mutation, dropped: result.dropped };
      };
      transaction.oncomplete = () => {
        if (outcome) {
          resolve(outcome);
        } else {
          reject(new Error("indexedDB transaction completed without a result"));
        }
      };
      transaction.onerror = () => reject(transaction.error ?? new Error("indexedDB write failed"));
      transaction.onabort = () => reject(transaction.error ?? new Error("indexedDB write aborted"));
    });
  } finally {
    db.close();
  }
}

/**
 * Durable capture of a retryably-failed event batch (ADR 0035 D2, S8): the events are enqueued
 * in order and one rejection never abandons the rest — each failure is counted and the remaining
 * events still captured, because the server dedups on client IDs, so a partially-captured batch
 * is safe to retry later.
 */
export async function enqueueSyncEvents(
  entries: EnqueuedMutation[],
  enqueue: (entry: EnqueuedMutation) => Promise<unknown> = enqueueSyncMutation,
): Promise<{ captured: number; failed: number }> {
  let captured = 0;
  let failed = 0;
  for (const candidate of entries) {
    try {
      await enqueue(candidate);
      captured += 1;
    } catch {
      failed += 1;
    }
  }
  return { captured, failed };
}

/**
 * Discard and confirm remove the same row locally (ADR 0035): the loop confirms a mutation the
 * server accepted; the user discards one that keeps failing. The alias states the caller's
 * intent (S5) instead of both call sites reading as "confirm".
 */
export async function removeSyncMutation(clientMutationId: string): Promise<boolean> {
  const db = await openDatabase();
  try {
    return await new Promise<boolean>((resolve, reject) => {
      const transaction = db.transaction(MUTATIONS_STORE, "readwrite");
      const store = transaction.objectStore(MUTATIONS_STORE);
      const getAll = store.getAll();
      let removed = false;
      getAll.onsuccess = () => {
        // Decide and delete inside one transaction (S3/S9): the removal can no longer race a
        // concurrent enqueue between its read and its delete.
        const result = confirmMutation(getAll.result ?? [], clientMutationId);
        removed = result.removed;
        if (removed) {
          store.delete(clientMutationId);
        }
      };
      transaction.oncomplete = () => resolve(removed);
      transaction.onerror = () => reject(transaction.error ?? new Error("indexedDB write failed"));
      transaction.onabort = () => reject(transaction.error ?? new Error("indexedDB write aborted"));
    });
  } finally {
    db.close();
  }
}

/** The loop-side name for the same removal, used after a successful send. */
export async function confirmSyncMutation(clientMutationId: string): Promise<boolean> {
  return removeSyncMutation(clientMutationId);
}

/** The logout wipe (F6-01 D6) clears the queue too: local state leaves with the session. */
export async function wipeSyncStore(): Promise<void> {
  const request = indexedDB.deleteDatabase(SYNC_DB_NAME);
  return new Promise((resolve, reject) => {
    request.onsuccess = () => resolve();
    request.onerror = () => reject(request.error ?? new Error("indexedDB deletion failed"));
    request.onblocked = () => resolve(); // other tabs closing it: the next wipe succeeds
  });
}
