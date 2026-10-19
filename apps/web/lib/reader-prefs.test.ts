/**
 * Decision tests for the reading-preference cores (F6-03, ADR 0036 D3/D4/D5).
 *
 * High contrast and font scale are local preferences in their own `rsvp.` namespace: a missing
 * or invalid stored value reads as the default, and persistence follows the device-id pattern
 * (localStorage when available, in-memory otherwise).
 */
import { describe, expect, it } from "vitest";

import {
  FONT_SCALES,
  DEFAULT_FONT_SCALE,
  loadContrastFrom,
  loadFontScaleFrom,
  normalizeFontScale,
  saveContrastTo,
  saveFontScaleTo,
} from "./reader-prefs";

const mapStorage = () => {
  const entries = new Map<string, string>();
  return {
    getItem: (key: string) => entries.get(key) ?? null,
    setItem: (key: string, value: string) => void entries.set(key, value),
  };
};

describe("font scale (ADR 0036 D4)", () => {
  it("offers exactly the four supported scales with 1 as the default", () => {
    expect(FONT_SCALES).toEqual([0.75, 1, 1.25, 1.5]);
    expect(DEFAULT_FONT_SCALE).toBe(1);
  });

  it("normalizes an arbitrary number to the nearest supported scale", () => {
    expect(normalizeFontScale(0.8)).toBe(0.75);
    expect(normalizeFontScale(1.3)).toBe(1.25);
    expect(normalizeFontScale(2)).toBe(1.5);
  });

  it("round-trips through storage and reads defaults when empty or invalid", () => {
    const storage = mapStorage();
    expect(loadFontScaleFrom(storage)).toBe(DEFAULT_FONT_SCALE);
    saveFontScaleTo(1.25, storage);
    expect(loadFontScaleFrom(storage)).toBe(1.25);
    storage.setItem("rsvp.font_scale", "garbage");
    expect(loadFontScaleFrom(storage)).toBe(DEFAULT_FONT_SCALE);
  });
});

describe("high contrast (ADR 0036 D3)", () => {
  it("reads false when storage is empty", () => {
    expect(loadContrastFrom(mapStorage())).toBe(false);
  });

  it("round-trips an explicit toggle and reads a non-boolean as false", () => {
    const storage = mapStorage();
    saveContrastTo(true, storage);
    expect(loadContrastFrom(storage)).toBe(true);
    saveContrastTo(false, storage);
    expect(loadContrastFrom(storage)).toBe(false);
    storage.setItem("rsvp.high_contrast", "yes");
    expect(loadContrastFrom(storage)).toBe(false);
  });
});
