import { defineConfig } from "vitest/config";

export default defineConfig({
  test: {
    environment: "jsdom",
    include: ["src/**/*.test.{ts,tsx}"],
    globals: false,
    restoreMocks: true,
    // Worker threads keep the suite runnable inside confined CI/sandbox
    // environments where child-process stdio pipes are forbidden.
    pool: "threads",
  },
});
