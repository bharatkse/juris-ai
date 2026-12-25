/** @type {import('next').NextConfig} */
const nextConfig = {
  // The layout suite builds into its own directory (NEXT_DIST_DIR=.next-layout)
  // so a dev server or another build in .next cannot swap its chunks mid-run.
  distDir: process.env.NEXT_DIST_DIR || ".next",
  output: "standalone",
  poweredByHeader: false,
  reactStrictMode: true,
  webpack: (config) => {
    config.resolve.alias.canvas = false;
    config.resolve.alias.encoding = false;
    return config;
  },
  // Renamed routes: keep old links and bookmarks working.
  async redirects() {
    return [
      { source: "/projects", destination: "/matters", permanent: true },
      {
        source: "/projects/:path*",
        destination: "/matters/:path*",
        permanent: true,
      },
      // Dashboard was renamed Chambers.
      { source: "/dashboard", destination: "/chambers", permanent: true },
    ];
  },
  async headers() {
    return [
      {
        source: "/(.*)",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
          {
            key: "Permissions-Policy",
            value: "camera=(), microphone=(), geolocation=()",
          },
        ],
      },
    ];
  },
};

export default nextConfig;
