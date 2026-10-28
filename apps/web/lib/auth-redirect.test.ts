import { describe, expect, it } from "vitest";

import { isUnauthenticated } from "./auth-redirect";
import { ApiError } from "./api";

describe("isUnauthenticated", () => {
  it("recognises a 401 ApiError as an expired/absent session", () => {
    expect(isUnauthenticated(new ApiError(401, "unauthenticated", "Authentication failed."))).toBe(true);
  });

  it("does not treat other errors as session loss", () => {
    expect(isUnauthenticated(new ApiError(403, "forbidden", "CSRF required"))).toBe(false);
    expect(isUnauthenticated(new ApiError(500, "server_error", "boom"))).toBe(false);
    expect(isUnauthenticated(new Error("network down"))).toBe(false);
  });
});
