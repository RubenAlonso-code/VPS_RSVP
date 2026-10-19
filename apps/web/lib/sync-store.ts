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

async function runInTransaction(
  mode: IDBTransactionMode,
  run: (store: IDBObjectStore) => void,
): Promise<void> {
  const db = await openDatabase();
  try {
    await new Promise<void>((resolve, reject) => {
      const transaction = db.transaction(MUTATIONS_STORE, mode);
      run(transaction.objectStore(MUTATIONS_STORE));
      transaction.oncomplete = () => resolve();
      transaction.onerror = () => reject(transaction.error ?? new Error("indexedDB write failed"));
      transaction.onabort = () => reject(transaction.error ?? new Error("indexedDB write aborted"));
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
  const queue = await listSyncMutations();
  const result = enqueueMutation(queue, enqueued);
  if (queue.length === result.queue.length && result.dropped === 0) {
    // Idempotent: the ID was already queued; nothing to write.
    return { mutation: result.mutation, dropped: 0 };
  }
  await runInTransaction("readwrite", (store) => {
    if (result.dropped > 0) {
      // The bound dropped the oldest: rewrite the surviving queue in one transaction.
      store.clear();
      for (const mutation of result.queue) {
        store.put(mutation);
      }
      return;
    }
    store.put(result.mutation);
  });
  return { mutation: result.mutation, dropped: result.dropped };
}

/**
 * Discard and confirm remove the same row locally (ADR 0035): the loop confirms a mutation the
 * server accepted; the user discards one that keeps failing. The alias states the caller's
 * intent (S5) instead of both call sites reading as "confirm".
 */
export async function removeSyncMutation(clientMutationId: string): Promise<boolean> {
  const { removed } = confirmMutation(await listSyncMutations(), clientMutationId);
  if (!removed) return false;
  await runInTransaction("readwrite", (store) => {
    store.delete(clientMutationId);
  });
  return true;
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
