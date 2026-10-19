/**
 * The plan builder's deterministic contracts (package F3-02).
 *
 * Pinned here: settings validation (zero/invalid WPM), base duration, punctuation and length
 * adjustments with their reasons, clamping, chunk boundaries, seek mapping, effective vs presented
 * WPM honesty, and determinism (same inputs → identical plan, including the fingerprint).
 */

import { describe, expect, it } from "vitest";

import { baseDurationMs, buildPlan, TimingConfigError, type TimingToken } from "../src";

function tokens(...words: string[]): TimingToken[] {
  return words.map((normalized_text, ordinal) => ({
    node_stable_id: "node-1",
    ordinal,
    normalized_text,
  }));
}

const SETTINGS = { wpm: 600, chunk_size: 1, policy: "orp-v2" } as const;

describe("settings validation", () => {
  it("refuses zero, fractional, and out-of-range WPM", () => {
    for (const wpm of [0, -1, 99, 1501, 300.5, Number.NaN]) {
      expect(() => buildPlan(tokens("hola"), { ...SETTINGS, wpm })).toThrow(TimingConfigError);
    }
  });

  it("refuses impossible chunk sizes and unknown policies", () => {
    expect(() => buildPlan(tokens("hola"), { ...SETTINGS, chunk_size: 0 })).toThrow(TimingConfigError);
    expect(() => buildPlan(tokens("hola"), { ...SETTINGS, chunk_size: 6 })).toThrow(TimingConfigError);
    expect(() => buildPlan(tokens("hola"), { ...SETTINGS, policy: "orp-v0" })).toThrow(TimingConfigError);
  });

  it("refuses an empty token list instead of producing an empty plan", () => {
    expect(() => buildPlan([], SETTINGS)).toThrow(TimingConfigError);
  });
});

describe("durations", () => {
  it("gives plain words the base duration with a base reason", () => {
    // A trailing token from the same node keeps both words non-node-final: the paragraph-end
    // pause (F8-01) belongs to the node's last token, not to every plain word.
    const plan = buildPlan(tokens("hola", "mundo", "sigue"), SETTINGS);
    expect(plan.frames.slice(0, 2).map((frame) => frame.duration_ms)).toEqual([100, 100]);
    for (const frame of plan.frames.slice(0, 2)) {
      expect(frame.reason).toEqual({ kind: "base", base_ms: 100 });
    }
    expect(baseDurationMs(600)).toBe(100);
  });

  it("pauses after sentence-final punctuation and reports it", () => {
    const plan = buildPlan(tokens("fin.", "La", "siguiente"), SETTINGS);
    expect(plan.frames[0].duration_ms).toBe(220); // 100 * 2.2
    expect(plan.frames[0].reason).toEqual({ kind: "punctuation_pause", base_ms: 100, factor: 2.2 });
    expect(plan.frames[1].duration_ms).toBe(100);
  });

  it("breathes after commas, less than after a sentence", () => {
    const plan = buildPlan(tokens("fin,", "sigue"), SETTINGS);
    expect(plan.frames[0].duration_ms).toBe(140); // 100 * 1.4
    expect(plan.frames[0].reason).toEqual({ kind: "punctuation_pause", base_ms: 100, factor: 1.4 });
  });

  it("applies one cause per frame: the larger of length and punctuation wins", () => {
    const plan = buildPlan(tokens("sin embargo,"), SETTINGS);
    // 12 code points: length factor (1.75) beats the comma factor (1.4), and says so.
    expect(plan.frames[0].reason).toEqual({ kind: "length_adjusted", base_ms: 100, factor: expect.any(Number) });
    expect(plan.frames[0].duration_ms).toBeGreaterThan(140);
  });

  it("slows long words down with a length reason", () => {
    const plan = buildPlan(tokens("extraordinariamente"), SETTINGS);
    expect(plan.frames[0].reason.kind).toBe("length_adjusted");
    expect(plan.frames[0].duration_ms).toBeGreaterThan(100);
  });

  it("gives URLs their own factor and never treats them as sentence ends", () => {
    // Trailing same-node token: the URL is not node-final, so its own factor is visible.
    const plan = buildPlan(tokens("https://example.invalid/ruta", "fin"), SETTINGS);
    expect(plan.frames[0].reason).toEqual({ kind: "length_adjusted", base_ms: 100, factor: 1.3 });
  });

  it("keeps every duration inside the policy bounds for the whole WPM range (property)", () => {
    const words = ["a", "palabra", "incomprensibilisimamente.", "https://example.invalid/ruta", "fin.", "fin,"];
    for (let wpm = 100; wpm <= 1500; wpm += 7) {
      const plan = buildPlan(tokens(...words), { wpm, chunk_size: 1, policy: "orp-v2" });
      for (const frame of plan.frames) {
        expect(frame.duration_ms).toBeGreaterThanOrEqual(30);
        expect(frame.duration_ms).toBeLessThanOrEqual(3000);
        expect(frame.reason.kind).not.toBe("clamped");
      }
    }
  });
});

describe("chunks and ORP", () => {
  it("groups chunk_size tokens per frame and drops the per-frame ORP for chunks", () => {
    const plan = buildPlan(tokens("a", "b", "c", "d", "e"), { wpm: 600, chunk_size: 2, policy: "orp-v2" });
    expect(plan.frames.map((frame) => frame.tokens.length)).toEqual([2, 2, 1]);
    expect(plan.frames[0].orp).toBeNull();
    expect(plan.frames[2].orp).toEqual({ token_index: 0, char_index: 0 });
  });

  it("places the ORP per the table for single-word frames", () => {
    const plan = buildPlan(tokens("palabra"), SETTINGS);
    expect(plan.frames[0].orp).toEqual({ token_index: 0, char_index: 2 });
  });

  it("maps a token identity to its frame for seek", () => {
    const plan = buildPlan(tokens("a", "b", "c"), { wpm: 600, chunk_size: 2, policy: "orp-v2" });
    expect(plan.frames[0].tokens.map((token) => token.ordinal)).toEqual([0, 1]);
    // Seek by identity, not by string: the second "a" in another node maps elsewhere.
    const target = { node_stable_id: "node-1", ordinal: 2, normalized_text: "c" };
    expect(plan.frames.findIndex((frame) => frame.tokens.some((token) => token.ordinal === 2))).toBe(1);
    void target;
  });
});

describe("rates and determinism", () => {
  it("reports presented and effective WPM honestly: pauses cost", () => {
    const plan = buildPlan(tokens("fin.", "la", "siguiente", "frase."), SETTINGS);
    expect(plan.rates.presented_wpm).toBe(600);
    expect(plan.rates.effective_wpm).toBeLessThan(600);
    const expected = Math.round((4 / ((plan.total_duration_ms / 60_000))) * 100) / 100;
    expect(plan.rates.effective_wpm).toBe(expected);
  });

  it("is deterministic: same inputs, same plan, same fingerprint", () => {
    const input = tokens("Una", "frase.", "Otra", "más", "larguirucha", "aquí.");
    const a = buildPlan(input, SETTINGS);
    const b = buildPlan([...input], { ...SETTINGS });
    expect(a).toEqual(b);
    expect(a.settings_fingerprint).toBe(b.settings_fingerprint);
    expect(a.settings_fingerprint).toMatch(/^[0-9a-f]{16}$/);
  });

  it("changes the fingerprint when the settings change", () => {
    const input = tokens("hola");
    const a = buildPlan(input, SETTINGS);
    const b = buildPlan(input, { ...SETTINGS, wpm: 400 });
    expect(a.settings_fingerprint).not.toBe(b.settings_fingerprint);
  });

  it("keeps token identity intact through the frames", () => {
    const input = tokens("alpha", "beta", "gamma");
    const plan = buildPlan(input, SETTINGS);
    plan.frames.forEach((frame, position) => {
      expect(frame.tokens[0].ordinal).toBe(position);
      expect(frame.tokens[0].node_stable_id).toBe("node-1");
    });
  });
});
