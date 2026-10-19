/**
 * The reading-preference cores: font scale and high contrast (F6-03, ADR 0036 D3/D4/D5).
 *
 * Both live in their own `rsvp.` namespace — structurally separate from adaptation data.
 * A missing or invalid stored value reads as the default, and persistence follows the
 * device-id pattern: localStorage when available, in-memory otherwise, with the honest cost
 * that the preference does not survive a reload.
 */

export const FONT_SCALES = [0.75, 1, 1.25, 1.5] as const;

export type FontScale = (typeof FONT_SCALES)[number];

export const DEFAULT_FONT_SCALE: FontScale = 1;

const FONT_SCALE_KEY = "rsvp.font_scale";
const CONTRAST_KEY = "rsvp.high_contrast";

/** Snap an arbitrary number to the nearest supported scale (ties round up); non-finite
 * numbers (NaN, Infinity) are invalid and read as the default. */
export function normalizeFontScale(value: number): FontScale {
  if (!Number.isFinite(value)) {
    return DEFAULT_FONT_SCALE;
  }
  let nearest: FontScale = FONT_SCALES[0];
  let best = Number.POSITIVE_INFINITY;
  for (const candidate of FONT_SCALES) {
    const distance = Math.abs(candidate - value);
    if (distance < best) {
      best = distance;
      nearest = candidate;
    }
  }
  return nearest;
}

/** Read the font scale from a storage-shaped object; anything invalid reads as the default. */
export function loadFontScaleFrom(storage: Pick<Storage, "getItem">): FontScale {
  try {
    const raw = storage.getItem(FONT_SCALE_KEY);
    if (raw === null) {
      return DEFAULT_FONT_SCALE;
    }
    return normalizeFontScale(Number(raw));
  } catch {
    return DEFAULT_FONT_SCALE;
  }
}

/** Persist the font scale to a storage-shaped object. */
export function saveFontScaleTo(scale: FontScale, storage: Pick<Storage, "setItem">): void {
  storage.setItem(FONT_SCALE_KEY, String(scale));
}

/** Read the manual high-contrast toggle; only an explicit "true" counts. */
export function loadContrastFrom(storage: Pick<Storage, "getItem">): boolean {
  try {
    return storage.getItem(CONTRAST_KEY) === "true";
  } catch {
    return false;
  }
}

/** Persist the manual high-contrast toggle. */
export function saveContrastTo(enabled: boolean, storage: Pick<Storage, "setItem">): void {
  storage.setItem(CONTRAST_KEY, String(enabled));
}

let memoryFontScale: FontScale | null = null;
let memoryContrast: boolean | null = null;

/** Browser entry point: localStorage when available, in-memory otherwise (ADR 0036 D5). */
export function loadFontScale(): FontScale {
  try {
    const raw = localStorage.getItem(FONT_SCALE_KEY);
    if (raw !== null) {
      return loadFontScaleFrom(localStorage);
    }
  } catch {
    /* fall through to memory */
  }
  return memoryFontScale ?? DEFAULT_FONT_SCALE;
}

/** Browser entry point mirroring loadFontScale: persist, or keep in memory when storage refuses. */
export function saveFontScale(scale: FontScale): void {
  memoryFontScale = scale;
  try {
    saveFontScaleTo(scale, localStorage);
  } catch {
    /* memory already holds the value */
  }
}

/** Browser entry point for the contrast toggle: same guarded pattern. */
export function loadContrast(): boolean {
  try {
    const raw = localStorage.getItem(CONTRAST_KEY);
    if (raw !== null) {
      return loadContrastFrom(localStorage);
    }
  } catch {
    /* fall through to memory */
  }
  return memoryContrast ?? false;
}

/** Browser entry point mirroring loadContrast: persist, or keep in memory when storage refuses. */
export function saveContrast(enabled: boolean): void {
  memoryContrast = enabled;
  try {
    saveContrastTo(enabled, localStorage);
  } catch {
    /* memory already holds the value */
  }
}
