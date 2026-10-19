/**
 * Decision tests for the remappable reader-key core (F6-03, ADR 0036 D2/D5).
 *
 * A key binds to at most one action; a stored map that collides cannot express the user's
 * intent, so it is discarded in favor of defaults rather than guessed at. Persistence follows
 * the device-id pattern: localStorage when available, in-memory otherwise.
 */
import { beforeEach, describe, expect, it } from "vitest";

import {
  DEFAULT_KEYMAP,
  READER_ACTIONS,
  actionForKey,
  loadKeymapFrom,
  rebindKeymap,
  sanitizeKeymap,
  saveKeymapTo,
  type ReaderKeyAction,
} from "./reader-keys";

const mapStorage = () => {
  const entries = new Map<string, string>();
  return {
    getItem: (key: string) => entries.get(key) ?? null,
    setItem: (key: string, value: string) => void entries.set(key, value),
  };
};

describe("default keymap (the previously hardcoded behavior)", () => {
  it("binds Space to toggle-play, the arrows to sentence seek, and adds the maqueta's keys", () => {
    expect(DEFAULT_KEYMAP).toEqual({
      "toggle-play": " ",
      "seek-forward": "ArrowRight",
      "seek-back": "ArrowLeft",
      "speed-up": "ArrowUp",
      "speed-down": "ArrowDown",
      "open-traditional": "t",
    });
  });

  it("exposes exactly the six reader actions", () => {
    expect(READER_ACTIONS).toEqual([
      "toggle-play",
      "seek-forward",
      "seek-back",
      "speed-up",
      "speed-down",
      "open-traditional",
    ]);
  });

  it("backfills the new actions into a stored map from before them (F8-01 D5)", () => {
    const map = sanitizeKeymap({ "toggle-play": "Enter" });
    expect(map["toggle-play"]).toBe("Enter");
    expect(map["speed-up"]).toBe("ArrowUp");
    expect(map["open-traditional"]).toBe("t");
  });

  it("resolves an event key to its action, or nothing for unmatched keys", () => {
    expect(actionForKey(" ", DEFAULT_KEYMAP)).toBe("toggle-play");
    expect(actionForKey("ArrowRight", DEFAULT_KEYMAP)).toBe("seek-forward");
    expect(actionForKey("j", DEFAULT_KEYMAP)).toBeNull();
  });
});

describe("sanitizing a stored map on load", () => {
  it("backfills missing actions with their defaults", () => {
    expect(sanitizeKeymap({ "toggle-play": "Enter" })).toEqual({
      "toggle-play": "Enter",
      "seek-forward": "ArrowRight",
      "seek-back": "ArrowLeft",
      "speed-up": "ArrowUp",
      "speed-down": "ArrowDown",
      "open-traditional": "t",
    });
  });

  it("discards a colliding map wholesale: it cannot express intent", () => {
    expect(sanitizeKeymap({ "toggle-play": "ArrowRight" })).toEqual(DEFAULT_KEYMAP);
  });

  it("discards invalid entries: non-strings and unknown actions never reach the map", () => {
    const broken = {
      "toggle-play": 3,
      "seek-forward": "Enter",
      eject: "F12",
    } as unknown as Record<ReaderKeyAction | string, unknown>;
    expect(sanitizeKeymap(broken)).toEqual({
      ...DEFAULT_KEYMAP,
      "seek-forward": "Enter",
    });
  });

  it("returns defaults for garbage input", () => {
    expect(sanitizeKeymap(null)).toEqual(DEFAULT_KEYMAP);
    expect(sanitizeKeymap("not a map")).toEqual(DEFAULT_KEYMAP);
  });
});

describe("rebinding", () => {
  it("accepts a rebind onto a free key", () => {
    const result = rebindKeymap(DEFAULT_KEYMAP, "toggle-play", "Enter");
    expect(result).toEqual({
      ok: true,
      map: { ...DEFAULT_KEYMAP, "toggle-play": "Enter" },
    });
  });

  it("rejects a rebind onto a taken key and names the conflicting action", () => {
    const result = rebindKeymap(DEFAULT_KEYMAP, "toggle-play", "ArrowRight");
    expect(result).toEqual({ ok: false, conflict: "seek-forward" });
  });
});

describe("persistence (ADR 0036 D5)", () => {
  let storage: ReturnType<typeof mapStorage>;

  beforeEach(() => {
    storage = mapStorage();
  });

  it("round-trips a sanitized map through storage", () => {
    const result = rebindKeymap(DEFAULT_KEYMAP, "seek-back", "p");
    if (!result.ok) throw new Error("rebind onto a free key should succeed");
    saveKeymapTo(result.map, storage);
    expect(loadKeymapFrom(storage)).toEqual({
      ...DEFAULT_KEYMAP,
      "seek-back": "p",
    });
  });

  it("reads defaults when storage is empty", () => {
    expect(loadKeymapFrom(storage)).toEqual(DEFAULT_KEYMAP);
  });

  it("re-sanitizes what storage returns: a tampered map cannot collide", () => {
    storage.setItem("rsvp.reader_keymap.v1", JSON.stringify({ "toggle-play": "ArrowRight" }));
    expect(loadKeymapFrom(storage)).toEqual(DEFAULT_KEYMAP);
  });
});
