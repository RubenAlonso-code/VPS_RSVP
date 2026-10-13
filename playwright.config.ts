import { defineConfig } from "@playwright/test";

/**
 * VS1 end-to-end configuration (package F3-06).
 *
 * The suite runs against the composed local stack behind the single-entrypoint proxy
 * (`make up`, then `make test-e2e`). The stack is the system under test: no mocks, real Postgres,
 * real storage, real worker, `MODEL_MODE=disabled` — the acceptance criterion that no AI/OCR
 * dependency exists is proven by the stack's own configuration.
 */
export default defineConfig({
  testDir: "./e2e",
  timeout: 120_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://127.0.0.1:8080",
    trace: "retain-on-failure",
  },
  reporter: [["list"]],
});
