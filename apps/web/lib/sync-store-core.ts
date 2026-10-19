/**
 * The offline sync mutation store's pure core (F6-02, ADR 0035 D2/D3).
 *
 * Every offline mutation carries a client mutation ID (idempotency) and a per-device sequence
 * (flush order). The queue is bounded with an honest visible drop count, a mutation is removed
 * only on its confirmed outcome, and the same ID never enqueues twice. The IndexedDB wrapper
 * (`sync-store.ts`) stays thin; the rules live here where vitest reviews them.
 */

export type SyncMutationKind = "reading-event" | "position";

export interface QueuedMutation {
  client_mutation_id: string;
  device_id: string;
  sequence: number;
  kind: SyncMutationKind;
  payload: Record<string, unknown>;
  created_at: string;
}

/** Matches the in-memory recorder's bound (MAX_BUFFERED_EVENTS, lib/reading.ts). */
export const MAX_SYNC_MUTATIONS = 5_000;

export type EnqueuedMutation = Omit<QueuedMutation, "sequence">;

export function nextSequenceFor(queue: QueuedMutation[], deviceId: string): number {
  let max = 0;
  for (const mutation of queue) {
    if (mutation.device_id === deviceId && mutation.sequence > max) {
      max = mutation.sequence;
    }
  }
  return max + 1;
}

export function enqueueMutation(
  queue: QueuedMutation[],
  enqueued: EnqueuedMutation,
): { queue: QueuedMutation[]; mutation: QueuedMutation; dropped: number } {
  const existing = queue.find((m) => m.client_mutation_id === enqueued.client_mutation_id);
  if (existing !== undefined) {
    // Idempotent by client mutation ID: the same mutation never queues twice (S2).
    return { queue, mutation: existing, dropped: 0 };
  }
  const mutation: QueuedMutation = { ...enqueued, sequence: nextSequenceFor(queue, enqueued.device_id) };
  let next = [...queue, mutation];
  let dropped = 0;
  while (next.length > MAX_SYNC_MUTATIONS) {
    // Bounded by design: drop the oldest (by creation) and report the drop (ADR 0035 D2).
    let oldestIndex = 0;
    for (let i = 1; i < next.length; i += 1) {
      if (next[i].created_at < next[oldestIndex].created_at) {
        oldestIndex = i;
      }
    }
    next = next.filter((_, i) => i !== oldestIndex);
    dropped += 1;
  }
  return { queue: next, mutation, dropped };
}

export function confirmMutation(
  queue: QueuedMutation[],
  clientMutationId: string,
): { queue: QueuedMutation[]; removed: boolean } {
  const filtered = queue.filter((m) => m.client_mutation_id !== clientMutationId);
  return { queue: filtered, removed: filtered.length !== queue.length };
}

export function pendingForDevice(queue: QueuedMutation[], deviceId: string): QueuedMutation[] {
  return queue
    .filter((m) => m.device_id === deviceId)
    .sort((a, b) => a.sequence - b.sequence);
}

export function flushBatchForDevice(
  queue: QueuedMutation[],
  deviceId: string,
  batchSize: number,
): QueuedMutation[] {
  return pendingForDevice(queue, deviceId).slice(0, Math.max(0, batchSize));
}
