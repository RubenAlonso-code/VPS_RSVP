/**
 * Phase 0 placeholder shell.
 *
 * Its job is to prove that the web image builds, starts, and is reachable through the entrypoint, and
 * that the generated API contract compiles against this application. The reading interface arrives in
 * Phase 1C. Styling is intentionally absent: Tailwind and the design system belong to
 * packages/design-system.
 */

import type { HealthStatus } from "@/lib/api-client";

export const dynamic = "force-dynamic";

// Typed from the generated contract on purpose. If the contract renames or removes one of these, the
// compile test (`npm run typecheck`) fails here rather than at runtime.
const CONTRACT_FIELDS: ReadonlyArray<keyof HealthStatus> = [
  "status",
  "service",
  "version",
  "app_env",
  "model_mode",
];

export default function HomePage() {
  const rows: Array<[string, string]> = [
    ["Application environment", process.env.APP_ENV ?? "unknown"],
    ["Application base URL", process.env.APP_BASE_URL ?? "unknown"],
    ["API base URL", process.env.API_BASE_URL ?? "unknown"],
    ["Web runtime", `Node ${process.version}`],
  ];

  return (
    <main>
      <h1>RSVP</h1>
      <p>
        Phase 0 placeholder. The stack is running; the reading interface arrives with Phase 1C of the
        delivery plan.
      </p>
      <dl>
        {rows.map(([label, value]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
      <p>
        API health: <a href="/api/healthz">/api/healthz</a>
      </p>
      <p>
        Contract fields exposed by <code>/api/healthz</code>:{" "}
        <code>{CONTRACT_FIELDS.join(", ")}</code>
      </p>
    </main>
  );
}
