/**
 * The linguistic support-level registry (F6-04, ADR 0037 D5, S5).
 *
 * A language may be UI-supported before its RSVP timing model is validated (the plan's risk
 * note), so the level is an explicit, visible property — never an assumption. The mapping is
 * conservative: only languages whose model actually went through calibration are validated; the
 * level labels, it never blocks.
 */

export const SUPPORT_LEVELS = ["validated", "experimental", "unsupported"] as const;

export type SupportLevel = (typeof SUPPORT_LEVELS)[number];

const VALIDATED = new Set(["es"]);
const EXPERIMENTAL = new Set(["en"]);

/** Map a BCP-47 tag (or anything) to its timing-model support level, by primary subtag. */
export function supportLevel(language: string | null | undefined): SupportLevel {
  if (typeof language !== "string" || language === "") {
    return "unsupported";
  }
  const primary = language.split("-")[0].toLowerCase();
  if (VALIDATED.has(primary)) {
    return "validated";
  }
  if (EXPERIMENTAL.has(primary)) {
    return "experimental";
  }
  return "unsupported";
}
