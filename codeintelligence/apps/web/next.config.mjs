import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));

/** @type {import('next').NextConfig} */
const nextConfig = {
  reactCompiler: true,
  // Monorepo root, so Turbopack resolves hoisted workspace dependencies.
  turbopack: { root: join(here, "../../..") },
};

export default nextConfig;
