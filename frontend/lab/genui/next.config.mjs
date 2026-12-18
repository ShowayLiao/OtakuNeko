/**
 * Isolated Next config for the L2 declarative-UI lab.
 *
 * This project directory is `frontend/lab/genui`; Next loads this config (not
 * `frontend/next.config.ts`) when started with
 * `node node_modules/next/dist/bin/next dev lab/genui`.
 *
 * `distDir` is explicitly relative to this project directory, so the build
 * artifacts land in `frontend/lab/genui/.next` and never touch the real app's
 * `frontend/.next`. No aliases into `frontend/src` are configured on purpose:
 * the lab must stay a self-contained prototype and must not import the real
 * chat/services/store code.
 *
 * @type {import('next').NextConfig}
 */
const nextConfig = {
  distDir: ".next",
  reactStrictMode: true,
  devIndicators: false,
};

export default nextConfig;
