/**
 * Decision tests for the i18n core (F6-04, ADR 0037 D2/D4, S1/S4).
 *
 * A typed catalog with an explicit fallback chain (locale → es), {name} interpolation, plural
 * selection through the platform's Intl.PluralRules, and the ar-XB RTL pseudo-locale that
 * transforms the English catalog into wrapped, accented text.
 */
import { describe, expect, it } from "vitest";

import { CATALOG_LOCALES, PSEUDO_LOCALE, t, type UiLocale } from "./i18n-core";

describe("catalog shape (S1)", () => {
  it("ships exactly es, en, and the pseudo-locale", () => {
    expect(CATALOG_LOCALES).toEqual(["es", "en", PSEUDO_LOCALE]);
  });

  it("resolves a simple message per locale", () => {
    expect(t("es", "library.uploadButton")).toBe("Subir documento");
    expect(t("en", "library.uploadButton")).toBe("Upload document");
  });

  it("interpolates {name} placeholders", () => {
    expect(t("en", "library.documentCount", { count: 3 })).toBe("3 documents");
    expect(t("es", "library.documentCount", { count: 3 })).toBe("3 documentos");
  });

  it("falls back to es for a key missing in the requested locale", () => {
    // "reader.orpStill" exists only in the es catalog: the core must fall back rather than
    // render a raw key.
    expect(t("en", "reader.orpStill")).toBe("Pivote en reposo");
  });
});

describe("plurals via Intl.PluralRules (S1)", () => {
  it("selects the plural form per count", () => {
    expect(t("en", "library.documentCount", { count: 1 })).toBe("1 document");
    expect(t("en", "library.documentCount", { count: 3 })).toBe("3 documents");
  });
});

describe("ar-XB pseudo-locale (S4)", () => {
  it("transforms messages into wrapped, accented text", () => {
    const message = t(PSEUDO_LOCALE, "library.uploadButton");
    expect(message).toMatch(/^\[\[†/);
    expect(message).toMatch(/‡\]\]\]$/);
    expect(message).not.toBe(t("es", "library.uploadButton"));
  });

  it("keeps interpolation working under the transform", () => {
    expect(t(PSEUDO_LOCALE, "library.documentCount", { count: 2 })).toContain("2");
  });
});

describe("locale typing", () => {
  it("rejects an unknown locale at the type level and falls back at runtime", () => {
    const rogue = "de" as unknown as UiLocale;
    expect(t(rogue, "library.uploadButton")).toBe("Subir documento");
  });
});
