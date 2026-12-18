import { defineConfig } from "@playwright/test";

/**
 * Browser acceptance for the independent Run Inspector build.
 *
 * The spec owns both servers (scripted backend + trusted same-origin front) so
 * the backend's ephemeral port can be discovered at runtime. The front is
 * served over TLS on https://localhost:3443 because the backend binds browser
 * cookies and CSRF checks to that exact public origin.
 */
export default defineConfig({
  testDir: "./e2e",
  testMatch: "run-inspector.spec.ts",
  outputDir: ".runtime/inspector-qa/test-results",
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 300_000,
  expect: { timeout: 20_000 },
  reporter: [
    ["list"],
    ["html", { outputFolder: ".runtime/inspector-qa/html-report", open: "never" }],
  ],
  use: {
    baseURL: process.env.E2E_INSPECTOR_BASE_URL ?? "https://localhost:3443",
    ignoreHTTPSErrors: true,
    trace: "retain-on-failure",
    viewport: { width: 1440, height: 900 },
  },
});
