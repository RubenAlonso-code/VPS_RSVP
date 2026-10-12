/** @type {import('next').NextConfig} */
const nextConfig = {
  // Emit a self-contained server bundle so the runtime image needs no node_modules.
  output: "standalone",
  reactStrictMode: true,
  poweredByHeader: false,
  // The browser talks to the API same-origin through this proxy: the session cookie stays a
  // first-party cookie (no CORS configuration, no SameSite exceptions). `API_UPSTREAM` is the
  // container-side destination; compose points it at the `api` service (F3-01).
  async rewrites() {
    const upstream = process.env.API_UPSTREAM ?? "http://localhost:8080";
    return [{ source: "/api/:path*", destination: `${upstream}/api/:path*` }];
  },
};

export default nextConfig;
