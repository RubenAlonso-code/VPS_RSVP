/**
 * Decision tests for the reading-direction core (F6-04, ADR 0037 D4, S3).
 *
 * Reading direction belongs to the content: a document whose language is Arabic, Hebrew,
 * Persian, or Urdu renders RTL regardless of the UI locale. Anything unknown — null, garbage,
 * a UI locale — stays LTR by default; direction is only set on real evidence.
 */
import { describe, expect, it } from "vitest";

import { isRtlLanguage } from "./reading-direction";

describe("reading direction (ADR 0037 D4)", () => {
  it("maps the RTL primary subtags to rtl", () => {
    for (const tag of ["ar", "he", "fa", "ur"]) {
      expect(isRtlLanguage(tag)).toBe(true);
    }
  });

  it("honors regional variants through the primary subtag", () => {
    expect(isRtlLanguage("ar-EG")).toBe(true);
    expect(isRtlLanguage("fa-IR")).toBe(true);
    expect(isRtlLanguage("pt-BR")).toBe(false);
  });

  it("is case-insensitive on script-cased tags", () => {
    expect(isRtlLanguage("AR")).toBe(true);
    expect(isRtlLanguage("HE-IL")).toBe(true);
  });

  it("stays LTR without evidence: null, unknown, or non-language input", () => {
    expect(isRtlLanguage(null)).toBe(false);
    expect(isRtlLanguage(undefined)).toBe(false);
    expect(isRtlLanguage("")).toBe(false);
    expect(isRtlLanguage("en")).toBe(false);
    expect(isRtlLanguage("es-419")).toBe(false);
    expect(isRtlLanguage("not a language")).toBe(false);
  });
});
