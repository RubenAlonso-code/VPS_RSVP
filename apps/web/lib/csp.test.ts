import { describe, expect, it } from "vitest";

// The CSP is the render half of the VS2 stored-XSS defense (ADR 0021 decision 6): React escaping
// plus a header that bounds the blast radius of any future escaping regression. This structural
// test pins the header contract; the E2E smoke verifies the live stack actually emits it.
const config = (await import("../next.config.mjs")).default as { headers: () => Promise<Array<{ headers: Array<{ key: string; value: string }> }>> };

describe("next.config CSP header", () => {
  it("pins the same-origin policy on every route", async () => {
    const headers = await config.headers();
    expect(headers).toHaveLength(1);
    const csp = headers[0].headers.find((header) => header.key === "Content-Security-Policy");
    expect(csp).toBeDefined();
    expect(csp?.value).toBeDefined();
    const value = String(csp?.value);
    expect(value).toContain("default-src 'self'");
    expect(value).toContain("frame-ancestors 'none'");
    expect(value).toContain("base-uri 'self'");
    expect(value).toContain("form-action 'self'");
    expect(value).not.toContain("http:");
    expect(value).not.toContain("https:");
  });
});
