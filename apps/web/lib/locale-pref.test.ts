/**
 * Decision tests for the UI-locale preference (F6-04, ADR 0037 D3, S2).
 *
 * The UI locale lives in its own `rsvp.` key and never touches document metadata. A missing or
 * invalid stored value reads as es (the product's default), and persistence follows the
 * device-id pattern: localStorage when available, in-memory otherwise.
 */
import { describe, expect, it } from "vitest";

import { loadLocaleFrom, loadLocale, saveLocale, saveLocaleTo } from "./locale-pref";

const mapStorage = () => {
  const entries = new Map<string, string>();
  return {
    getItem: (key: string) => entries.get(key) ?? null,
    setItem: (key: string, value: string) => void entries.set(key, value),
  };
};

describe("locale preference (ADR 0037 D3)", () => {
  it("reads es when storage is empty", () => {
    expect(loadLocaleFrom(mapStorage())).toBe("es");
  });

  it("round-trips an explicit choice and reads an unknown locale as es", () => {
    const storage = mapStorage();
    saveLocaleTo("en", storage);
    expect(loadLocaleFrom(storage)).toBe("en");
    storage.setItem("rsvp.locale", "de");
    expect(loadLocaleFrom(storage)).toBe("es");
  });

  it("survives a throwing store through the in-memory fallback", () => {
    const throwing = {
      getItem: () => {
        throw new Error("denied");
      },
      setItem: () => {
        throw new Error("denied");
      },
    };
    // The browser wrappers are guarded: save falls back to memory, load reads it back.
    saveLocale("en");
    expect(loadLocale()).toBe("en");
    expect(loadLocaleFrom(throwing)).toBe("es");
  });
});
