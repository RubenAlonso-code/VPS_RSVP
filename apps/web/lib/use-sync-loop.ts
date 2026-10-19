"use client";

/**
 * The React wiring for the sync loop (F6-02, ADR 0035 D6).
 *
 * Owns the SyncLoop instance, maps mutation kinds to the F3-04 endpoints, and exposes the
 * visible sync state for SyncStatus. The rules live in sync-loop.ts (tested); this module only
 * wires them to React and the network — each endpoint keeps its F3-04 call shape exactly.
 */
import { useEffect, useState } from "react";

import { ensureDeviceId } from "./device";
import { csrfWriteHeaders } from "./config";
import { SyncLoop, type SyncLoopState } from "./sync-loop";
import { confirmSyncMutation, listSyncMutations } from "./sync-store";
import type { QueuedMutation } from "./sync-store-core";
import type { SyncSendOutcome } from "./sync-worker";

async function sendMutation(mutation: QueuedMutation): Promise<SyncSendOutcome> {
  if (mutation.kind === "reading-event") {
    const payload = mutation.payload as {
      document_id: string;
      session_id: string;
      event: Record<string, unknown>;
    };
    const response = await fetch(`/api/v1/documents/${encodeURIComponent(payload.document_id)}/reading/events`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "include",
      body: JSON.stringify({
        session_id: payload.session_id,
        device_id: mutation.device_id,
        events: [payload.event],
      }),
    });
    return response.ok ? { ok: true } : { ok: false, reason: `events POST failed (${response.status})` };
  }
  const payload = mutation.payload as { document_id: string; position: Record<string, unknown> };
  const response = await fetch(`/api/v1/documents/${encodeURIComponent(payload.document_id)}/reading/position`, {
    method: "PUT",
    headers: csrfWriteHeaders({ "Content-Type": "application/json" }),
    credentials: "include",
    body: JSON.stringify(payload.position),
  });
  return response.ok ? { ok: true } : { ok: false, reason: `position PUT failed (${response.status})` };
}

export function useSyncLoop(): SyncLoopState & { discard: (clientMutationId: string) => void } {
  const [state, setState] = useState<SyncLoopState>({ pending: 0, syncing: false, failures: [] });
  const [loop, setLoop] = useState<SyncLoop | null>(null);

  useEffect(() => {
    const syncLoop = new SyncLoop({
      deviceId: ensureDeviceId(),
      loadQueue: listSyncMutations,
      send: sendMutation,
      confirm: async (clientMutationId) => {
        await confirmSyncMutation(clientMutationId);
      },
      discard: async (clientMutationId) => {
        await confirmSyncMutation(clientMutationId);
      },
      listenOnline: (fn) => {
        window.addEventListener("online", fn);
        return () => window.removeEventListener("online", fn);
      },
      scheduleInterval: (fn, ms) => {
        const timer = setInterval(fn, ms);
        return () => clearInterval(timer);
      },
      onStateChange: setState,
    });
    syncLoop.start();
    setLoop(syncLoop);
    return () => syncLoop.stop();
  }, []);

  return {
    ...state,
    discard: (clientMutationId: string) => {
      void loop?.discard(clientMutationId).catch(() => undefined);
    },
  };
}
