/**
 * Decision tests for the sync worker's drain core (F6-02, ADR 0035 D3/D6).
 *
 * The drain flushes one device's queue in strict per-device sequence order, one batch at a
 * time, against the F3-04 endpoints (idempotent by client IDs, so a replay never duplicates).
 * A confirmed mutation leaves the queue; the first failure stops that device's drain and stays
 * queued with its reason — visible, retried on the next drain, never silently dropped.
 */
import { describe, expect, it } from "vitest";

import { drainDeviceQueue, sendMutation, type SyncSender } from "./sync-worker";
import type { QueuedMutation } from "./sync-store-core";

function queued(
  clientMutationId: string,
  sequence: number,
  deviceId = "device-A",
): QueuedMutation {
  return {
    client_mutation_id: clientMutationId,
    device_id: deviceId,
    sequence,
    kind: "reading-event",
    payload: { event_type: "position_report" },
    created_at: "2026-10-19T10:00:00Z",
  };
}

const okSender: SyncSender = async () => ({ ok: true });

describe("drainDeviceQueue", () => {
  it("sends nothing for an empty queue", async () => {
    const sent: string[] = [];
    const result = await drainDeviceQueue([], "device-A", async (m) => {
      sent.push(m.client_mutation_id);
      return { ok: true };
    });
    expect(sent).toEqual([]);
    expect(result.confirmedIds).toEqual([]);
    expect(result.failed).toEqual([]);
    expect(result.remaining).toEqual([]);
  });

  it("drains only that device's mutations in strict sequence order", async () => {
    const queue = [
      queued("b-1", 1, "device-B"),
      queued("a-2", 2),
      queued("a-1", 1),
      queued("a-3", 3),
    ];
    const sent: string[] = [];
    const result = await drainDeviceQueue(queue, "device-A", async (m) => {
      sent.push(m.client_mutation_id);
      return { ok: true };
    });
    expect(sent).toEqual(["a-1", "a-2", "a-3"]);
    expect(result.confirmedIds).toEqual(["a-1", "a-2", "a-3"]);
    expect(result.failed).toEqual([]);
    expect(result.remaining.map((m) => m.client_mutation_id)).toEqual(["b-1"]);
  });

  it("respects the batch size: only batchSize mutations leave per drain", async () => {
    const queue = [queued("a-1", 1), queued("a-2", 2), queued("a-3", 3)];
    const sent: string[] = [];
    const result = await drainDeviceQueue(queue, "device-A", async (m) => {
      sent.push(m.client_mutation_id);
      return { ok: true };
    }, { batchSize: 2 });
    expect(sent).toEqual(["a-1", "a-2"]);
    expect(result.remaining.map((m) => m.client_mutation_id)).toEqual(["a-3"]);
  });

  it("stops at the first failure: the failed mutation and the rest stay queued with the reason", async () => {
    const queue = [queued("a-1", 1), queued("a-2", 2), queued("a-3", 3)];
    const sender: SyncSender = async (m) =>
      m.client_mutation_id === "a-2" ? { ok: false, reason: "503 del servidor" } : { ok: true };
    const result = await drainDeviceQueue(queue, "device-A", sender);
    expect(result.confirmedIds).toEqual(["a-1"]);
    expect(result.failed).toEqual([{ client_mutation_id: "a-2", reason: "503 del servidor" }]);
    expect(result.remaining.map((m) => m.client_mutation_id)).toEqual(["a-2", "a-3"]);
  });

  it("a failed mutation is retried on the next drain (server dedup makes replays safe)", async () => {
    const queue = [queued("a-1", 1)];
    let attempts = 0;
    const flaky: SyncSender = async () => {
      attempts += 1;
      return attempts === 1 ? { ok: false, reason: "sin conexión" } : { ok: true };
    };
    const first = await drainDeviceQueue(queue, "device-A", flaky);
    expect(first.failed).toHaveLength(1);
    const second = await drainDeviceQueue(first.remaining, "device-A", flaky);
    expect(second.confirmedIds).toEqual(["a-1"]);
    expect(second.remaining).toEqual([]);
  });

  it("an ok-only drain leaves nothing behind", async () => {
    const queue = [queued("a-1", 1), queued("b-1", 1, "device-B")];
    const result = await drainDeviceQueue(queue, "device-A", okSender);
    expect(result.remaining.map((m) => m.client_mutation_id)).toEqual(["b-1"]);
  });

  it("a rejecting send is contained as a failed outcome, keeping strict order (S7/S10)", async () => {
    // fetch rejects (TypeError) on network failure — the normal offline case. The drain must
    // degrade that to a failed outcome exactly like a non-ok response, never throw.
    const queue = [queued("a-1", 1), queued("a-2", 2), queued("a-3", 3)];
    const result = await drainDeviceQueue(queue, "device-A", async () => {
      throw new TypeError("fetch failed");
    });
    expect(result.confirmedIds).toEqual([]);
    expect(result.failed).toEqual([{ client_mutation_id: "a-1", reason: "send failed (fetch failed)" }]);
    expect(result.remaining.map((m) => m.client_mutation_id)).toEqual(["a-1", "a-2", "a-3"]);
  });
});

function eventMutation(clientMutationId: string): QueuedMutation {
  return {
    ...queued(clientMutationId, 1),
    payload: { document_id: "doc-1", session_id: "s-1", event: { event_type: "position_report" } },
  };
}

function positionMutation(clientMutationId: string): QueuedMutation {
  return {
    ...queued(clientMutationId, 1),
    kind: "position",
    payload: { document_id: "doc-1", position: { index: 3 } },
  };
}

function stubFetch(status = 200): { fetch: typeof fetch; calls: { url: string; init: RequestInit }[] } {
  const calls: { url: string; init: RequestInit }[] = [];
  const fake = (async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({ url: String(input), init: init ?? {} });
    return { ok: status < 400, status } as Response;
  }) as typeof fetch;
  return { fetch: fake, calls };
}

describe("sendMutation (S2/S6)", () => {
  it("the events POST carries the CSRF header from the cookie jar", async () => {
    document.cookie = "rsvp_csrf=loop-token; path=/";
    const { fetch, calls } = stubFetch();
    const outcome = await sendMutation(eventMutation("m-1"), fetch);
    expect(outcome).toEqual({ ok: true });
    expect(calls[0].init.method).toBe("POST");
    expect((calls[0].init.headers as Record<string, string>)["X-CSRF-Token"]).toBe("loop-token");
  });

  it("the position PUT carries the CSRF header too", async () => {
    document.cookie = "rsvp_csrf=loop-token; path=/";
    const { fetch, calls } = stubFetch();
    const outcome = await sendMutation(positionMutation("m-1"), fetch);
    expect(outcome).toEqual({ ok: true });
    expect(calls[0].init.method).toBe("PUT");
    expect((calls[0].init.headers as Record<string, string>)["X-CSRF-Token"]).toBe("loop-token");
  });

  it("a malformed event payload is refused without touching the network", async () => {
    const { fetch, calls } = stubFetch();
    const corrupted = { ...eventMutation("m-2"), payload: { broken: true } };
    const outcome = await sendMutation(corrupted, fetch);
    expect(outcome.ok).toBe(false);
    expect(calls).toHaveLength(0);
  });

  it("a malformed position payload is refused without touching the network", async () => {
    const { fetch, calls } = stubFetch();
    const corrupted = { ...positionMutation("m-3"), payload: { broken: true } };
    const outcome = await sendMutation(corrupted, fetch);
    expect(outcome.ok).toBe(false);
    expect(calls).toHaveLength(0);
  });
});
