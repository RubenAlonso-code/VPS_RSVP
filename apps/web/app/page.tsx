/**
 * Phase 0 placeholder shell.
 *
 * Its only job is to prove that the web image builds, starts, and is reachable through the entrypoint.
 * The reading interface arrives in Phase 1C. Styling is intentionally absent: Tailwind and the design
 * system belong to packages/design-system.
 */

export const dynamic = "force-dynamic";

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
    </main>
  );
}
