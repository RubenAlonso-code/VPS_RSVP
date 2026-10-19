/**
 * Resilient position persistence (F6-02, ADR 0035 D2, S1/S4).
 *
 * F3-04 persisted the resumable position best-effort: a failed PUT vanished silently. This
 * capture queues the position report durably when the network fails, so the sync loop replays
 * it on reconnect — an offline moment never loses the reading position. The queued payload is
 * enveloped with its document: the drain must know which position endpoint to replay. A queue
 * failure propagates honestly to the caller; it is never swallowed.
 */
import type { EnqueuedMutation } from "./sync-store-core";

export interface PositionBody {
  device_id: string;
  version: number;
  node_stable_id: string;
  token_ordinal: number;
  mode: string;
}

export interface PersistPositionDeps {
  post: (body: PositionBody) => Promise<void>;
  enqueue: (mutation: EnqueuedMutation) => Promise<unknown>;
  newId: () => string;
  now?: () => string;
}

export async function persistPositionResilient(
  input: { documentId: string; body: PositionBody },
  deps: PersistPositionDeps,
): Promise<{ queued: boolean }> {
  try {
    await deps.post(input.body);
    return { queued: false };
  } catch {
    await deps.enqueue({
      client_mutation_id: deps.newId(),
      device_id: input.body.device_id,
      kind: "position",
      // TS cannot prove a plain interface carries the queue payload's index signature.
      payload: { document_id: input.documentId, position: input.body } as unknown as Record<string, unknown>,
      created_at: deps.now?.() ?? new Date().toISOString(),
    });
    return { queued: true };
  }
}
