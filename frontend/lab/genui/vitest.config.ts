import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

/**
 * Standalone Vitest config for the lab, deliberately separate from
 * `frontend/vitest.config.ts` (whose include pattern only covers `src/**`).
 *
 * Run from `frontend/`:
 *   node node_modules/vitest/vitest.mjs run --config lab/genui/vitest.config.ts
 *
 * The lab uses the real React 19 + antd dependencies from `frontend/node_modules`
 * (Node resolution walks up from this directory). No new dependency is added.
 * No `@vitejs/plugin-react` is available in the repo, so JSX is transformed by
 * Vite's built-in esbuild with the automatic runtime.
 */
export default defineConfig({
  // Run commands from `frontend/`, but resolve `include`/`setupFiles` relative
  // to this lab directory so `npx vitest` behaves like the documented command.
  root: fileURLToPath(new URL(".", import.meta.url)),
  // Vite 8 / Vitest 4 transform TSX through Oxc, and Oxc honors the
  // Next-canonical tsconfig (`jsx: "preserve"`). Force the automatic React
  // runtime for test transforms only.
  oxc: {
    jsx: { runtime: "automatic", importSource: "react" },
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./tests/setup.ts"],
    include: ["tests/**/*.test.{ts,tsx}"],
    // CSS Modules are stubbed by Vitest; assertions use roles/test ids.
    css: false,
    server: {
      deps: {
        // antd v6 and rc-* ship a mix of ESM/CJS entry points. Inlining keeps
        // resolution identical to the Next dev server instead of Node's ESM
        // resolver.
        inline: [/antd/, /@ant-design/, /rc-/, /lucide-react/, /dayjs/],
      },
    },
  },
});
