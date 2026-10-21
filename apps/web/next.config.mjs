/** @type {import('next').NextConfig} */
const nextConfig = {
  // Emit a self-contained server bundle so the runtime image needs no node_modules.
  output: "standalone",
  reactStrictMode: true,
  poweredByHeader: false,
  // VS2 render half (ADR 0021 decision 6): the CSP bounds what any stored text could do even if a
  // future regression dropped React's escaping. Inline styles/scripts are Next.js runtime needs
  // today; everything else is same-origin, no frames, no remote bases. F9-01 (ADR 0046 D3) adds
  // the remaining declaration headers: nosniff, referrer policy, and a minimal permissions policy.
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          {
            key: "Content-Security-Policy",
            value:
              "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'",
          },
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
          { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
        ],
      },
    ];
  },
  // The browser talks to the API same-origin through this proxy: the session cookie stays a
  // first-party cookie (no CORS configuration, no SameSite exceptions). `API_UPSTREAM` is the
  // container-side destination; compose points it at the `api` service (F3-01).
  async rewrites() {
    const upstream = process.env.API_UPSTREAM ?? "http://localhost:8080";
    return [{ source: "/api/:path*", destination: `${upstream}/api/:path*` }];
  },
};

export default nextConfig;
