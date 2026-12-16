import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));

/** @type {import('next').NextConfig} */
const nextConfig = {
  reactCompiler: true,
  distDir: process.env.NEXT_DIST_DIR || ".next", // lets tests build a separate copy beside a running dev server
  // Monorepo root, so Turbopack resolves hoisted workspace dependencies.
  turbopack: { root: join(here, "../../..") },
};

export default nextConfig;
