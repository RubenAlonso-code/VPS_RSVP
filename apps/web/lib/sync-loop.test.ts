/**
 * Decision tests for the sync loop controller (F6-02, ADR 0035 D3/D6, S1/S4).
 *
 * The loop owns the visible sync state: it loads the durable queue, drains on start, on
 * reconnect (the browser's `online` event) and on an interval, and reports pending/syncing/
 * failed state for SyncStatus. A failed mutation stays visible until the user explicitly
 * discards it. Dependencies are injected, so no test touches real IndexedDB or the network.
 */
import { describe, expect, it, vi } from "vitest";

import { SyncLoop, type SyncLoopDeps } from "./sync-loop";
import type { SyncSendOutcome } from "./sync-worker";
import type { QueuedMutation } from "./sync-store-core";

function queued(clientMutationId: string, deviceId = "device-A"): QueuedMutation {
  return {
    client_mutation_id: clientMutationId,
    device_id: deviceId,
    sequence: 1,
    kind: "reading-event",
    payload: { event_type: "position_report" },
    created_at: "2026-10-19T10:00:00Z",
  };
}

function deps(overrides: Partial<SyncLoopDeps> = {}): SyncLoopDeps {
  return {
    deviceId: "device-A",
    loadQueue: vi.fn(async () => []),
    send: vi.fn(async (): Promise<SyncSendOutcome> => ({ ok: true })),
    confirm: vi.fn(async () => {}),
    discard: vi.fn(async () => {}),
    listenOnline: vi.fn((_fn: () => void) => () => {}),
    scheduleInterval: vi.fn((_fn: () => void, _ms: number) => () => {}),
    onStateChange: vi.fn(),
    ...overrides,
  };
}

async function flushMicrotasks(times = 24): Promise<void> {
  // The drain chain is several awaits deep (load → send → confirm → emit); 24 resolved-promise
  // rounds settle it deterministically — this test file uses no timers, only microtasks.
  for (let i = 0; i < times; i += 1) {
    await Promise.resolve();
  }
}

describe("SyncLoop", () => {
  it("start loads the queue, reports pending, and drains it", async () => {
    const onStateChange = vi.fn();
    const send = vi.fn(async (): Promise<SyncSendOutcome> => ({ ok: true }));
    const loop = new SyncLoop(deps({ loadQueue: vi.fn(async () => [queued("mut-1")]), send, onStateChange }));
    loop.start();
    await flushMicrotasks();
    expect(send).toHaveBeenCalled();
    expect(onStateChange).toHaveBeenCalledWith(
      expect.objectContaining({ pending: 0, syncing: false, failures: [] }),
    );
    expect(onStateChange).toHaveBeenCalledWith(expect.objectContaining({ pending: 1 }));
  });

  it("the browser's online event triggers a drain (reconnect story)", async () => {
    let online: (() => void) | null = null;
    const listenOnline = vi.fn((fn: () => void) => {
      online = fn;
      return () => {};
    });
    // The offline drain fails once; the reconnect drain retries the still-queued mutation.
    let attempts = 0;
    const send = vi.fn(async (): Promise<SyncSendOutcome> => {
      attempts += 1;
      return attempts === 1 ? { ok: false, reason: "sin conexión" } : { ok: true };
    });
    const loop = new SyncLoop(deps({ loadQueue: vi.fn(async () => [queued("mut-1")]), send, listenOnline }));
    loop.start();
    await flushMicrotasks();
    expect(send).toHaveBeenCalledTimes(1);
    online!();
    await flushMicrotasks();
    expect(send).toHaveBeenCalledTimes(2);
  });

  it("a failed mutation stays in the state with its reason until explicitly discarded", async () => {
    const send = vi.fn(async (): Promise<SyncSendOutcome> => ({ ok: false, reason: "503 del servidor" }));
    const onStateChange = vi.fn();
    const loop = new SyncLoop(
      deps({ loadQueue: vi.fn(async () => [queued("mut-1")]), send, onStateChange }),
    );
    loop.start();
    await flushMicrotasks();
    const lastState = onStateChange.mock.calls.at(-1)![0];
    expect(lastState.failures).toEqual([{ client_mutation_id: "mut-1", reason: "503 del servidor" }]);
    expect(lastState.pending).toBe(1);

    await loop.discard("mut-1");
    await flushMicrotasks();
    const finalState = onStateChange.mock.calls.at(-1)![0];
    expect(finalState.failures).toEqual([]);
    expect(finalState.pending).toBe(0);
  });

  it("discarding calls the store's discard, never a silent local drop", async () => {
    const discard = vi.fn(async () => {});
    const loop = new SyncLoop(deps({ discard }));
    await loop.discard("mut-1");
    expect(discard).toHaveBeenCalledWith("mut-1");
  });

  it("does not run two drains at once", async () => {
    let releaseSend: (() => void) | null = null;
    const send = vi.fn(
      () =>
        new Promise<{ ok: true }>((resolve) => {
          releaseSend = () => resolve({ ok: true });
        }),
    );
    const loop = new SyncLoop(deps({ loadQueue: vi.fn(async () => [queued("mut-1")]), send }));
    loop.start();
    await flushMicrotasks(2);
    loop.triggerDrain(); // ignored while the first drain is running
    expect(send).toHaveBeenCalledTimes(1);
    releaseSend!();
    await flushMicrotasks();
  });

  it("stop unsubscribes the online listener and the interval", async () => {
    const unsubscribeOnline = vi.fn();
    const listenOnline = vi.fn(() => unsubscribeOnline);
    const cancelInterval = vi.fn();
    const scheduleInterval = vi.fn(() => cancelInterval);
    const loop = new SyncLoop(deps({ listenOnline, scheduleInterval }));
    loop.start();
    loop.stop();
    expect(unsubscribeOnline).toHaveBeenCalled();
    expect(cancelInterval).toHaveBeenCalled();
  });

  it("a rejecting confirm never wedges the loop: syncing resets (S7)", async () => {
    // A storage failure between drain and confirm must not leave `syncing` stuck true — the
    // queue is durable and the next trigger retries, so the loop must always settle.
    const onStateChange = vi.fn();
    const loop = new SyncLoop(
      deps({
        loadQueue: vi.fn(async () => [queued("mut-1")]),
        send: vi.fn(async () => ({ ok: true }) as SyncSendOutcome),
        confirm: vi.fn(async () => {
          throw new Error("indexedDB write failed");
        }),
        onStateChange,
      }),
    );
    loop.start();
    await flushMicrotasks();
    const finalState = onStateChange.mock.calls.at(-1)![0];
    expect(finalState.syncing).toBe(false);
  });
});
