/**
 * Decision tests for the service worker's pure core (F6-01, ADR 0034 D1/D2).
 *
 * The SW file itself is a thin shell over these decisions; vitest exercises the rules here so the
 * browser never becomes the first reviewer of cache-versioning or API-passthrough behavior.
 */
import { describe, expect, it } from "vitest";

import {
  SHELL_CACHE_PREFIX,
  SW_VERSION,
  cachesToDelete,
  isApiUrl,
  isOwnedCacheName,
  shellCacheName,
  shouldRuntimeCache,
} from "./sw-core.mjs";

describe("shell cache versioning", () => {
  it("names the shell cache after the version constant", () => {
    expect(SW_VERSION).toMatch(/^v\d+$/);
    expect(shellCacheName()).toBe(`${SHELL_CACHE_PREFIX}${SW_VERSION}`);
  });

  it("deletes stale shell caches and keeps the current one and foreign caches", () => {
    const current = shellCacheName();
    const stale = `${SHELL_CACHE_PREFIX}v0`;
    const foreign = "unrelated-cache";
    expect(cachesToDelete([current, stale, foreign])).toEqual([stale]);
  });

  it("keeps nothing stale when only the current shell cache exists", () => {
    expect(cachesToDelete([shellCacheName(), "rsvp-offline-meta"])).toEqual([]);
  });

  it("bumps cleanly: a newer version deletes every older shell cache", () => {
    expect(cachesToDelete(["rsvp-shell-v1", "rsvp-shell-v2", "rsvp-shell-v3"], "v3")).toEqual([
      "rsvp-shell-v1",
      "rsvp-shell-v2",
    ]);
  });
});

describe("api passthrough rule (ADR 0034 D2: the SW never caches /api/*)", () => {
  it("recognizes every API path shape as an API URL", () => {
    expect(isApiUrl(new URL("https://app.test/api/v1/documents"))).toBe(true);
    expect(isApiUrl(new URL("https://app.test/api/v1/documents/abc/content?page=2"))).toBe(true);
    expect(isApiUrl(new URL("https://app.test/api/health"))).toBe(true);
  });

  it("never treats shell or static assets as API URLs", () => {
    expect(isApiUrl(new URL("https://app.test/"))).toBe(false);
    expect(isApiUrl(new URL("https://app.test/documents/abc/rsvp"))).toBe(false);
    expect(isApiUrl(new URL("https://app.test/_next/static/chunk.123.js"))).toBe(false);
    expect(isApiUrl(new URL("https://app.test/apidocs"))).toBe(false);
  });

  it("runtime-caches only immutable static assets, never API responses", () => {
    expect(shouldRuntimeCache(new URL("https://app.test/_next/static/chunk.123.js"))).toBe(true);
    expect(shouldRuntimeCache(new URL("https://app.test/api/v1/documents"))).toBe(false);
    expect(shouldRuntimeCache(new URL("https://app.test/api/v1/documents/abc/content"))).toBe(false);
  });
});

describe("owned-cache rule (cleanup round 3, P1 item 3: the wipe only manages this app's caches)", () => {
  it("recognizes every version of the shell cache as owned", () => {
    expect(isOwnedCacheName(shellCacheName())).toBe(true);
    expect(isOwnedCacheName(`${SHELL_CACHE_PREFIX}v0`)).toBe(true);
  });

  it("never claims foreign caches, whatever their name", () => {
    expect(isOwnedCacheName("workbox-precache-v3")).toBe(false);
    expect(isOwnedCacheName("other-app-shell-v1")).toBe(false);
    expect(isOwnedCacheName("")).toBe(false);
  });
});
