/**
 * Support-level registry tests (F6-04, ADR 0037 D5, S5).
 *
 * A language may be UI-supported before its RSVP linguistic model is validated (the plan's risk
 * note), so the support level is an explicit, visible property — never an assumption. The
 * mapping is conservative: only languages whose timing model actually went through calibration
 * are validated; the level labels, it never blocks.
 */
import { describe, expect, it } from "vitest";

import { SUPPORT_LEVELS, supportLevel } from "../src/policy";

describe("support-level registry (ADR 0037 D5)", () => {
  it("exposes exactly the three levels", () => {
    expect(SUPPORT_LEVELS).toEqual(["validated", "experimental", "unsupported"]);
  });

  it("validates only the language the timing model was calibrated for", () => {
    expect(supportLevel("es")).toBe("validated");
    expect(supportLevel("es-419")).toBe("validated");
  });

  it("marks the second UI locale experimental: UI-supported, model not validated", () => {
    expect(supportLevel("en")).toBe("experimental");
    expect(supportLevel("en-GB")).toBe("experimental");
  });

  it("is honest about everything else: unknown, UI-only, or garbage is unsupported", () => {
    expect(supportLevel("de")).toBe("unsupported");
    expect(supportLevel("ar")).toBe("unsupported");
    expect(supportLevel(null)).toBe("unsupported");
    expect(supportLevel(undefined)).toBe("unsupported");
    expect(supportLevel("")).toBe("unsupported");
    expect(supportLevel("not a language")).toBe("unsupported");
  });

  it("is case-insensitive on the primary subtag", () => {
    expect(supportLevel("ES")).toBe("validated");
    expect(supportLevel("En")).toBe("experimental");
  });
});
