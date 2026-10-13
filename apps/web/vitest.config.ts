import path from "node:path";

import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

/**
 * Component-test runner for the web app (package F3-01).
 *
 * jsdom on purpose: the tests pin rendering and interaction contracts (in-order blocks, visible
 * placeholders, hostile text stays text, pagination, keyboard navigation) that do not need a real
 * browser; the E2E suite (F3-06) covers the browser itself.
 */
export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      "@": path.resolve(__dirname),
      "@rsvp/contracts/generated/canonical": path.resolve(__dirname, "../../packages/contracts/generated/canonical.d.ts"),
      "@rsvp/rsvp-engine": path.resolve(__dirname, "../../packages/rsvp-engine/src/index.ts"),
      "@rsvp/contracts": path.resolve(__dirname, "../../packages/contracts/generated/api.d.ts"),
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./vitest.setup.ts"],
  },
});
