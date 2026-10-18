import { describe, expect, it } from "vitest";
import { ApiError } from "./api";
import { classifyLoadFailure } from "./load-failure";

describe("classifyLoadFailure", () => {
  it("classifies an HTTP error by status and preserves the server message", () => {
    const failure = classifyLoadFailure(new ApiError(503, "upstream", "Request failed with status 503."));
    expect(failure).toEqual({
      kind: "http",
      status: 503,
      message: "Request failed with status 503.",
    });
  });

  it("classifies a fetch network failure as network without a status", () => {
    const failure = classifyLoadFailure(new TypeError("Failed to fetch"));
    expect(failure).toEqual({ kind: "network", status: null, message: "Failed to fetch" });
  });

  it("classifies by shape: an Error carrying a numeric status is an HTTP failure", () => {
    // The decision must not depend on the concrete ApiError class: consumers may mock the api
    // module with partial exports, and the shape is the real contract on the wire.
    const error = Object.assign(new Error("Request failed with status 503."), { status: 503 });
    const failure = classifyLoadFailure(error);
    expect(failure).toEqual({ kind: "http", status: 503, message: "Request failed with status 503." });
  });

  it("classifies any non-HTTP throw as network and keeps the message honest for non-Error values", () => {
    const failure = classifyLoadFailure("boom");
    expect(failure).toEqual({ kind: "network", status: null, message: "Error desconocido." });
  });
});
