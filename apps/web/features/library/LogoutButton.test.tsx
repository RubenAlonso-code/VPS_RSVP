/**
 * LogoutButton behavior tests (F6-01, ADR 0034 D6).
 *
 * The logout flow wipes local state before clearing the session: the offline store, then every
 * SW-owned cache, then the API call. The order is the contract — the mocks record it.
 */
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { logout } from "@/lib/api";
import { wipeOfflineStore } from "@/lib/offline-store";
import { wipeSyncStore } from "@/lib/sync-store";

import { LogoutButton } from "./LogoutButton";

const order: string[] = [];

vi.mock("@/lib/offline-store", () => ({
  wipeOfflineStore: vi.fn(async () => {
    order.push("offline-store");
  }),
  wipeServiceWorkerCaches: vi.fn(async () => {
    order.push("sw-caches");
  }),
}));

vi.mock("@/lib/api", () => ({
  logout: vi.fn(async () => {
    order.push("api-logout");
  }),
}));

vi.mock("@/lib/sync-store", () => ({
  wipeSyncStore: vi.fn(async () => {
    order.push("sync-store");
  }),
}));

const push = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push }),
}));

describe("LogoutButton", () => {
  beforeEach(() => {
    order.length = 0;
    push.mockClear();
  });

  it("wipes the offline store, then the sync queue, then the SW caches, then calls the logout API", async () => {
    const user = userEvent.setup();
    render(<LogoutButton />);
    await user.click(screen.getByRole("button", { name: "Salir" }));
    expect(order).toEqual(["offline-store", "sync-store", "sw-caches", "api-logout"]);
  });

  it("navigates to the login page after the wipe completes", async () => {
    const user = userEvent.setup();
    render(<LogoutButton />);
    await user.click(screen.getByRole("button", { name: "Salir" }));
    expect(push).toHaveBeenCalledWith("/login");
  });

  it("surfaces a wipe failure instead of swallowing it: alert, no navigation, usable button", async () => {
    vi.mocked(wipeOfflineStore).mockRejectedValueOnce(new Error("fallo del almacén"));
    const user = userEvent.setup();
    render(<LogoutButton />);
    await user.click(screen.getByRole("button", { name: "Salir" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("fallo del almacén");
    expect(push).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Salir" })).toBeEnabled();
  });

  it("surfaces a logout API failure the same way", async () => {
    vi.mocked(logout).mockRejectedValueOnce(new Error("500 del servidor"));
    const user = userEvent.setup();
    render(<LogoutButton />);
    await user.click(screen.getByRole("button", { name: "Salir" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("500 del servidor");
    expect(push).not.toHaveBeenCalled();
  });
});
