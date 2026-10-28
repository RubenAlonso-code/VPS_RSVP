import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError, me, register } from "./api";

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

  it("maps the /auth/me envelope into MeInfo", async () => {
    stubFetchOnce(200, {
      user_id: "u-1",
      tenant_id: "t-1",
      role: "owner",
      email: "ada@b.invalid",
      display_name: "Ada",
      tenant_slug: "acme",
    });
    const info = await me("");
    expect(info).toEqual({
      userId: "u-1",
      tenantId: "t-1",
      role: "owner",
      email: "ada@b.invalid",
      displayName: "Ada",
      tenantSlug: "acme",
    });
  });
});
