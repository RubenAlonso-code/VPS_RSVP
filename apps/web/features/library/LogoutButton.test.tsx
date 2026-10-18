/**
 * LogoutButton behavior tests (F6-01, ADR 0034 D6).
 *
 * The logout flow wipes local state before clearing the session: the offline store, then every
 * SW-owned cache, then the API call. The order is the contract — the mocks record it.
 */
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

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

const push = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push }),
}));

describe("LogoutButton", () => {
  beforeEach(() => {
    order.length = 0;
    push.mockClear();
  });

  it("wipes the offline store, then the SW caches, then calls the logout API", async () => {
    const user = userEvent.setup();
    render(<LogoutButton />);
    await user.click(screen.getByRole("button", { name: "Salir" }));
    expect(order).toEqual(["offline-store", "sw-caches", "api-logout"]);
  });

  it("navigates to the login page after the wipe completes", async () => {
    const user = userEvent.setup();
    render(<LogoutButton />);
    await user.click(screen.getByRole("button", { name: "Salir" }));
    expect(push).toHaveBeenCalledWith("/login");
  });
});
