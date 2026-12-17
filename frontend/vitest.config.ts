import { defineConfig } from "vitest/config";
import path from "path";

export default defineConfig({
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: [],
    include: ["src/**/*.test.{ts,tsx}"],
    server: {
      deps: {
        // These packages ship ESM with extensionless directory imports that
        // Node's ESM resolver rejects; inlining resolves them like Next does.
        inline: [/@lobehub\//],
      },
    },
  },
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
});
