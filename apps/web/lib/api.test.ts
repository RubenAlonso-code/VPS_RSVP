import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError, logout, me, register } from "./api";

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

describe("logout", () => {
  it("echoes the rsvp_csrf cookie in X-CSRF-Token (CHECK 1.6)", async () => {
    vi.stubGlobal("document", { cookie: "other=1; rsvp_csrf=tok-123" });
    const fetchMock = vi.fn(async () => new Response(null, { status: 204 }));
    vi.stubGlobal("fetch", fetchMock);
    await logout("");
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/v1/auth/logout");
    expect(init.method).toBe("POST");
    expect((init.headers as Record<string, string>)["X-CSRF-Token"]).toBe("tok-123");
  });

  it("treats 401 as already signed out", async () => {
    vi.stubGlobal("document", { cookie: "rsvp_csrf=tok-123" });
    stubFetchOnce(401, { error: { message: "Authentication is required." } });
    await expect(logout("")).resolves.toBeUndefined();
  });

  it("surfaces a refused logout instead of swallowing it", async () => {
    vi.stubGlobal("document", { cookie: "rsvp_csrf=tok-123" });
    stubFetchOnce(403, { error: { message: "A valid CSRF token is required for this request." } });
    await expect(logout("")).rejects.toMatchObject({ code: "logout_failed", status: 403 });
  });
});
