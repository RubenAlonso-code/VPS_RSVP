/**
 * The RSVP scheduler core (package F3-03): frame presentation timing, drift correction, and
 * transport control, with no DOM and no worker assumptions.
 *
 * The same class runs inside the Web Worker (the normal path) and on the main thread (the degraded
 * fallback when workers are unavailable), so both paths share one tested implementation.
 *
 * Drift correction: every frame's fire time is an absolute target on the plan's timeline
 * (`start + Σ durations`), never a chain of relative delays — a late frame does not push later
 * targets out, it fires late once and the timeline re-syncs on the next tick. Measured error above
 * `DRIFT_REPORT_MS` is reported once per incident as device telemetry, never as reading difficulty.
 */

import type { TimingPlan } from "@rsvp/rsvp-engine";

/** Drift beyond this is reported; small jitter is normal scheduling noise. */
export const DRIFT_REPORT_MS = 50;

export interface SchedulerCallbacks {
  onFrame: (frameIndex: number) => void;
  onPaused: (frameIndex: number) => void;
  onEnded: () => void;
  onDrift: (measuredLagMs: number, frameIndex: number) => void;
}

export type SchedulerState = "idle" | "playing" | "paused" | "ended";

export class SchedulerCore {
  private readonly plan: TimingPlan;
  private readonly callbacks: SchedulerCallbacks;
  private readonly clock: () => number;
  private readonly schedule: (callback: () => void, delayMs: number) => () => void;

  private _state: SchedulerState = "idle";
  private currentFrame = 0;
  /** Absolute timeline origin (clock units) of `currentFrame`'s presentation. */
  private anchor = 0;
  private timerCancel: (() => void) | null = null;
  private driftReportedForFrame = -1;

  constructor(
    plan: TimingPlan,
    callbacks: SchedulerCallbacks,
    clock: () => number = () => performance.now(),
    schedule: (callback: () => void, delayMs: number) => () => void = (callback, delayMs) => {
      const handle = setTimeout(callback, delayMs);
      return () => clearTimeout(handle);
    },
  ) {
    this.plan = plan;
    this.callbacks = callbacks;
    this.clock = clock;
    this.schedule = schedule;
  }

  /** Frames from `currentFrame` onward; the plan's authority, never the scheduler's guess. */
  get state(): SchedulerState {
    return this._state;
  }

  get frameIndex(): number {
    return this.currentFrame;
  }

  /** Start presenting at a frame; also the seek entry point. Pauses are immediate. */
  start(frameIndex = 0): void {
    if (this.plan.frames.length === 0) {
      throw new Error("cannot start an empty plan");
    }
    this.cancelTimer();
    this.currentFrame = Math.min(Math.max(frameIndex, 0), this.plan.frames.length - 1);
    // A fresh timeline is a fresh incident window: a drift reported before this start must not
    // suppress telemetry for the same frame now (review advisory R3-worker-drift-never-cleared).
    this.driftReportedForFrame = -1;
    this.anchor = this.clock();
    this._state = "playing";
    this.presentCurrentFrame();
  }

  /** Stop presenting now; the current frame index is preserved for resume. */
  pause(): void {
    if (this._state !== "playing") {
      return;
    }
    this.cancelTimer();
    this._state = "paused";
    this.callbacks.onPaused(this.currentFrame);
  }

  /** Resume from the paused frame; the timeline re-anchors at now, so no burst catch-up.
   * The on-screen frame has already consumed wall time while paused, and resume re-anchors — so
   * it is presented for its full duration again (a deliberate small dwell extension, not the
   * elapsed remainder; review advisory R3-resume-full-duration). */
  resume(): void {
    if (this._state !== "paused") {
      return;
    }
    this.anchor = this.clock();
    this._state = "playing";
    const frame = this.plan.frames[this.currentFrame];
    const delay = Math.max(0, frame.duration_ms);
    if (this.currentFrame >= this.plan.frames.length - 1) {
      this.timerCancel = this.schedule(() => {
        this._state = "ended";
        this.callbacks.onEnded();
      }, delay);
      return;
    }
    this.timerCancel = this.schedule(() => this.advance(), delay);
  }

  /** Jump to a frame; legal from any state. While paused, it stays paused. */
  seek(frameIndex: number): void {
    const wasPlaying = this._state === "playing";
    this.cancelTimer();
    this.currentFrame = Math.min(Math.max(frameIndex, 0), this.plan.frames.length - 1);
    this.driftReportedForFrame = -1;
    if (wasPlaying) {
      this.anchor = this.clock();
      this.presentCurrentFrame();
    } else {
      this.callbacks.onFrame(this.currentFrame);
    }
  }

  destroy(): void {
    this.cancelTimer();
    this._state = "idle";
  }

  private cancelTimer(): void {
    if (this.timerCancel !== null) {
      this.timerCancel();
      this.timerCancel = null;
    }
  }

  private presentCurrentFrame(): void {
    const frame = this.plan.frames[this.currentFrame];
    this.callbacks.onFrame(this.currentFrame);
    const elapsed = this.clock() - this.anchor;
    const delay = Math.max(0, frame.duration_ms - elapsed);
    if (this.currentFrame >= this.plan.frames.length - 1) {
      // The last frame is presented for its full duration, then the plan ends.
      this.timerCancel = this.schedule(() => {
        this._state = "ended";
        this.callbacks.onEnded();
      }, frame.duration_ms);
      return;
    }
    this.timerCancel = this.schedule(() => this.advance(), delay);
  }

  private advance(): void {
    // Drift is measured against the absolute timeline: how late this fire is relative to when the
    // frame was due. One report per incident (per frame), so telemetry is not spam.
    const due = this.anchor + this.plan.frames[this.currentFrame].duration_ms;
    const lag = this.clock() - due;
    if (lag > DRIFT_REPORT_MS && this.driftReportedForFrame !== this.currentFrame) {
      this.driftReportedForFrame = this.currentFrame;
      this.callbacks.onDrift(Math.round(lag), this.currentFrame);
    }
    this.currentFrame += 1;
    this.anchor = this.clock();
    this.presentCurrentFrame();
  }
}
