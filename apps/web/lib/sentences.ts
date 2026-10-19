/**
 * Sentence semantics over the timing plan (F8-01, ADR 0041 D5).
 *
 * Sentences derive from the plan's own frames using the engine's `isSentenceEnd` — one tokenizer,
 * the engine's. A sentence starts at frame 0 and at every frame that follows a sentence-ending
 * frame. Navigation mirrors the maqueta: backward lands on the current sentence's start unless we
 * are at (or one frame past) it, then it lands on the previous sentence's start; forward lands on
 * the next sentence's start and stays put inside the last sentence.
 */

import { isSentenceEnd, type TimingPlan } from "@rsvp/rsvp-engine";

/** Frame indices where a sentence starts, ascending. */
export function sentenceStartFrames(plan: TimingPlan): number[] {
  const starts: number[] = [];
  for (let index = 0; index < plan.frames.length; index += 1) {
    if (index === 0) {
      starts.push(0);
      continue;
    }
    const previous = plan.frames[index - 1];
    const lastToken = previous.tokens[previous.tokens.length - 1];
    if (lastToken !== undefined && isSentenceEnd(lastToken.normalized_text)) {
      starts.push(index);
    }
  }
  return starts;
}

/** The start frame of the sentence containing `index`. */
function sentenceStartFor(starts: number[], index: number): number {
  let start = 0;
  for (const candidate of starts) {
    if (candidate > index) {
      break;
    }
    start = candidate;
  }
  return start;
}

/** The frame range [start, end) of the sentence containing `index`, end-exclusive. */
export function currentSentenceRange(plan: TimingPlan, index: number): [number, number] {
  const starts = sentenceStartFrames(plan);
  const start = sentenceStartFor(starts, index);
  const position = starts.indexOf(start);
  const end = position < starts.length - 1 ? starts[position + 1] : plan.frames.length;
  return [start, end];
}

/** Backward navigation: the sentence's own start, or the previous sentence when already there. */
export function previousSentenceFrame(plan: TimingPlan, index: number): number {
  const starts = sentenceStartFrames(plan);
  const start = sentenceStartFor(starts, index);
  if (index - start > 1) {
    return start;
  }
  const position = starts.indexOf(start);
  return position > 0 ? starts[position - 1] : start;
}

/** Forward navigation: the next sentence's start, clamped to the current position at the end. */
export function nextSentenceFrame(plan: TimingPlan, index: number): number {
  const starts = sentenceStartFrames(plan);
  const start = sentenceStartFor(starts, index);
  const position = starts.indexOf(start);
  return position < starts.length - 1 ? starts[position + 1] : index;
}
