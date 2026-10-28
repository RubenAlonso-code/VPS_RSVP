import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError, register } from "./api";

afterEach(() => {
  vi.unstubAllGlobals();
});

function stubFetchOnce(status: number, body: unknown) {
  return vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response(JSON.stringify(body), { status })),
  );
}

describe("register", () => {
  it("throws a register_conflict error on 409 instead of swallowing it", async () => {
    stubFetchOnce(409, { detail: "An account or tenant with these details already exists." });
    await expect(
      register("", { email: "a@b.invalid", displayName: "Ada", password: "x".repeat(10), tenantSlug: "acme" }),
    ).rejects.toMatchObject({ code: "register_conflict", status: 409 });
  });

  it("reports a register failure for other error statuses", async () => {
    stubFetchOnce(422, { detail: [] });
    await expect(
      register("", { email: "a@b.invalid", displayName: "Ada", password: "x".repeat(10), tenantSlug: "acme" }),
    ).rejects.toBeInstanceOf(ApiError);
  });
});
