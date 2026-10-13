/**
 * The reading event recorder (package F3-04): client-side batching with idempotent retries.
 *
 * Events buffer in memory, flush in batches (size- or time-triggered, plus a flush on page hide),
 * and retries are safe by construction: the server dedups on event id and per-device sequence, so
 * a replayed batch reports duplicates instead of corrupting history. Failed batches keep their
 * events and retry with bounded backoff.
 */

import type { components } from "@rsvp/contracts";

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
  private nextSeqBase = 0;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private flushing = false;
  private retryDelay = FLUSH_BACKOFF_MS;

  constructor(options: ReadingRecorderOptions) {
    this.options = {
      batchSize: 25,
      flushIntervalMs: 10_000,
      ...options,
    };
    this.nextSeqBase = 0;
  }

  /** The next per-device sequence number; gaps are allowed by the server contract. */
  get currentSeq(): number {
    return this.nextSeqBase + this.buffer.length;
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
        // Transport/server failure: keep everything, back off, retry.
        this.scheduleRetry();
      } else {
        // A 4xx is a real contract error: dropping avoids an endless retry of a bad batch.
        this.buffer = [];
      }
    } catch {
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
    setTimeout(
      () => {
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
  }
}

function defaultPostBatch(
  documentId: string,
  body: unknown,
): Promise<{ ok: boolean; status: number; json: () => Promise<unknown> }> {
  return fetch(`/api/v1/documents/${encodeURIComponent(documentId)}/reading/events`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    credentials: "include",
    body: JSON.stringify(body),
  });
}
