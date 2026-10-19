/**
 * SyncStatus behavior tests (F6-02, ADR 0035 D6, S4).
 *
 * Sync state is visible: pending mutations show their count, a running drain says so, and a
 * failed mutation stays visible with its reason until the user explicitly discards it. Nothing
 * is ever silently dropped.
 */
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { SyncStatus, type SyncFailure } from "./SyncStatus";

const FAILURE: SyncFailure = { client_mutation_id: "mut-9", reason: "503 del servidor" };

describe("SyncStatus", () => {
  it("renders nothing when there is nothing to say", () => {
    const { container } = render(
      <SyncStatus pending={0} syncing={false} failures={[]} onDiscard={vi.fn()} />,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it("shows the pending count", () => {
    render(<SyncStatus pending={3} syncing={false} failures={[]} onDiscard={vi.fn()} />);
    expect(screen.getByRole("status").textContent).toContain("3");
  });

  it("says when a sync is running", () => {
    render(<SyncStatus pending={3} syncing={true} failures={[]} onDiscard={vi.fn()} />);
    expect(screen.getByRole("status").textContent).toContain("Sincronizando");
  });

  it("shows every failure with its reason", () => {
    render(
      <SyncStatus
        pending={1}
        syncing={false}
        failures={[FAILURE, { client_mutation_id: "mut-8", reason: "sin conexión" }]}
        onDiscard={vi.fn()}
      />,
    );
    const alerts = screen.getAllByRole("alert");
    expect(alerts).toHaveLength(2);
    expect(alerts[0].textContent).toContain("503 del servidor");
    expect(alerts[1].textContent).toContain("sin conexión");
  });

  it("discards a failed mutation only on the explicit action, with its ID", async () => {
    const onDiscard = vi.fn();
    const user = userEvent.setup();
    render(<SyncStatus pending={1} syncing={false} failures={[FAILURE]} onDiscard={onDiscard} />);
    expect(screen.getByRole("alert")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Descartar" }));
    expect(onDiscard).toHaveBeenCalledWith("mut-9");
  });
});
