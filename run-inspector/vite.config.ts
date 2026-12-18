import { defineConfig } from "vite";

/**
 * Standalone Inspector build. The artifact is served by the trusted same-origin
 * entry under `/run-inspector/`; the API is same-origin `/api/v2/...`.
 *
 * Vite 8 (Rolldown/Oxc) is used on purpose: it transpiles TS/JSX in-process and
 * needs no esbuild sidecar binary.
 */
export default defineConfig(({ command }) => {
  // Production artifacts are served by the trusted same-origin entry and must
  // talk to the live read-only API by default. Explicit env (including
  // "fixture") still wins; dev/test keep the deterministic fixture default.
  const apiMode =
    process.env.VITE_INSPECTOR_API ?? (command === "build" ? "http" : "");
  return {
    base: "/run-inspector/",
    define: apiMode
      ? { "import.meta.env.VITE_INSPECTOR_API": JSON.stringify(apiMode) }
      : {},
    build: {
      outDir: "dist",
      emptyOutDir: true,
      sourcemap: false,
    },
  };
});
