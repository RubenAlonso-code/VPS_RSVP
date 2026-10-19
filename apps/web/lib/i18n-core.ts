/**
 * The i18n core (F6-04, ADR 0037 D2/D4, S1/S4).
 *
 * A typed ICU-lite catalog: `{name}` placeholders, plurals selected through the platform's
 * `Intl.PluralRules`, and an explicit fallback chain — the requested locale, then es. The
 * pseudo-locale `ar-XB` (the Chrome convention) resolves against the English catalog and
 * transforms every message into wrapped, accented text, so pseudo-localization and RTL visual
 * checks share one switch.
 */

export const PSEUDO_LOCALE = "ar-XB";

export const CATALOG_LOCALES = ["es", "en", PSEUDO_LOCALE] as const;

export type UiLocale = (typeof CATALOG_LOCALES)[number];

/** Plural-message categories, selected per locale by Intl.PluralRules. */
type PluralMessage = { one?: string; other?: string } & Record<string, string | undefined>;

const es = {
  "library.uploadButton": "Subir documento",
  "library.documentCount": { one: "{count} documento", other: "{count} documentos" },
  "reader.frameStatus": "Fotograma {current} / {total} · {wpm} ppm presentadas",
  "reader.orpStill": "Pivote en reposo",
} as const;

type MessageKey = keyof typeof es;
type Message = string | PluralMessage;

const en: Partial<Record<MessageKey, Message>> = {
  "library.uploadButton": "Upload document",
  "library.documentCount": { one: "{count} document", other: "{count} documents" },
  "reader.frameStatus": "Frame {current} / {total} · {wpm} wpm presented",
};

const CATALOGS: Partial<Record<UiLocale, Partial<Record<MessageKey, Message>>>> = { es, en };

const PSEUDO_PREFIX = "[[†";
const PSEUDO_SUFFIX = "‡]]]";

function accent(text: string): string {
  return text
    .replaceAll("a", "á")
    .replaceAll("e", "é")
    .replaceAll("i", "í")
    .replaceAll("o", "ó")
    .replaceAll("u", "ú");
}

function resolveTemplate(locale: UiLocale, key: MessageKey): Message {
  const catalog = locale === PSEUDO_LOCALE ? CATALOGS.en : CATALOGS[locale];
  return catalog?.[key] ?? es[key];
}

function interpolate(template: string, params: Record<string, unknown>): string {
  return template.replaceAll(/\{(\w+)\}/g, (_match, name: string) => String(params[name]));
}

function pluralCategory(locale: UiLocale, count: number): string {
  // The pseudo-locale transforms text, not grammar: select plurals as English.
  return new Intl.PluralRules(locale === PSEUDO_LOCALE ? "en" : locale).select(count);
}

/**
 * Resolve a message for a locale. Missing keys in the requested locale fall back to es; a
 * missing count in a plural message falls back to the "other" form.
 */
export function t(
  locale: UiLocale,
  key: MessageKey,
  params: Record<string, unknown> = {},
): string {
  const raw = resolveTemplate(locale, key);
  const template =
    typeof raw === "string"
      ? raw
      : (raw[pluralCategory(locale, Number(params.count))] ?? raw.other ?? "");
  const message = interpolate(template, params);
  return locale === PSEUDO_LOCALE ? `${PSEUDO_PREFIX}${accent(message)}${PSEUDO_SUFFIX}` : message;
}
