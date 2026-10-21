/**
 * Segment rebuild at safe sentence boundaries (the ADR 0044 pending, closed for the engine side).
 *
 * Pinned here: boundary discovery (the first frame that starts a sentence), prefix preservation
 * (played frames are never re-timed), suffix rebuild (re-based dense indices at the new rate,
 * recorded origin), plan-level honesty (total duration and effective WPM over the hybrid plan),
 * the fingerprint of the new settings over the full token stream, validation errors, and
 * determinism.
 */

import { describe, expect, it } from "vitest";

import {
  buildPlan,
  nextSentenceBoundaryFrame,
  rebuildPlanSegment,
  settingsFingerprint,
  TimingConfigError,
  type TimingPlan,
  type TimingToken,
} from "../src";

function tokens(...words: string[]): TimingToken[] {
  return words.map((normalized_text, ordinal) => ({
    node_stable_id: "node-1",
    ordinal,
    normalized_text,
  }));
}

const SENTENCE = ["Hola", "mundo.", "Sigue", "la", "lectura.", "Fin"];
const SETTINGS = { wpm: 600, chunk_size: 1, policy: "orp-v2" } as const;
const FASTER = { wpm: 900, chunk_size: 1, policy: "orp-v2" } as const;

function plan(): TimingPlan {
  return buildPlan(tokens(...SENTENCE), SETTINGS);
}

describe("nextSentenceBoundaryFrame", () => {
  it("finds the first frame after a sentence-ending frame", () => {
    const p = plan();
    expect(p.frames[1].tokens[0].normalized_text).toBe("mundo.");
    expect(nextSentenceBoundaryFrame(p, 1)).toBe(2);
  });

  it("never returns a boundary at or before the current frame", () => {
    const p = plan();
    expect(nextSentenceBoundaryFrame(p, 0)).toBe(2);
    expect(nextSentenceBoundaryFrame(p, 2)).toBe(5);
  });

  it("returns the plan length when the final frame ends a sentence", () => {
    const p = buildPlan(tokens("Hola", "mundo."), SETTINGS);
    expect(nextSentenceBoundaryFrame(p, 0)).toBe(2);
  });

  it("returns null when no sentence ends after the current frame", () => {
    expect(nextSentenceBoundaryFrame(plan(), 5)).toBeNull();
  });
});

describe("rebuildPlanSegment", () => {
  it("keeps the prefix verbatim and re-times the suffix", () => {
    const p = plan();
    const rebuilt = rebuildPlanSegment(p, 2, FASTER);
    expect(rebuilt.frames.slice(0, 2)).toEqual(p.frames.slice(0, 2));
    expect(rebuilt.frames[2].tokens[0].normalized_text).toBe("Sigue");
    expect(rebuilt.frames[2].duration_ms).toBeLessThan(p.frames[2].duration_ms);
    expect(rebuilt.frames.map((frame) => frame.index)).toEqual([0, 1, 2, 3, 4, 5]);
  });

  it("records the rebuild origin and the new settings without bumping the plan version", () => {
    const p = plan();
    const rebuilt = rebuildPlanSegment(p, 2, FASTER);
    expect(rebuilt.plan_version).toBe(p.plan_version);
    expect(rebuilt.settings).toEqual(FASTER);
    expect(rebuilt.rebuilt_from_frame).toBe(2);
    expect(p.rebuilt_from_frame).toBeUndefined();
  });

  it("computes total duration and effective WPM over the hybrid plan", () => {
    const p = plan();
    const rebuilt = rebuildPlanSegment(p, 2, FASTER);
    const sum = rebuilt.frames.reduce((acc, frame) => acc + frame.duration_ms, 0);
    const wordCount = rebuilt.frames.reduce((acc, frame) => acc + frame.tokens.length, 0);
    expect(rebuilt.total_duration_ms).toBe(sum);
    expect(rebuilt.rates.presented_wpm).toBe(900);
    expect(rebuilt.rates.effective_wpm).toBe(Math.round((wordCount / (sum / 60_000)) * 100) / 100);
  });

  it("fingerprints the new settings over the full token stream", () => {
    const p = plan();
    const rebuilt = rebuildPlanSegment(p, 2, FASTER);
    expect(rebuilt.settings_fingerprint).toBe(settingsFingerprint(FASTER, tokens(...SENTENCE)));
  });

  it("is the identity when the boundary is the end of the plan", () => {
    const p = plan();
    expect(rebuildPlanSegment(p, p.frames.length, FASTER)).toBe(p);
  });

  it("is deterministic", () => {
    const p = plan();
    expect(rebuildPlanSegment(p, 2, FASTER)).toEqual(rebuildPlanSegment(p, 2, FASTER));
  });

  it("refuses non-integer or out-of-range boundaries", () => {
    const p = plan();
    for (const bad of [-1, 7, 2.5, Number.NaN, Number.POSITIVE_INFINITY]) {
      expect(() => rebuildPlanSegment(p, bad, FASTER)).toThrow(TimingConfigError);
    }
  });

  it("refuses invalid settings", () => {
    const p = plan();
    expect(() => rebuildPlanSegment(p, 2, { ...FASTER, wpm: 0 })).toThrow(TimingConfigError);
  });
});
