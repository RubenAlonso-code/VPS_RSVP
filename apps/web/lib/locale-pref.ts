/**
 * The UI-locale preference (F6-04, ADR 0037 D3, S2).
 *
 * The locale lives in its own `rsvp.` key and never touches document metadata — canonical
 * BCP-47 tags stay server-owned. An unknown stored value reads as es (the product's default),
 * and persistence follows the device-id pattern: localStorage when available, in-memory
 * otherwise, with the honest cost that the choice does not survive a reload.
 */
import { CATALOG_LOCALES, type UiLocale } from "./i18n-core";

const LOCALE_KEY = "rsvp.locale";
const DEFAULT_LOCALE: UiLocale = "es";

let memoryLocale: UiLocale | null = null;

function isKnownLocale(value: unknown): value is UiLocale {
  return typeof value === "string" && (CATALOG_LOCALES as readonly string[]).includes(value);
}

/** Read the locale from a storage-shaped object; anything unknown reads as the default. */
export function loadLocaleFrom(storage: Pick<Storage, "getItem">): UiLocale {
  try {
    const raw = storage.getItem(LOCALE_KEY);
    return isKnownLocale(raw) ? raw : DEFAULT_LOCALE;
  } catch {
    return DEFAULT_LOCALE;
  }
}

/** Persist the locale to a storage-shaped object. */
export function saveLocaleTo(locale: UiLocale, storage: Pick<Storage, "setItem">): void {
  storage.setItem(LOCALE_KEY, locale);
}

/** Browser entry point: localStorage when available, in-memory otherwise (ADR 0036 D5 pattern). */
export function loadLocale(): UiLocale {
  try {
    const raw = localStorage.getItem(LOCALE_KEY);
    if (raw !== null) {
      return loadLocaleFrom(localStorage);
    }
  } catch {
    /* fall through to memory */
  }
  return memoryLocale ?? DEFAULT_LOCALE;
}

/** Browser entry point mirroring loadLocale: persist, or keep in memory when storage refuses. */
export function saveLocale(locale: UiLocale): void {
  memoryLocale = locale;
  try {
    saveLocaleTo(locale, localStorage);
  } catch {
    /* memory already holds the value */
  }
}
