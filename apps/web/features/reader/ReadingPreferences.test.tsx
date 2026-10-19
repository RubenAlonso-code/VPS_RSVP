/**
 * ReadingPreferences behavior tests (F6-03, ADR 0036 D3/D4, S3/S4).
 *
 * The control exposes the manual high-contrast toggle and the font scale; it never applies
 * them itself — the readers apply the class and the CSS variable on their own containers.
 */
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ReadingPreferences } from "./ReadingPreferences";

describe("ReadingPreferences", () => {
  it("marks the current font scale as pressed and the others as not", () => {
    render(
      <ReadingPreferences
        contrast={false}
        fontScale={1}
        onContrastChange={vi.fn()}
        onScaleChange={vi.fn()}
      />,
    );
    expect(screen.getByTestId("font-scale-1").getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByTestId("font-scale-1.25").getAttribute("aria-pressed")).toBe("false");
  });

  it("clicking another scale reports the choice", () => {
    const onScaleChange = vi.fn();
    render(
      <ReadingPreferences
        contrast={false}
        fontScale={1}
        onContrastChange={vi.fn()}
        onScaleChange={onScaleChange}
      />,
    );
    fireEvent.click(screen.getByTestId("font-scale-1.5"));
    expect(onScaleChange).toHaveBeenCalledWith(1.5);
  });

  it("the contrast button reports its state and toggles through the callback", () => {
    const onContrastChange = vi.fn();
    render(
      <ReadingPreferences
        contrast={false}
        fontScale={1}
        onContrastChange={onContrastChange}
        onScaleChange={vi.fn()}
      />,
    );
    const button = screen.getByTestId("contrast-toggle");
    expect(button.getAttribute("aria-pressed")).toBe("false");
    fireEvent.click(button);
    expect(onContrastChange).toHaveBeenCalledWith(true);
  });
});
