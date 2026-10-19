/**
 * KeymapControls behavior tests (F6-03, ADR 0036 D2, S1).
 *
 * The rebinding UI names the conflicting action when a key is taken, shows the current
 * bindings, and persists accepted rebinds through the onRebind callback.
 */
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { DEFAULT_KEYMAP, type ReaderKeyAction } from "@/lib/reader-keys";

import { KeymapControls } from "./KeymapControls";

function okRebind() {
  return vi.fn((action: ReaderKeyAction, key: string) => ({
    ok: true as const,
    map: { ...DEFAULT_KEYMAP, [action]: key },
  }));
}

describe("KeymapControls", () => {
  it("renders one row per action with its current binding", () => {
    render(<KeymapControls keymap={DEFAULT_KEYMAP} onRebind={okRebind()} />);
    expect(screen.getByText("Pausar / Reproducir")).toBeDefined();
    expect(screen.getByTestId("key-binding-toggle-play").textContent).toBe("Espacio");
    expect(screen.getByTestId("key-binding-seek-forward").textContent).toBe("ArrowRight");
    expect(screen.getByTestId("key-binding-seek-back").textContent).toBe("ArrowLeft");
  });

  it("a pressed key while capturing rebinds the action", () => {
    const onRebind = okRebind();
    render(<KeymapControls keymap={DEFAULT_KEYMAP} onRebind={onRebind} />);
    fireEvent.click(screen.getByTestId("key-change-toggle-play"));
    expect(screen.getByText(/Pulsa una tecla/)).toBeDefined();
    const button = screen.getByTestId("key-change-toggle-play");
    fireEvent.keyDown(button, { key: "p" });
    expect(onRebind).toHaveBeenCalledWith("toggle-play", "p");
  });

  it("a taken key shows a conflict naming the other action, and no rebind lands", () => {
    const onRebind = vi.fn(() => ({ ok: false as const, conflict: "seek-forward" as const }));
    render(<KeymapControls keymap={DEFAULT_KEYMAP} onRebind={onRebind} />);
    fireEvent.click(screen.getByTestId("key-change-toggle-play"));
    fireEvent.keyDown(screen.getByTestId("key-change-toggle-play"), { key: "ArrowRight" });
    const message = screen.getByRole("status");
    expect(message.textContent).toContain("Avanzar");
    expect(screen.queryByText(/Pulsa una tecla/)).toBeNull();
  });

  it("Escape cancels the capture without calling onRebind", () => {
    const onRebind = okRebind();
    render(<KeymapControls keymap={DEFAULT_KEYMAP} onRebind={onRebind} />);
    fireEvent.click(screen.getByTestId("key-change-seek-back"));
    fireEvent.keyDown(screen.getByTestId("key-change-seek-back"), { key: "Escape" });
    expect(onRebind).not.toHaveBeenCalled();
    expect(screen.queryByText(/Pulsa una tecla/)).toBeNull();
  });
});
