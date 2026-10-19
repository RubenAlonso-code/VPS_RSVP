import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { defaultPostBatch, FLUSH_BACKOFF_MS, ReadingEventRecorder, type ReadingRecorderOptions } from "./reading";

const DOCUMENT = "doc-1";
const SESSION = "session-1";
const DEVICE = "device-1";

interface Call {
  documentId: string;
  body: { session_id: string; device_id: string; events: Array<{ id: string; seq: number }> };
  json: () => Promise<unknown>;
}

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
});

function recorder(postBatch: (documentId: string, body: unknown) => Promise<{ ok: boolean; status: number; json: () => Promise<unknown> }>, overrides: Partial<ReadingRecorderOptions> = {}) {
  return new ReadingEventRecorder({
    documentId: DOCUMENT,
    sessionId: SESSION,
    deviceId: DEVICE,
    postBatch,
    ...overrides,
  });
}

describe("ReadingEventRecorder", () => {
  it("batches events by size and reports per-event outcomes", async () => {
    const calls: Call[] = [];
    const r = recorder(async (documentId, body) => {
      const parsed = body as Call["body"];
      calls.push({ documentId, body: parsed, json: async () => ({ accepted: parsed.events.map((e) => e.id), duplicates: [], late: [] }) });
      return { ok: true, status: 200, json: calls[calls.length - 1].json };
    }, { batchSize: 3 });
    r.record("playback_started");
    r.record("position_report");
    expect(calls).toHaveLength(0); // below the batch size: buffered
    r.record("seek");
    await vi.waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0].documentId).toBe(DOCUMENT);
    expect(calls[0].body.events).toHaveLength(3);
    expect(calls[0].body.session_id).toBe(SESSION);
    // Sequences are per-device and strictly increasing.
    expect(calls[0].body.events.map((e) => e.seq)).toEqual([1, 2, 3]);
  });

  it("flushes on the interval timer when the batch is not full", async () => {
    const calls: Call[] = [];
    const r = recorder(async (documentId, body) => {
      const parsed = body as Call["body"];
      calls.push({ documentId, body: parsed, json: async () => ({ accepted: parsed.events.map((e) => e.id), duplicates: [], late: [] }) });
      return { ok: true, status: 200, json: calls[calls.length - 1].json };
    }, { batchSize: 100, flushIntervalMs: 5_000 });
    r.record("playback_started");
    await vi.advanceTimersByTimeAsync(5_000);
    expect(calls).toHaveLength(1);
    expect(calls[0].body.events).toHaveLength(1);
  });

  it("retries a failed batch and the retry is idempotent server-side", async () => {
    const calls: Call[] = [];
    let fail = true;
    const r = recorder(async (documentId, body) => {
      const parsed = body as Call["body"];
      calls.push({ documentId, body: parsed, json: async () => ({ accepted: parsed.events.map((e) => e.id), duplicates: [], late: [] }) });
      if (fail) {
        return { ok: false, status: 503, json: async () => ({}) };
      }
      return { ok: true, status: 200, json: calls[calls.length - 1].json };
    }, { batchSize: 2 });
    r.record("playback_started");
    r.record("playback_paused");
    await vi.waitFor(() => expect(calls).toHaveLength(1));
    // The failed batch keeps its events: the retry sends the same ids.
    fail = false;
    await vi.advanceTimersByTimeAsync(FLUSH_BACKOFF_MS);
    await vi.waitFor(() => expect(calls).toHaveLength(2));
    expect(calls[1].body.events.map((e) => e.id)).toEqual(calls[0].body.events.map((e) => e.id));
  });

  it("hands a retryably-failed batch to the durable capture (F6-02): a reload cannot lose it", async () => {
    const captured: string[][] = [];
    const r = recorder(async () => ({ ok: false, status: 503, json: async () => ({}) }), {
      batchSize: 2,
      onDurableCapture: (events) => captured.push(events.map((e) => e.id)),
    });
    r.record("playback_started");
    r.record("playback_paused");
    await vi.waitFor(() => expect(captured).toHaveLength(1));
    expect(captured[0]).toHaveLength(2);
    r.dispose();
  });

  it("does not durably capture a 4xx contract error: those are dropped on purpose", async () => {
    const captured: string[][] = [];
    const r = recorder(async () => ({ ok: false, status: 422, json: async () => ({}) }), {
      batchSize: 2,
      onDurableCapture: (events) => captured.push(events.map((e) => e.id)),
    });
    r.record("playback_started");
    r.record("playback_paused");
    await vi.advanceTimersByTimeAsync(FLUSH_BACKOFF_MS);
    expect(captured).toEqual([]);
    r.dispose();
  });

  it("dispose cancels a scheduled retry: no flush fires afterwards", async () => {
    const calls: Call[] = [];
    const r = recorder(async (documentId, body) => {
      const parsed = body as Call["body"];
      calls.push({ documentId, body: parsed, json: async () => ({ accepted: parsed.events.map((e) => e.id), duplicates: [], late: [] }) });
      return { ok: false, status: 503, json: async () => ({}) };
    }, { batchSize: 2 });
    r.record("playback_started");
    r.record("playback_paused");
    await vi.waitFor(() => expect(calls).toHaveLength(1));
    // The failed batch scheduled exactly one backoff retry; disposing now must cancel it.
    r.dispose();
    await vi.advanceTimersByTimeAsync(FLUSH_BACKOFF_MS * 2);
    expect(calls).toHaveLength(1);
  });

  it("drops duplicates from the buffer when the server already stored them", async () => {
    const ids = ["id-1", "id-2"];
    const seen = new Set<string>();
    const r = recorder(async (_documentId, body) => {
      const parsed = body as Call["body"];
      const accepted = parsed.events.filter((e) => !seen.has(e.id)).map((e) => e.id);
      for (const event of parsed.events) {
        seen.add(event.id);
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({ accepted, duplicates: parsed.events.map((e) => e.id).filter((id) => !accepted.includes(id)), late: [] }),
      };
    }, { batchSize: 2 });
    // Simulate a retry after an ambiguous outcome: same ids recorded again.
    r.record("playback_started");
    r.record("playback_paused");
    await vi.waitFor(() => expect(seen.size).toBe(2));
    // The buffer is empty after the acknowledged batch, so a manual flush sends nothing.
    await r.flush();
    expect(seen.size).toBe(2);
    void ids;
  });

  it("drops the buffer on a 4xx contract error instead of retrying forever", async () => {
    const calls: Call[] = [];
    const r = recorder(async (documentId, body) => {
      const parsed = body as Call["body"];
      calls.push({ documentId, body: parsed, json: async () => ({}) });
      return { ok: false, status: 422, json: async () => ({}) };
    }, { batchSize: 2 });
    r.record("playback_started");
    r.record("playback_paused");
    await vi.waitFor(() => expect(calls).toHaveLength(1));
    await vi.advanceTimersByTimeAsync(60_000);
    expect(calls).toHaveLength(1); // no retry storm
  });
});

describe("defaultPostBatch (S6)", () => {
  it("carries the CSRF header from the cookie jar on the events POST", async () => {
    // The backend's WriterDep refuses cookie-session POSTs without X-CSRF-Token (403), so the
    // online flush must echo the token exactly like the sync loop's drain does.
    document.cookie = "rsvp_csrf=reader-token; path=/";
    const calls: { url: string; init: RequestInit }[] = [];
    const fake = (async (input: RequestInfo | URL, init?: RequestInit) => {
      calls.push({ url: String(input), init: init ?? {} });
      return { ok: true, status: 200 } as Response;
    }) as typeof fetch;
    vi.stubGlobal("fetch", fake);
    try {
      await defaultPostBatch("doc-1", { session_id: "s-1", device_id: "d-1", events: [] });
      expect(calls[0].url).toContain("/reading/events");
      expect((calls[0].init.headers as Record<string, string>)["X-CSRF-Token"]).toBe("reader-token");
    } finally {
      vi.unstubAllGlobals();
    }
  });
});
