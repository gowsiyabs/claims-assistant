import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Build to a plain static site in out/, served by Render's static hosting.
  // The chat runs entirely in the browser and calls the FastAPI backend.
  output: "export",
  // Build /login as login/index.html (not login.html), so opening or reloading
  // /login works on any static host.
  trailingSlash: true,
  // Not supported with static exports (see Next.js "Static Exports" guide).
  cacheComponents: false,
  partialPrefetching: false,
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
