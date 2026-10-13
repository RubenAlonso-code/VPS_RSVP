import { describe, expect, it } from "vitest";

import { buildPlan } from "@rsvp/rsvp-engine";
import type { TimingToken } from "@rsvp/rsvp-engine";

import { DRIFT_REPORT_MS, SchedulerCore } from "./scheduler-core";

function tokens(n: number): TimingToken[] {
  return Array.from({ length: n }, (_, i) => ({
    node_stable_id: "n1",
    ordinal: i,
    normalized_text: `palabra${i}`,
  }));
}

interface Harness {
  core: SchedulerCore;
  frames: number[];
  pauses: number[];
  endedCount: number;
  drifts: Array<{ lagMs: number; frameIndex: number }>;
  now: () => void;
  fire: () => void;
}

function harness(wpm = 300, tokenCount = 5): Harness {
  const plan = buildPlan(tokens(tokenCount), { wpm, chunk_size: 1, policy: "orp-v1" });
  let fakeNow = 0;
  let pending: (() => void) | null = null;
  const h = {
    frames: [],
    pauses: [],
    endedCount: 0,
    drifts: [],
    now: () => undefined,
    fire: () => undefined,
  } as unknown as Harness;
  h.now = () => {
    fakeNow += 1;
  };
  h.fire = () => {
    const callback = pending;
    pending = null;
    callback?.();
  };
  const core = new SchedulerCore(
    plan,
    {
      onFrame: (frameIndex) => h.frames.push(frameIndex),
      onPaused: (frameIndex) => h.pauses.push(frameIndex),
      onEnded: () => {
        h.endedCount += 1;
      },
      onDrift: (lagMs, frameIndex) => h.drifts.push({ lagMs, frameIndex }),
    },
    () => fakeNow,
    (callback, delayMs) => {
      pending = () => {
        // A real setTimeout fires no earlier than its delay: advance the clock before running.
        fakeNow += Math.max(0, delayMs);
        callback();
      };
      return () => {
        pending = null;
      };
    },
  );
  h.core = core;
  return h as Harness;
}

describe("SchedulerCore", () => {
  it("presents frames in order at the plan's timeline", () => {
    const h = harness();
    h.core.start(0);
    expect(h.frames).toEqual([0]);
    h.fire();
    expect(h.frames).toEqual([0, 1]);
    h.fire();
    h.fire();
    h.fire();
    // Four fires advanced to the last frame; the fifth consumes its full duration.
    expect(h.endedCount).toBe(0);
    h.fire();
    expect(h.endedCount).toBe(1);
    expect(h.core.state).toBe("ended");
  });

  it("pauses immediately and resumes on the same frame", () => {
    const h = harness();
    h.core.start(0);
    h.fire(); // now on frame 1
    h.core.pause();
    expect(h.core.state).toBe("paused");
    expect(h.pauses).toEqual([1]);
    // The pending timer is gone: firing it does nothing.
    h.fire();
    expect(h.frames).toEqual([0, 1]);
    h.core.resume();
    expect(h.core.frameIndex).toBe(1);
    h.fire();
    expect(h.frames).toEqual([0, 1, 2]);
  });

  it("seek jumps to a frame while playing and while paused", () => {
    const h = harness();
    h.core.start(0);
    h.core.seek(3);
    expect(h.core.frameIndex).toBe(3);
    expect(h.frames[h.frames.length - 1]).toBe(3);
    h.core.pause();
    h.core.seek(1);
    expect(h.core.state).toBe("paused");
    expect(h.core.frameIndex).toBe(1);
  });

  it("reports drift once per incident when a fire is late beyond the threshold", () => {
    const plan = buildPlan(tokens(3), { wpm: 1500, chunk_size: 1, policy: "orp-v1" });
    let fakeNow = 0;
    // A holder object defeats control-flow narrowing across the closure boundary.
    const timer: { fn: (() => void) | null } = { fn: null };
    const drifts: Array<{ lagMs: number; frameIndex: number }> = [];
    const core = new SchedulerCore(
      plan,
      {
        onFrame: () => undefined,
        onPaused: () => undefined,
        onEnded: () => undefined,
        onDrift: (lagMs, frameIndex) => drifts.push({ lagMs, frameIndex }),
      },
      () => fakeNow,
      (callback) => {
        timer.fn = callback;
        return () => {
          timer.fn = null;
        };
      },
    );
    core.start(0);
    // The fire arrives well past the frame's due point on the absolute timeline.
    fakeNow += plan.frames[0].duration_ms + DRIFT_REPORT_MS + 20;
    timer.fn?.();
    timer.fn = null;
    expect(drifts).toEqual([{ lagMs: DRIFT_REPORT_MS + 20, frameIndex: 0 }]);
  });

  it("the last frame is presented for its full duration before ending", () => {
    const plan = buildPlan(tokens(2), { wpm: 300, chunk_size: 1, policy: "orp-v1" });
    let fakeNow = 0;
    const timer: { fn: (() => void) | null } = { fn: null };
    const fire = (): void => {
      const callback = timer.fn;
      timer.fn = null;
      callback?.();
    };
    let ended = 0;
    const core = new SchedulerCore(
      plan,
      {
        onFrame: () => undefined,
        onPaused: () => undefined,
        onEnded: () => {
          ended += 1;
        },
        onDrift: () => undefined,
      },
      () => fakeNow,
      (callback) => {
        timer.fn = callback;
        return () => {
          timer.fn = null;
        };
      },
    );
    core.start(0);
    fire(); // advance to frame 1 (the last)
    expect(ended).toBe(0); // not yet: the last frame must still be presented
    fire();
    expect(ended).toBe(1);
    expect(core.state).toBe("ended");
  });

  it("an empty plan cannot start", () => {
    // Synthetic empty plan: buildPlan itself refuses zero tokens, but the scheduler still guards.
    const plan = {
      version: 1,
      settings: { wpm: 300, chunk_size: 1, policy: "orp-v1" },
      frames: [],
      rates: { effective_wpm: 300, total_duration_ms: 0 },
      fingerprint: "empty",
    } as unknown as import("@rsvp/rsvp-engine").TimingPlan;
    let pending: (() => void) | null = null;
    const core = new SchedulerCore(
      plan,
      { onFrame: () => undefined, onPaused: () => undefined, onEnded: () => undefined, onDrift: () => undefined },
      () => 0,
      (callback) => {
        pending = callback;
        return () => {
          pending = null;
        };
      },
    );
    expect(() => core.start(0)).toThrow();
  });
});
