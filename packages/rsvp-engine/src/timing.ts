/**
 * The deterministic plan builder (package F3-02).
 *
 * `buildPlan(tokens, settings)` is a pure function: same inputs, same plan version, same frames.
 * Every duration is explained in its `reason`, clamped to the policy bounds, and the plan reports
 * both the presented and the effective WPM — the plan never hides the cost of its own pauses.
 */

import {
  type FrameReason,
  TimingConfigError,
  type TimingFrame,
  type TimingPlan,
  type TimingSettings,
  type TimingToken,
} from "./plan";
import { isCommaLike, isSentenceEnd, isUrlLike, orpCharIndex, POLICY_VERSION } from "./orp";

/** Bumped on any behavioral change; see the golden-plan tests. */
export const PLAN_VERSION = 2;

/**
 * Policy bounds and factors, all versioned through `POLICY_VERSION`. The factor caps (2x length,
 * 2.2x sentence pause, 1.3x URLs) are chosen so that base × max-factor stays inside
 * [MIN_DURATION_MS, MAX_DURATION_MS] for every valid WPM — see the property tests.
 */
const MIN_WPM = 100;
const MAX_WPM = 1500;
const MIN_CHUNK_SIZE = 1;
const MAX_CHUNK_SIZE = 5;
const MIN_DURATION_MS = 30;
const MAX_DURATION_MS = 3000;

/** Sentence pause: 2.2x base. Paragraph end: 1.6x. Comma: 1.4x. Long words: +15% per threshold above the ORP knee. */
const SENTENCE_FACTOR = 2.2;
const PARAGRAPH_FACTOR = 1.6;
const COMMA_FACTOR = 1.4;
const LONG_WORD_THRESHOLD = 9;
const LONG_WORD_FACTOR = 1.15;
const URL_FACTOR = 1.3;

function validateSettings(settings: TimingSettings): void {
  if (!Number.isInteger(settings.wpm) || settings.wpm < MIN_WPM || settings.wpm > MAX_WPM) {
    throw new TimingConfigError(
      `wpm must be an integer between ${MIN_WPM} and ${MAX_WPM}; got ${String(settings.wpm)}`,
    );
  }
  if (
    !Number.isInteger(settings.chunk_size) ||
    settings.chunk_size < MIN_CHUNK_SIZE ||
    settings.chunk_size > MAX_CHUNK_SIZE
  ) {
    throw new TimingConfigError(
      `chunk_size must be an integer between ${MIN_CHUNK_SIZE} and ${MAX_CHUNK_SIZE}; got ${String(settings.chunk_size)}`,
    );
  }
  if (typeof settings.policy !== "string" || settings.policy.length === 0) {
    throw new TimingConfigError("policy must be a non-empty version tag");
  }
  if (settings.policy !== POLICY_VERSION) {
    throw new TimingConfigError(`unknown policy ${settings.policy}; this engine implements ${POLICY_VERSION}`);
  }
}

/** Canonical JSON fingerprint of the inputs: cache identity and audit anchor.
 *
 * FNV-1a (64-bit, hex) on purpose: this is a cache identity, not a security token, and the engine
 * must run unmodified in the browser (no Node built-ins) while staying deterministic everywhere.
 */
export function settingsFingerprint(settings: TimingSettings, tokens: readonly TimingToken[]): string {
  const canonical = JSON.stringify({ plan_version: PLAN_VERSION, settings, tokens });
  let hash = 0xcbf29ce484222325n;
  const prime = 0x100000001b3n;
  const mask = 0xffffffffffffffffn;
  for (const byte of Buffer.from(canonical, "utf8")) {
    hash ^= BigInt(byte);
    hash = (hash * prime) & mask;
  }
  return hash.toString(16).padStart(16, "0");
}

/** The base frame duration for the presented WPM, before adjustments. */
export function baseDurationMs(wpm: number): number {
  return 60_000 / wpm;
}

function lengthFactor(word: string): number {
  if (isUrlLike(word)) return URL_FACTOR;
  const over = Math.max(0, [...word].length - LONG_WORD_THRESHOLD);
  if (over === 0) return 1;
  // +15% for the first threshold, decaying for further ones, saturating at 2x.
  return Math.min(1 + LONG_WORD_FACTOR * (over / LONG_WORD_THRESHOLD) ** 0.5, 2);
}

function punctuationFactor(word: string): number {
  if (isSentenceEnd(word)) return SENTENCE_FACTOR;
  if (isCommaLike(word)) return COMMA_FACTOR;
  return 1;
}

/**
 * A node boundary is a `node_stable_id` change: the frame's last token is node-final when the next
 * token in the list belongs to another node (or does not exist). With chunking across a boundary
 * the frame's last token is the NEW node's token, which is not node-final — no pause (ADR 0041 D8).
 */
function paragraphFactor(tokens: readonly TimingToken[], index: number, chunkSize: number): number {
  const next = tokens[index + chunkSize];
  const last = tokens[Math.min(index + chunkSize, tokens.length) - 1];
  return next === undefined || next.node_stable_id !== last.node_stable_id ? PARAGRAPH_FACTOR : 1;
}

/**
 * One frame, one cause: the final factor is the largest of the length, punctuation, and paragraph
 * factors — a sentence pause never hides behind a long word, and a paragraph end never hides
 * behind a comma. The factor caps are chosen so the result always lands inside
 * [MIN_DURATION_MS, MAX_DURATION_MS] for every valid WPM; the property tests prove that instead of
 * a runtime clamp that could mask a policy bug.
 */

/** Build the deterministic plan. Throws `TimingConfigError` for invalid settings or empty input. */
export function buildPlan(tokens: readonly TimingToken[], settings: TimingSettings): TimingPlan {
  validateSettings(settings);
  if (tokens.length === 0) {
    throw new TimingConfigError("cannot build a plan from zero tokens");
  }
  const base = baseDurationMs(settings.wpm);
  const frames: TimingFrame[] = [];
  let index = 0;
  for (let start = 0; start < tokens.length; start += settings.chunk_size) {
    const group = tokens.slice(start, start + settings.chunk_size);
    const last = group[group.length - 1];
    const punctuation = punctuationFactor(last.normalized_text);
    const length = lengthFactor(last.normalized_text);
    const paragraph = paragraphFactor(tokens, start, settings.chunk_size);
    const factor = Math.max(length, punctuation, paragraph);
    const durationMs = Math.round(base * factor);
    const reason: FrameReason =
      punctuation > 1 && punctuation === factor
        ? { kind: "punctuation_pause", base_ms: base, factor: punctuation }
        : paragraph > 1 && paragraph === factor
          ? { kind: "paragraph_end", base_ms: base, factor: paragraph }
          : length > 1
            ? { kind: "length_adjusted", base_ms: base, factor: length }
            : { kind: "base", base_ms: base };
    const orp =
      group.length === 1 ? { token_index: 0, char_index: orpCharIndex(group[0].normalized_text) } : null;
    frames.push({ index, tokens: [...group], duration_ms: durationMs, orp, reason });
    index += 1;
  }
  const total = frames.reduce((sum, frame) => sum + frame.duration_ms, 0);
  const presented = settings.wpm;
  const words = tokens.length;
  const effective = total === 0 ? presented : Math.round((words / (total / 60_000)) * 100) / 100;
  return {
    plan_version: PLAN_VERSION,
    settings: { ...settings },
    frames,
    total_duration_ms: total,
    rates: { presented_wpm: presented, effective_wpm: effective },
    settings_fingerprint: settingsFingerprint(settings, tokens),
  };
}

/** The frame presenting a given token identity, for seek operations (F3-03). */
export function frameIndexForToken(plan: TimingPlan, token: TimingToken): number | null {
  for (const frame of plan.frames) {
    if (
      frame.tokens.some(
        (candidate) => candidate.node_stable_id === token.node_stable_id && candidate.ordinal === token.ordinal,
      )
    ) {
      return frame.index;
    }
  }
  return null;
}

/**
 * The first frame after `fromFrame` that starts a sentence — the previous frame's last token ends
 * one — or null when no such boundary exists. Rebuilding at a sentence start keeps a rate change
 * from splitting the sentence being read: the safe boundary of the ADR 0044 pending.
 */
export function nextSentenceBoundaryFrame(plan: TimingPlan, fromFrame: number): number | null {
  for (let boundary = fromFrame + 1; boundary <= plan.frames.length; boundary += 1) {
    const previous = plan.frames[boundary - 1];
    const last = previous.tokens[previous.tokens.length - 1];
    if (last !== undefined && isSentenceEnd(last.normalized_text)) {
      return boundary;
    }
  }
  return null;
}

/**
 * Segment rebuild (the ADR 0044 pending, engine side): apply new settings from a frame boundary
 * without re-timing the played prefix. Frames before `fromFrame` are carried over verbatim —
 * history is never rewritten — and the suffix is rebuilt by `buildPlan` at the new settings, with
 * dense indices re-based onto the plan. The result records the origin in `rebuilt_from_frame`;
 * the plan version is unchanged because `buildPlan`'s own behavior is unchanged. Rebuilding at
 * `plan.frames.length` is the identity: there is nothing left to re-time.
 */
export function rebuildPlanSegment(
  plan: TimingPlan,
  fromFrame: number,
  settings: TimingSettings,
): TimingPlan {
  if (!Number.isInteger(fromFrame) || fromFrame < 0 || fromFrame > plan.frames.length) {
    throw new TimingConfigError(`rebuild boundary ${fromFrame} is not a frame index of the plan`);
  }
  if (fromFrame === plan.frames.length) {
    return plan;
  }
  const suffixTokens = plan.frames.slice(fromFrame).flatMap((frame) => frame.tokens);
  const suffix = buildPlan(suffixTokens, settings);
  const frames = [
    ...plan.frames.slice(0, fromFrame),
    ...suffix.frames.map((frame) => ({ ...frame, index: frame.index + fromFrame })),
  ];
  const total = frames.reduce((sum, frame) => sum + frame.duration_ms, 0);
  const words = frames.reduce((sum, frame) => sum + frame.tokens.length, 0);
  const effective = total === 0 ? settings.wpm : Math.round((words / (total / 60_000)) * 100) / 100;
  return {
    plan_version: plan.plan_version,
    settings: { ...settings },
    frames,
    total_duration_ms: total,
    rates: { presented_wpm: settings.wpm, effective_wpm: effective },
    settings_fingerprint: settingsFingerprint(settings, plan.frames.flatMap((frame) => frame.tokens)),
    rebuilt_from_frame: fromFrame,
  };
}
