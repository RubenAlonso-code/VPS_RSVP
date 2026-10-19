/**
 * The UI-locale React surface (F6-04, ADR 0037 D3, S2).
 *
 * One provider at the shell root; consumers read the locale and a setter that persists through
 * the locale-pref core. The provider holds no document state — the UI locale never touches
 * document metadata (S2).
 */
import { createContext, useCallback, useContext, useState, type ReactNode } from "react";

import type { UiLocale } from "@/lib/i18n-core";
import { loadLocale, saveLocale } from "@/lib/locale-pref";
type UiLocaleContextValue = {
  locale: UiLocale;
  setLocale: (locale: UiLocale) => void;
};

const UiLocaleContext = createContext<UiLocaleContextValue>({
  // Default outside any provider: read the persisted preference directly. Consumers still render
  // correctly (existing tests, portals); inside the provider a change re-renders the tree.
  locale: "es",
  setLocale: (next) => saveLocale(next),
});

export function UiLocaleProvider({ children }: { children: ReactNode }) {
  const [locale, setLocaleState] = useState<UiLocale>(() => loadLocale());
  const setLocale = useCallback((next: UiLocale) => {
    setLocaleState(next);
    saveLocale(next);
  }, []);
  return <UiLocaleContext.Provider value={{ locale, setLocale }}>{children}</UiLocaleContext.Provider>;
}

export function useUiLocale(): UiLocaleContextValue {
  return useContext(UiLocaleContext);
}
