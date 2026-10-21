/**
 * Public surface of the deterministic RSVP timing engine (package F3-02).
 */

export { PLAN_VERSION, buildPlan, baseDurationMs, settingsFingerprint, frameIndexForToken, nextSentenceBoundaryFrame, rebuildPlanSegment } from "./timing";
export { POLICY_VERSION, orpCharIndex, isSentenceEnd, isCommaLike, isUrlLike } from "./orp";
export { SUPPORT_LEVELS, supportLevel, type SupportLevel } from "./policy";
export {
  TimingConfigError,
  type FrameReason,
  type PlanRates,
  type TimingFrame,
  type TimingPlan,
  type TimingSettings,
  type TimingToken,
} from "./plan";
