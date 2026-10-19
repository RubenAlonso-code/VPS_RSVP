/**
 * The UI-locale switch (F6-04, ADR 0037 D3/D4, S2/S4).
 *
 * Offers the catalog locales under stable display names; the pseudo-locale is explicit about
 * being a test device, not a real translation. Changing it persists locally and re-renders
 * every consumer of useUiLocale.
 */
import { CATALOG_LOCALES, PSEUDO_LOCALE, type UiLocale } from "@/lib/i18n-core";
import { useUiLocale } from "@/lib/ui-locale";

const LOCALE_LABELS: Record<UiLocale, string> = {
  es: "Español",
  en: "English",
  [PSEUDO_LOCALE]: "Pseudo-RTL (ar-XB)",
};

export function LocaleSelector() {
  const { locale, setLocale } = useUiLocale();
  return (
    <label className="rsvp-locale-selector">
      <select
        value={locale}
        onChange={(event) => setLocale(event.target.value as UiLocale)}
        aria-label="Idioma de la interfaz"
      >
        {CATALOG_LOCALES.map((value) => (
          <option key={value} value={value}>
            {LOCALE_LABELS[value]}
          </option>
        ))}
      </select>
    </label>
  );
}
