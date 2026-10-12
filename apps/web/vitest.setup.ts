import "@testing-library/jest-dom/vitest";

import { afterEach } from "vitest";
import { cleanup } from "@testing-library/react";

// One DOM per test: React Testing Library's cleanup unmounts every rendered tree.
afterEach(() => {
  cleanup();
});

// jsdom has no IntersectionObserver. A stub that never intersects keeps the observers wired without
// geometry; the manual "load more" button covers the same code paths deterministically.
class IntersectionObserverStub implements IntersectionObserver {
  readonly root = null;
  readonly rootMargin = "";
  readonly thresholds: ReadonlyArray<number> = [];
  disconnect(): void {}
  observe(): void {}
  takeRecords(): IntersectionObserverEntry[] {
    return [];
  }
  unobserve(): void {}
}
globalThis.IntersectionObserver = IntersectionObserverStub as unknown as typeof IntersectionObserver;

// jsdom implements no layout: give the scrolling API a no-op so focus tests are deterministic.
Element.prototype.scrollIntoView = function scrollIntoView(): void {};
