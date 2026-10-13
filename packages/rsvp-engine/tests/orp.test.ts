/**
 * ORP selection and the versioned adjustment tables (package F3-02).
 *
 * Unit tests for the recognition-point table, the punctuation/abbreviation policy, and the
 * multilingual guarantees (code-point, not UTF-16, counting).
 */

import { describe, expect, it } from "vitest";

import { isCommaLike, isSentenceEnd, isUrlLike, orpCharIndex } from "../src/orp";

describe("orpCharIndex", () => {
  it("follows the saturating table", () => {
    expect(orpCharIndex("a")).toBe(0);
    expect(orpCharIndex("de")).toBe(1);
    expect(orpCharIndex("casas")).toBe(1);
    expect(orpCharIndex("palabra")).toBe(2);
    expect(orpCharIndex("instituciones")).toBe(3); // 13 code points
    expect(orpCharIndex("extraordinariamente")).toBe(4);
    expect(orpCharIndex("incomprensibilisimamente")).toBe(4); // saturates
  });

  it("counts code points, not UTF-16 units (multilingual by construction)", () => {
    // "ñ" is one code point (1 UTF-16 unit) — both agree — but "𝕏" is 2 UTF-16 units, 1 code point.
    expect(orpCharIndex("ñ")).toBe(0);
    expect(orpCharIndex("niño")).toBe(1);
    expect(orpCharIndex("𝕏y")).toBe(1); // 2 code points → index 1
  });
});

describe("isSentenceEnd", () => {
  it("ends on terminal punctuation", () => {
    expect(isSentenceEnd("fin.")).toBe(true);
    expect(isSentenceEnd("¿qué?")).toBe(true);
    expect(isSentenceEnd("¡no!")).toBe(true);
    expect(isSentenceEnd("espera…")).toBe(true);
  });

  it("does not end after digits: decimals and dates are one breath", () => {
    expect(isSentenceEnd("3.14")).toBe(false);
    expect(isSentenceEnd("12.10.2026")).toBe(false);
    expect(isSentenceEnd("1,5.")).toBe(false);
  });

  it("does not end on versioned abbreviations", () => {
    expect(isSentenceEnd("Dr.")).toBe(false);
    expect(isSentenceEnd("etc.")).toBe(false);
    expect(isSentenceEnd("vs.")).toBe(false);
    expect(isSentenceEnd("Aprox.")).toBe(false);
  });

  it("does not end on commas, colons, or plain words", () => {
    expect(isSentenceEnd("palabra,")).toBe(false);
    expect(isSentenceEnd("así:")).toBe(false);
    expect(isSentenceEnd("palabra")).toBe(false);
  });
});

describe("isCommaLike", () => {
  it("catches comma-like pauses", () => {
    expect(isCommaLike("sin embargo,")).toBe(true);
    expect(isCommaLike("nota:")).toBe(true);
    expect(isCommaLike("además;")).toBe(true);
    expect(isCommaLike("fin.")).toBe(false);
  });
});

describe("isUrlLike", () => {
  it("recognizes URLs and bare domains", () => {
    expect(isUrlLike("https://example.invalid/ruta?q=1")).toBe(true);
    expect(isUrlLike("www.example.org")).toBe(true);
    expect(isUrlLike("example.dev")).toBe(true);
    expect(isUrlLike("palabra.es" )).toBe(true);
    expect(isUrlLike("casa")).toBe(false);
    expect(isUrlLike("3.14")).toBe(false);
  });
});
