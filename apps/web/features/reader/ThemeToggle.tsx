/**
 * The theme toggle (F8-01, ADR 0041 D7).
 *
 * `prefers-color-scheme` is the default: without an explicit choice the toggle writes nothing,
 * and the CSS media query decides. An explicit choice is applied to `data-theme` on the document
 * element and persisted under `rsvp-theme`, where it wins until cleared. The toggle flips the
 * *effective* theme — the stored one when present, otherwise the system's — so one click always
 * produces a visible change.
 */

"use client";

import { useCallback, useEffect, useState } from "react";

import { t } from "@/lib/i18n-core";
import { useUiLocale } from "@/lib/ui-locale";

export const THEME_STORAGE_KEY = "rsvp-theme";

type Theme = "light" | "dark";

function storedTheme(): Theme | null {
  try {
    const value = window.localStorage.getItem(THEME_STORAGE_KEY);
    return value === "light" || value === "dark" ? value : null;
  } catch {
    return null; // storage can be unavailable (private mode); the system scheme still decides
  }
}

function systemPrefersDark(): boolean {
  return (
    typeof window.matchMedia === "function" && window.matchMedia("(prefers-color-scheme: dark)").matches
  );
}

function persistTheme(theme: Theme): void {
  try {
    window.localStorage.setItem(THEME_STORAGE_KEY, theme);
  } catch {
    // A failed write never blocks the visual switch; the choice just won't survive reloads.
  }
}

export function ThemeToggle() {
  const { locale } = useUiLocale();
  const [theme, setTheme] = useState<Theme | null>(null);

  // Adopt a stored choice on mount; without one, stay explicit-free (the media query decides).
  useEffect(() => {
    const stored = storedTheme();
    if (stored !== null) {
      document.documentElement.dataset.theme = stored;
      setTheme(stored);
    }
  }, []);

  const toggle = useCallback(() => {
    const explicit = document.documentElement.dataset.theme;
    const dark = explicit ? explicit === "dark" : systemPrefersDark();
    const next: Theme = dark ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    persistTheme(next);
    setTheme(next);
  }, []);

  return (
    <button
      type="button"
      data-testid="theme-toggle"
      onClick={toggle}
      aria-label={t(locale, "reader.themeToggle")}
      title={t(locale, "reader.themeToggle")}
      className="rsvp-theme-toggle"
    >
      <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
        <path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z" />
      </svg>
    </button>
  );
}
