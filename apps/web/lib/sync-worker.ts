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
import { csrfWriteHeaders } from "./config";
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
    let outcome: SyncSendOutcome;
    try {
      outcome = await send(mutation);
    } catch (error) {
      // fetch rejects (TypeError) on network failure — the normal offline case (S7/S10). That
      // degrades to the same failed outcome as a non-ok response; it must never escape, or the
      // loop wedges with `syncing` stuck on.
      outcome = {
        ok: false,
        reason: `send failed (${error instanceof Error ? error.message : String(error)})`,
      };
    }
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

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

/**
 * The F3-04 endpoint mapping for queued mutations (moved here from use-sync-loop so it can be
 * decision-tested): reading-event batches POST to the events endpoint, position mutations PUT
 * to the position endpoint. Cookie-authenticated writes echo the CSRF token (S6) — the
 * backend's `WriterDep` refuses them with 403 otherwise — and a malformed stored payload
 * degrades to a failed outcome instead of touching the network with a garbage URL (S2).
 */
export async function sendMutation(
  mutation: QueuedMutation,
  fetchImpl: typeof fetch = globalThis.fetch,
): Promise<SyncSendOutcome> {
  const payload = mutation.payload;
  if (mutation.kind === "reading-event") {
    const documentId = payload.document_id;
    const sessionId = payload.session_id;
    if (
      typeof documentId !== "string" ||
      documentId === "" ||
      typeof sessionId !== "string" ||
      sessionId === "" ||
      !isRecord(payload.event)
    ) {
      return { ok: false, reason: "malformed reading-event payload" };
    }
    const response = await fetchImpl(
      `/api/v1/documents/${encodeURIComponent(documentId)}/reading/events`,
      {
        method: "POST",
        headers: csrfWriteHeaders({ "Content-Type": "application/json" }),
        credentials: "include",
        body: JSON.stringify({
          session_id: sessionId,
          device_id: mutation.device_id,
          events: [payload.event],
        }),
      },
    );
    return response.ok ? { ok: true } : { ok: false, reason: `events POST failed (${response.status})` };
  }
  const documentId = payload.document_id;
  if (typeof documentId !== "string" || documentId === "" || !isRecord(payload.position)) {
    return { ok: false, reason: "malformed position payload" };
  }
  const response = await fetchImpl(
    `/api/v1/documents/${encodeURIComponent(documentId)}/reading/position`,
    {
      method: "PUT",
      headers: csrfWriteHeaders({ "Content-Type": "application/json" }),
      credentials: "include",
      body: JSON.stringify(payload.position),
    },
  );
  return response.ok ? { ok: true } : { ok: false, reason: `position PUT failed (${response.status})` };
}
