/**
 * LocaleSelector behavior tests (F6-04, ADR 0037 D3, S2).
 *
 * The selector lives in the library header inside the UiLocaleProvider; changing it persists
 * the choice and every consumer of useUiLocale re-renders with the new locale.
 */
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { t } from "@/lib/i18n-core";
import { UiLocaleProvider, useUiLocale } from "@/lib/ui-locale";

import { LocaleSelector } from "./LocaleSelector";

function LocaleProbe() {
  const { locale } = useUiLocale();
  return <p data-testid="locale-probe">{t(locale, "library.uploadButton")}</p>;
}

describe("LocaleSelector", () => {
  it("offers exactly es, en, and the pseudo-locale with display names", () => {
    render(
      <UiLocaleProvider>
        <LocaleSelector />
      </UiLocaleProvider>,
    );
    const options = screen.getAllByRole("option").map((option) => option.textContent);
    expect(options).toEqual(["Español", "English", "Pseudo-RTL (ar-XB)"]);
  });

  it("changing the locale persists it and re-renders consumers in the same tree", () => {
    localStorage.removeItem("rsvp.locale");
    render(
      <UiLocaleProvider>
        <LocaleSelector />
        <LocaleProbe />
      </UiLocaleProvider>,
    );
    expect(screen.getByTestId("locale-probe").textContent).toBe("Subir documento");
    fireEvent.change(screen.getByRole("combobox"), { target: { value: "en" } });
    expect(screen.getByTestId("locale-probe").textContent).toBe("Upload document");
    expect(localStorage.getItem("rsvp.locale")).toBe("en");
  });

  it("the pseudo-locale flips the shell to RTL; a real locale restores LTR (F6-04 S3/S4)", () => {
    document.documentElement.dir = "ltr";
    render(
      <UiLocaleProvider>
        <LocaleSelector />
      </UiLocaleProvider>,
    );
    fireEvent.change(screen.getByRole("combobox"), { target: { value: "ar-XB" } });
    expect(document.documentElement.dir).toBe("rtl");
    fireEvent.change(screen.getByRole("combobox"), { target: { value: "es" } });
    expect(document.documentElement.dir).toBe("ltr");
  });
});
