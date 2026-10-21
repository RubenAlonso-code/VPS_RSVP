import { describe, expect, it } from "vitest";
import nextConfig from "./next.config.mjs";

// F9-01, ADR 0046 D3: the browser surface is fully declared by headers. CSP ships since
// ADR 0021; this pin holds the whole set together so a regression cannot drop one quietly.
describe("security headers", () => {
  it("declares CSP, nosniff, referrer policy, and permissions policy on every path", async () => {
    const headers = await nextConfig.headers();
    const everyPath = headers.find((entry) => entry.source === "/:path*");
    expect(everyPath).toBeDefined();
    const byKey = Object.fromEntries(everyPath.headers.map((h) => [h.key, h.value]));

    expect(byKey["Content-Security-Policy"]).toContain("frame-ancestors 'none'");
    expect(byKey["X-Content-Type-Options"]).toBe("nosniff");
    expect(byKey["Referrer-Policy"]).toBe("strict-origin-when-cross-origin");
    expect(byKey["Permissions-Policy"]).toBeDefined();
  });
});
