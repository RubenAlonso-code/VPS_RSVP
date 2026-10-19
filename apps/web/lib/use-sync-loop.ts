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
import { SyncLoop, type SyncLoopState } from "./sync-loop";
import { confirmSyncMutation, listSyncMutations, removeSyncMutation } from "./sync-store";
import { sendMutation } from "./sync-worker";
import type { QueuedMutation } from "./sync-store-core";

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
        await removeSyncMutation(clientMutationId);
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
