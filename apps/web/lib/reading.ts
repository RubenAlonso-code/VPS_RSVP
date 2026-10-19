/**
 * The reading event recorder (package F3-04): client-side batching with idempotent retries.
 *
 * Events buffer in memory, flush in batches (size- or time-triggered, plus a flush on page hide,
 * sent keepalive so the unload race gets its best chance), and retries are safe by construction:
 * the server dedups on event id and per-device sequence, so a replayed batch reports duplicates
 * instead of corrupting history. Failed batches keep their events and retry with bounded backoff.
 * Delivery is best-effort, not lossless — an unload can still eat the final in-memory batch.
 */

import type { components } from "@rsvp/contracts";
import { csrfWriteHeaders } from "./config";

export type ReadingEventType =
  | "playback_started"
  | "playback_paused"
  | "playback_ended"
  | "seek"
  | "position_report"
  | "mode_switch";

interface QueuedEvent {
  id: string;
  seq: number;
  type: ReadingEventType;
  occurred_at: string;
  payload?: Record<string, unknown>;
  version?: number;
}

type BatchResult = components["schemas"]["EventBatchResult"];

export interface ReadingRecorderOptions {
  documentId: string;
  sessionId: string;
  deviceId: string;
  /** Flush when this many events are buffered. */
  batchSize?: number;
  /** Flush at least this often (ms). */
  flushIntervalMs?: number;
  /** Injected for tests; defaults to `fetch` against the same origin. */
  postBatch?: (documentId: string, body: unknown) => Promise<{ ok: boolean; status: number; json: () => Promise<unknown> }>;
  /** Called with the batch's events when a flush fails retryably (F6-02, ADR 0035 D2): the wiring
   * enqueues them durably so a reload or a service-worker update cannot lose them. Not called for
   * 4xx contract errors, which are dropped on purpose. */
  onDurableCapture?: (events: QueuedEvent[]) => void;
  /** Injected clock for tests. */
  now?: () => number;
}

export const FLUSH_BACKOFF_MS = 2_000;
export const MAX_BUFFERED_EVENTS = 5_000;

export class ReadingEventRecorder {
  private readonly options: Required<Pick<ReadingRecorderOptions, "batchSize" | "flushIntervalMs">> &
    ReadingRecorderOptions;
  private buffer: QueuedEvent[] = [];
  private seq = 0;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private retryTimer: ReturnType<typeof setTimeout> | null = null;
  private flushing = false;
  private retryDelay = FLUSH_BACKOFF_MS;

  constructor(options: ReadingRecorderOptions) {
    this.options = {
      batchSize: 25,
      flushIntervalMs: 10_000,
      ...options,
    };
  }

  record(type: ReadingEventType, payload?: Record<string, unknown>, version?: number): void {
    this.seq += 1;
    this.buffer.push({
      id: crypto.randomUUID(),
      seq: this.seq,
      type,
      occurred_at: new Date().toISOString(),
      payload,
      version,
    });
    if (this.buffer.length > MAX_BUFFERED_EVENTS) {
      // The buffer is bounded: drop the oldest rather than grow without limit offline.
      this.buffer.splice(0, this.buffer.length - MAX_BUFFERED_EVENTS);
    }
    if (this.buffer.length >= this.options.batchSize) {
      void this.flush();
      return;
    }
    this.scheduleTimer();
  }

  private scheduleTimer(): void {
    if (this.timer !== null) {
      return;
    }
    this.timer = setTimeout(() => {
      this.timer = null;
      void this.flush();
    }, this.options.flushIntervalMs);
  }

  /** Send everything buffered now; used on page hide and by tests. */
  async flush(): Promise<void> {
    if (this.flushing || this.buffer.length === 0) {
      return;
    }
    this.flushing = true;
    if (this.timer !== null) {
      clearTimeout(this.timer);
      this.timer = null;
    }
    const batch = this.buffer;
    try {
      const post = this.options.postBatch ?? defaultPostBatch;
      const response = await post(this.options.documentId, {
        session_id: this.options.sessionId,
        device_id: this.options.deviceId,
        events: batch,
      });
      if (response.ok) {
        const result = (await response.json()) as BatchResult;
        // Duplicates are events the server already stored: they are done, drop them too.
        const done = new Set([...result.accepted, ...result.duplicates]);
        this.buffer = this.buffer.filter((event) => !done.has(event.id));
        this.retryDelay = FLUSH_BACKOFF_MS;
      } else if (response.status >= 500 || response.status === 0) {
        // Transport/server failure: keep everything, back off, retry — and hand the events to the
        // durable capture so an unload during a long disconnect cannot lose them (F6-02).
        this.options.onDurableCapture?.(batch);
        this.scheduleRetry();
      } else {
        // A 4xx is a real contract error: dropping avoids an endless retry of a bad batch.
        this.buffer = [];
      }
    } catch {
      this.options.onDurableCapture?.(batch);
      this.scheduleRetry();
    } finally {
      this.flushing = false;
      // Leftover events (duplicates dropped, or a partial failure) ride the interval timer;
      // hard failures also schedule their own backoff retry in `scheduleRetry`.
      if (this.buffer.length > 0) {
        this.scheduleTimer();
      }
    }
  }

  private scheduleRetry(): void {
    // The retry timer is tracked so dispose() cancels it: a disposed recorder must not keep
    // backgrounding flushes (review advisory retry-timer-untracked, package F3-04).
    if (this.retryTimer !== null) {
      clearTimeout(this.retryTimer);
    }
    this.retryTimer = setTimeout(
      () => {
        this.retryTimer = null;
        void this.flush();
      },
      this.retryDelay,
    );
    this.retryDelay = Math.min(this.retryDelay * 2, 60_000);
  }

  dispose(): void {
    if (this.timer !== null) {
      clearTimeout(this.timer);
      this.timer = null;
    }
    if (this.retryTimer !== null) {
      clearTimeout(this.retryTimer);
      this.retryTimer = null;
    }
  }
}

/**
 * The browser-facing default: POST the batch to the events endpoint with the CSRF token echoed
 * (S6) — the backend's `WriterDep` refuses cookie-session POSTs without `X-CSRF-Token` (403) —
 * plus keepalive so the pagehide flush can complete off-page.
 */
export function defaultPostBatch(
  documentId: string,
  body: unknown,
): Promise<{ ok: boolean; status: number; json: () => Promise<unknown> }> {
  return fetch(`/api/v1/documents/${encodeURIComponent(documentId)}/reading/events`, {
    method: "POST",
    headers: csrfWriteHeaders({ "Content-Type": "application/json" }),
    credentials: "include",
    // The pagehide flush races unload; keepalive lets it complete off-page. Lossless delivery is
    // still not promised — the server's dedup makes the next session's retries safe
    // (review advisory pagehide-flush-lossy, package F3-04).
    keepalive: true,
    body: JSON.stringify(body),
  });
}
