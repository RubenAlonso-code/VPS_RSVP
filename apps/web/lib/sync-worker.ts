/**
 * The sync worker's drain core (F6-02, ADR 0035 D3/D6).
 *
 * The drain flushes one device's queue in strict per-device sequence order, one batch at a
 * time, through an injected sender (the wiring maps mutation kinds to the F3-04 endpoints).
 * The server dedups on client IDs and per-device sequence, so a replay never duplicates events
 * (S2). A confirmed mutation leaves the queue; the first failure stops that device's drain and
 * stays queued with its reason — visible, retried on the next drain, never silently dropped
 * (S4, ADR 0035 D6).
 */
import { flushBatchForDevice, type QueuedMutation } from "./sync-store-core";

export type SyncSendOutcome = { ok: true } | { ok: false; reason: string };

export type SyncSender = (mutation: QueuedMutation) => Promise<SyncSendOutcome>;

export interface DrainResult {
  confirmedIds: string[];
  failed: { client_mutation_id: string; reason: string }[];
  remaining: QueuedMutation[];
}

export interface DrainOptions {
  batchSize?: number;
}

export async function drainDeviceQueue(
  queue: QueuedMutation[],
  deviceId: string,
  send: SyncSender,
  options: DrainOptions = {},
): Promise<DrainResult> {
  const batchSize = options.batchSize ?? 50;
  const batch = flushBatchForDevice(queue, deviceId, batchSize);
  const confirmedIds: string[] = [];
  const failed: { client_mutation_id: string; reason: string }[] = [];
  for (const mutation of batch) {
    const outcome = await send(mutation);
    if (outcome.ok) {
      confirmedIds.push(mutation.client_mutation_id);
      continue;
    }
    // D3: strict sequence order — a failed mutation stops this device's drain; the rest stay
    // queued in order and are retried on the next drain. D6: the reason is kept for the UI.
    failed.push({ client_mutation_id: mutation.client_mutation_id, reason: outcome.reason });
    break;
  }
  const confirmed = new Set(confirmedIds);
  const remaining = queue.filter((m) => !confirmed.has(m.client_mutation_id));
  return { confirmedIds, failed, remaining };
}
