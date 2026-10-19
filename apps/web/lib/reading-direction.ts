/**
 * The reading-direction core (F6-04, ADR 0037 D4, S3).
 *
 * Reading direction belongs to the content, not the UI locale: a document whose language is
 * Arabic, Hebrew, Persian, or Urdu renders RTL. Anything unknown — null, garbage, a UI-only
 * tag — stays LTR; direction is only set on real evidence.
 */

const RTL_PRIMARY_SUBTAGS = new Set(["ar", "he", "fa", "ur"]);

/** Map a BCP-47 tag (or anything) to whether its content reads right-to-left. */
export function isRtlLanguage(tag: string | null | undefined): boolean {
  if (typeof tag !== "string" || tag === "") {
    return false;
  }
  const primary = tag.split("-")[0].toLowerCase();
  return RTL_PRIMARY_SUBTAGS.has(primary);
}
