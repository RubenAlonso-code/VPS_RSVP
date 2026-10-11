/**
 * Typed client for the job progress event stream (`GET /api/v1/jobs/{id}/events`).
 *
 * The API serves Server-Sent Events (package F1-05): `event: progress` frames whose `data` JSON
 * carries exactly the job_id, job_type, status, attempts, and occurred_at fields; an `event: gap`
 * frame telling the client to refetch and reconnect; and `: heartbeat` comment lines while the tail
 * is quiet. This module wraps the browser's `EventSource` so callers deal only in typed events and
 * three callbacks, and it enforces the client-side rules of the stream contract:
 *
 * - **`lastEventId` is tracked from `id:` frames.** The browser transmits `Last-Event-ID`
 *   automatically when an `EventSource` reconnects on its own, so resumption after a dropped
 *   connection needs nothing from this module — it only keeps the value observable for callers that
 *   want it. A `lastEventId` in the options seeds that tracking; note that `EventSource` cannot set
 *   request headers, so a *fresh* connection always opens without the header (the API then replays
 *   the job's retained history, which is safe: every event is an idempotent state hint, and the
 *   authoritative read remains the job status endpoint).
 * - **`gap` means refetch and reconnect LIVE.** The wrapper closes the broken stream and opens a new
 *   one without a resume position — never by guessing one, mirroring the API's gap semantics. The
 *   caller refetches job state in its `onGap` callback.
 * - **Heartbeats are invisible by construction.** SSE comment lines are never dispatched as events,
 *   so there is nothing to filter; they exist to keep proxies from timing the connection out.
 * - **No `eval`, no blind trust.** Frame data is parsed with `JSON.parse` and validated field by
 *   field against the expected shape; anything malformed is dropped rather than passed on.
 *
 * The stream is a best-effort hint channel, never the source of truth: after any `onGap` (and on
 * reconnects generally), refetch `GET /api/v1/jobs/{id}` for authoritative state.
 */

/** One job transition, mirroring the API's progress frame data exactly. */
export interface JobProgressEvent {
  job_id: string;
  job_type: string;
  /** One of queued, running, succeeded, failed, cancelled, dead. */
  status: string;
  attempts: number;
  /** RFC 3339 UTC timestamp. */
  occurred_at: string;
}

/** Callbacks and options for {@link connect}. */
export interface ProgressStreamHandlers {
  /** Called for every well-formed progress event, in stream order. */
  onEvent: (event: JobProgressEvent) => void;
  /**
   * Called when the server reports a gap in the retained history. The wrapper reconnects live
   * immediately after this returns; the caller should refetch the job's state.
   */
  onGap?: () => void;
  /**
   * Called when the connection fails. `EventSource` retries on its own (resuming with its
   * `Last-Event-ID`), so this is informational — log it or refetch, but no action is required.
   */
  onError?: (error: Error) => void;
  /** Seeds the tracked `lastEventId` (see the module note on fresh connections). */
  lastEventId?: string;
}

/** A live (or reconnecting) progress stream. */
export interface ProgressStream {
  /** Close the stream and stop reconnecting. Idempotent. */
  close(): void;
  /** The last stream id seen in an `id:` frame, or the seeded/initial value. */
  readonly lastEventId: string;
  /** Whether {@link close} has been called. */
  readonly closed: boolean;
}

/** The stream path, relative so the browser's own origin (and cookies) apply. */
function streamUrl(jobId: string): string {
  return `/api/v1/jobs/${encodeURIComponent(jobId)}/events`;
}

/**
 * Validate one frame's data against the five-field event shape. Returns a typed event or null.
 *
 * Structural validation, not trust: a frame carrying unknown or wrongly-typed fields is dropped.
 * `job_id` is additionally required to match the subscribed job, so a misrouted frame can never be
 * surfaced as this job's progress.
 */
function parseProgressEvent(raw: string, jobId: string): JobProgressEvent | null {
  let value: unknown;
  try {
    value = JSON.parse(raw);
  } catch {
    return null;
  }
  if (typeof value !== "object" || value === null) {
    return null;
  }
  const candidate = value as Record<string, unknown>;
  const matchesJob = candidate.job_id === jobId;
  if (
    typeof candidate.job_id !== "string" ||
    !matchesJob ||
    typeof candidate.job_type !== "string" ||
    typeof candidate.status !== "string" ||
    typeof candidate.attempts !== "number" ||
    !Number.isFinite(candidate.attempts) ||
    typeof candidate.occurred_at !== "string"
  ) {
    return null;
  }
  return {
    job_id: candidate.job_id,
    job_type: candidate.job_type,
    status: candidate.status,
    attempts: candidate.attempts,
    occurred_at: candidate.occurred_at,
  };
}

/**
 * Open the progress stream for one job.
 *
 * The returned {@link ProgressStream} is live immediately; only events that pass structural
 * validation reach `onEvent`. A `gap` event triggers `onGap`, then an immediate fresh connection
 * (no `Last-Event-ID`) — the API continues that connection live from now.
 */
export function connect(jobId: string, handlers: ProgressStreamHandlers): ProgressStream {
  let source: EventSource | null = null;
  let lastEventId = handlers.lastEventId ?? "";
  let closed = false;

  const open = (): void => {
    if (closed) {
      return;
    }
    source = new EventSource(streamUrl(jobId));

    source.addEventListener("progress", (event: Event) => {
      const message = event as MessageEvent<string>;
      if (message.lastEventId) {
        lastEventId = message.lastEventId;
      }
      const parsed = parseProgressEvent(message.data, jobId);
      if (parsed !== null) {
        handlers.onEvent(parsed);
      }
    });

    source.addEventListener("gap", () => {
      handlers.onGap?.();
      // Refetch, not replay: a fresh EventSource carries no Last-Event-ID, so the server continues
      // live from now. This is the only reconnect this module performs on its own.
      source?.close();
      open();
    });

    source.onerror = () => {
      // EventSource schedules its own retry and resends Last-Event-ID when it does. Surface the
      // failure; do not close the stream, or the automatic resumption would be lost.
      handlers.onError?.(new Error("progress stream disconnected"));
    };
  };

  open();

  return {
    close(): void {
      closed = true;
      source?.close();
      source = null;
    },
    get lastEventId(): string {
      return lastEventId;
    },
    get closed(): boolean {
      return closed;
    },
  };
}
