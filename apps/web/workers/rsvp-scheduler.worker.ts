/**
 * The scheduler worker (package F3-03): the normal playback path.
 *
 * Timing runs off the main thread so a busy UI (or a network stall) cannot stretch or starve
 * frames. The wire protocol is intentionally tiny: the worker owns one plan and one scheduler;
 * every other decision stays in the UI. No network access happens here — the plan arrives complete,
 * which is what makes playback survive network loss.
 */

import type { TimingPlan } from "@rsvp/rsvp-engine";

import { SchedulerCore } from "./scheduler-core";

export interface StartMessage {
  type: "start";
  plan: TimingPlan;
  frameIndex?: number;
}

export type SchedulerCommand =
  | StartMessage
  | { type: "pause" }
  | { type: "resume" }
  | { type: "seek"; frameIndex: number }
  | { type: "destroy" };

export type SchedulerEvent =
  | { type: "frame"; frameIndex: number }
  | { type: "paused"; frameIndex: number }
  | { type: "ended" }
  | { type: "drift"; lagMs: number; frameIndex: number };

let scheduler: SchedulerCore | null = null;

function post(event: SchedulerEvent): void {
  (self as unknown as Worker).postMessage(event);
}

self.onmessage = (event: MessageEvent<SchedulerCommand>) => {
  const command = event.data;
  switch (command.type) {
    case "start": {
      scheduler?.destroy();
      scheduler = new SchedulerCore(command.plan, {
        onFrame: (frameIndex) => post({ type: "frame", frameIndex }),
        onPaused: (frameIndex) => post({ type: "paused", frameIndex }),
        onEnded: () => post({ type: "ended" }),
        onDrift: (lagMs, frameIndex) => post({ type: "drift", lagMs, frameIndex }),
      });
      scheduler.start(command.frameIndex ?? 0);
      break;
    }
    case "pause":
      scheduler?.pause();
      break;
    case "resume":
      scheduler?.resume();
      break;
    case "seek":
      scheduler?.seek(command.frameIndex);
      break;
    case "destroy":
      scheduler?.destroy();
      scheduler = null;
      break;
    default: {
      const unknown: never = command;
      void unknown;
    }
  }
};
