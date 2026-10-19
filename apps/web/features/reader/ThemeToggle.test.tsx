/**
 * ThemeToggle behavior tests (F8-01, ADR 0041 D7).
 *
 * The theme system's contract: `prefers-color-scheme` is the default (no explicit attribute);
 * an explicit choice is written to `data-theme` on the document element and persisted to
 * localStorage under `rsvp-theme`, where it wins until cleared. The toggle never assumes the
 * system is dark: it asks `matchMedia` when no explicit choice exists.
 */

import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ThemeToggle } from "./ThemeToggle";

const THEME_KEY = "rsvp-theme";

function mockPreferredDark(dark: boolean) {
  Object.defineProperty(window, "matchMedia", {
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches: dark && query.includes("dark"),
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  });
}

afterEach(() => {
  delete document.documentElement.dataset.theme;
  window.localStorage.clear();
  vi.unstubAllGlobals();
});

describe("ThemeToggle", () => {
  it("leaves the theme explicit-free when the user never chose: the system decides", () => {
    mockPreferredDark(false);
    render(<ThemeToggle />);
    expect(document.documentElement.dataset.theme).toBeUndefined();
    expect(window.localStorage.getItem(THEME_KEY)).toBeNull();
  });

  it("adopts a stored choice on mount, before any click", () => {
    mockPreferredDark(false);
    window.localStorage.setItem(THEME_KEY, "dark");
    render(<ThemeToggle />);
    expect(document.documentElement.dataset.theme).toBe("dark");
  });

  it("toggles to dark on click when the system prefers light, and persists it", () => {
    mockPreferredDark(false);
    render(<ThemeToggle />);
    fireEvent.click(screen.getByTestId("theme-toggle"));
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(window.localStorage.getItem(THEME_KEY)).toBe("dark");
  });

  it("toggles against the system when the system is dark: click goes light", () => {
    mockPreferredDark(true);
    render(<ThemeToggle />);
    fireEvent.click(screen.getByTestId("theme-toggle"));
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(window.localStorage.getItem(THEME_KEY)).toBe("light");
  });

  it("flips an explicit choice rather than re-asking the system", () => {
    mockPreferredDark(true);
    window.localStorage.setItem(THEME_KEY, "dark");
    render(<ThemeToggle />);
    fireEvent.click(screen.getByTestId("theme-toggle"));
    expect(document.documentElement.dataset.theme).toBe("light");
  });
});
