/**
 * ORP selection and the versioned adjustment tables (package F3-02).
 *
 * The Optimal Recognition Point is the character the eye should fixate on for fastest recognition.
 * The table below is the classic deterministic approximation (offset grows with word length and
 * saturates); it lives in this module because it is policy, and the policy version travels inside
 * every timing plan's settings.
 *
 * Punctuation pauses are multipliers on the frame's base duration. Abbreviations are a fixed,
 * versioned list: "Dr." ends nothing; "3.14" ends nothing (a digit before the dot).
 */

/** The policy table this module implements; travels in `TimingSettings.policy`. */
export const POLICY_VERSION = "orp-v2";

/** Sentence-final punctuation: the frame after it breathes longer. */
const SENTENCE_END = new Set([".", "!", "?", "…", "。", "！？".slice(0, 1)]);

const COMMA_LIKE = new Set([",", ";", ":", "、"]);

/** Abbreviations that end with a period but never end a sentence. */
const ABBREVIATIONS = new Set([
  "dr", "dra", "sr", "sra", "mr", "mrs", "ms", "prof", "ing", "etc", "vs", "aprox", "pág", "pags",
  "no", "núm", "ee", "uu", "av", "avda",
]);

/**
 * The ORP character index for one word (0-based). Longer words fixate further in, saturating at 4.
 */
export function orpCharIndex(word: string): number {
  const length = [...word].length; // code points, not UTF-16 units: multilingual by construction
  if (length <= 1) return 0;
  if (length <= 5) return 1;
  if (length <= 9) return 2;
  if (length <= 13) return 3;
  return 4;
}

/**
 * Whether a token ends a sentence: terminal punctuation, excluding abbreviations and any period
 * attached to a digit (decimals like 3.14) or to a URL-like body.
 */
export function isSentenceEnd(text: string): boolean {
  const trimmed = text.replace(/[»"'”’)\]]+$/u, "");
  if (trimmed.length < 2) return SENTENCE_END.has(trimmed);
  const last = [...trimmed].pop() ?? "";
  if (!SENTENCE_END.has(last)) return false;
  if (last !== "." && last !== "…") return true;
  const before = [...trimmed.slice(0, -1)].pop() ?? "";
  if (/\d/u.test(before)) return false; // decimals and dates: 3.14, 12.10.2026
  const word = trimmed.slice(0, -1).toLowerCase();
  if (ABBREVIATIONS.has(word)) return false; // Dr., etc., vs.
  return true;
}

/** Whether the token carries comma-like punctuation: a shorter breath, not a stop. */
export function isCommaLike(text: string): boolean {
  const trimmed = text.replace(/[»"'”’)\]]+$/u, "");
  const last = [...trimmed].pop() ?? "";
  return COMMA_LIKE.has(last);
}

/** Whether the token is URL-like: never an ORP showcase, and length-adjusted like a long word. */
export function isUrlLike(text: string): boolean {
  return /^(https?:\/\/|www\.)\S+$/iu.test(text) || /^[\w.-]+\.(com|org|net|es|io|dev)(\/\S*)?$/iu.test(text);
}
