/**
 * The offline store's IndexedDB wrapper (F6-01, ADR 0034 D3/D4/D6).
 *
 * Deliberately thin: every decision (payload shape, keying, quota refusal) lives in
 * `offline-store-core.ts`, which vitest reviews. This module only wires those decisions to the
 * real IndexedDB and storage-estimate APIs, so the live smoke exercises the wiring while the
 * tests pin the rules.
 */
import {
  DOCUMENTS_STORE,
  OFFLINE_DB_NAME,
  OFFLINE_DB_VERSION,
  OfflinePayloadError,
  OfflinePayload,
  makeDocumentKey,
  payloadBytes,
  quotaDecision,
  validatePayload,
} from "./offline-store-core";
import { isOwnedCacheName } from "@/public/sw/sw-core.mjs";

/** A download refused for a full device is a typed outcome, not a silent failure (D4). */
export class QuotaExceededError extends Error {
  constructor() {
    super("no hay espacio suficiente en el dispositivo para esta descarga");
    this.name = "QuotaExceededError";
  }
}

function openDatabase(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(OFFLINE_DB_NAME, OFFLINE_DB_VERSION);
    request.onupgradeneeded = () => {
      const db = request.result;
      if (!db.objectStoreNames.contains(DOCUMENTS_STORE)) {
        db.createObjectStore(DOCUMENTS_STORE);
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
      const transaction = db.transaction(DOCUMENTS_STORE, mode);
      const request = run(transaction.objectStore(DOCUMENTS_STORE));
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error ?? new Error("indexedDB request failed"));
    });
  } finally {
    db.close();
  }
}

/** All downloaded document ids, for the library's offline-state marks. */
export async function listDownloadedIds(): Promise<string[]> {
  if (typeof indexedDB === "undefined") return [];
  const keys = await withStore<IDBValidKey[]>("readonly", (store) => store.getAllKeys());
  return keys.map((key) => String(key));
}

/** One downloaded payload, or null when the document is not on this device. */
export async function getDownloadedDocument(documentId: string): Promise<OfflinePayload | null> {
  if (typeof indexedDB === "undefined") return null;
  const raw = await withStore<unknown>("readonly", (store) => store.get(makeDocumentKey(documentId)));
  return raw === undefined ? null : validatePayload(raw);
}

/**
 * Store one download atomically (D3/D4): the payload is validated, the device budget is checked
 * first, and a refusal leaves no partial entry behind — the write happens only after both gates.
 */
export async function saveDownloadedDocument(payload: OfflinePayload): Promise<void> {
  const validated = validatePayload(payload);
  if (typeof navigator !== "undefined" && navigator.storage?.estimate) {
    const estimate = await navigator.storage.estimate();
    const decision = quotaDecision(
      { usage: estimate.usage ?? 0, quota: estimate.quota ?? 0 },
      payloadBytes(validated),
    );
    if (decision === "insufficient") {
      throw new QuotaExceededError();
    }
  }
  await withStore("readwrite", (store) => store.put(validated, makeDocumentKey(validated.document_id)));
}

export async function deleteDownloadedDocument(documentId: string): Promise<void> {
  if (typeof indexedDB === "undefined") return;
  await withStore("readwrite", (store) => store.delete(makeDocumentKey(documentId)));
}

/**
 * Wipe every offline download (D6, logout cleanup): deleting the whole database is the honest
 * sweep — a re-download recreates it with the current schema version.
 */
export async function wipeOfflineStore(): Promise<void> {
  if (typeof indexedDB === "undefined") return;
  await new Promise<void>((resolve, reject) => {
    const request = indexedDB.deleteDatabase(OFFLINE_DB_NAME);
    request.onsuccess = () => resolve();
    request.onerror = () => reject(request.error ?? new Error("indexedDB deletion failed"));
    request.onblocked = () => resolve(); // other tabs closing it: the next wipe succeeds
  });
}

/** Owned SW caches only (cleanup round 3, P1 item 3): foreign caches are not ours to manage. */
export async function wipeServiceWorkerCaches(): Promise<void> {
  if (typeof caches === "undefined") return;
  const names = await caches.keys();
  await Promise.all(names.filter(isOwnedCacheName).map((name) => caches.delete(name)));
}

export { OfflinePayloadError };
