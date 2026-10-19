/**
 * Decision tests for the offline store's pure core (F6-01, ADR 0034 D3/D4).
 *
 * The IndexedDB wrapper stays thin; these tests pin the rules a browser cannot be the first
 * reviewer of: payload shape, keying, and the quota refusal.
 */
import { describe, expect, it } from "vitest";

import {
  DOCUMENTS_STORE,
  OFFLINE_DB_NAME,
  OFFLINE_DB_VERSION,
  OfflinePayloadError,
  QUOTA_HEADROOM,
  makeDocumentKey,
  payloadBytes,
  quotaDecision,
  validatePayload,
} from "./offline-store-core";

const VALID = {
  document_id: "11111111-1111-1111-1111-111111111111",
  title: "Un documento",
  language: "es",
  nodes: [{ type: "paragraph", text: "hola" }],
  tokens: [{ ordinal: 0, text: "hola" }],
  version: 3,
  version_id: "ver-3",
  downloaded_at: "2026-10-19T00:00:00.000Z",
};

describe("store identity", () => {
  it("uses one database, one store, and a versioned schema", () => {
    expect(OFFLINE_DB_NAME).toBe("rsvp-offline");
    expect(OFFLINE_DB_VERSION).toBe(1);
    expect(DOCUMENTS_STORE).toBe("documents");
  });

  it("keys documents by their id alone", () => {
    expect(makeDocumentKey("abc-123")).toBe("abc-123");
  });
});

describe("payload validation", () => {
  it("accepts a well-formed download payload", () => {
    expect(validatePayload(VALID)).toEqual(VALID);
  });

  it("normalizes an old payload without version_id to null (backward compat, finding 27)", () => {
    const { version_id: _omitted, ...legacy } = VALID;
    expect(validatePayload(legacy).version_id).toBeNull();
  });

  it("rejects payloads missing any required section", () => {
    for (const key of ["document_id", "title", "nodes", "tokens", "version", "downloaded_at"] as const) {
      const broken = { ...VALID };
      delete broken[key];
      expect(() => validatePayload(broken)).toThrow(OfflinePayloadError);
    }
  });

  it("rejects payloads with empty document_id or non-array sections", () => {
    expect(() => validatePayload({ ...VALID, document_id: "" })).toThrow(OfflinePayloadError);
    expect(() => validatePayload({ ...VALID, tokens: "no" })).toThrow(OfflinePayloadError);
    expect(() => validatePayload({ ...VALID, nodes: {} })).toThrow(OfflinePayloadError);
  });

  it("rejects a payload whose version is not a positive safe integer", () => {
    // Offline playback reuses the version for F3-05 anchor semantics; a bogus version would pin
    // anchors to nothing.
    expect(() => validatePayload({ ...VALID, version: 0 })).toThrow(OfflinePayloadError);
    expect(() => validatePayload({ ...VALID, version: "3" })).toThrow(OfflinePayloadError);
  });

  it("sizes a payload in JSON bytes", () => {
    expect(payloadBytes(VALID)).toBe(new TextEncoder().encode(JSON.stringify(VALID)).length);
  });
});

describe("quota decision (ADR 0034 D4)", () => {
  it("accepts a payload that fits inside the guarded budget", () => {
    // 1 MB quota, nothing used, 100 KB payload: comfortably inside the headroom.
    expect(quotaDecision({ usage: 0, quota: 1024 * 1024 }, 100 * 1024)).toBe("fits");
  });

  it("refuses a payload that would exhaust the quota beyond the headroom", () => {
    expect(quotaDecision({ usage: 900 * 1024, quota: 1024 * 1024 }, 100 * 1024)).toBe("insufficient");
  });

  it("keeps the headroom honest: usage + payload may not pass the guarded line", () => {
    const quota = 1000;
    const guarded = quota * QUOTA_HEADROOM;
    expect(quotaDecision({ usage: guarded - 50, quota }, 50)).toBe("fits");
    expect(quotaDecision({ usage: guarded - 49, quota }, 50)).toBe("insufficient");
  });

  it("refuses when the browser reports no quota information", () => {
    expect(quotaDecision({ usage: 0, quota: 0 }, 1)).toBe("insufficient");
  });
});
