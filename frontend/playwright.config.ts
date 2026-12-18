import { defineConfig, devices } from "@playwright/test";
import { resolve } from "node:path";

const useExternalServer = process.env.E2E_EXTERNAL_SERVER === "1";
const baseURL = process.env.E2E_BASE_URL ?? (useExternalServer
  ? "http://127.0.0.1:3100"
  : "https://127.0.0.1:3100");
const usesTls = new URL(baseURL).protocol === "https:";
const chromiumExecutablePath = process.env.E2E_CHROMIUM_EXECUTABLE_PATH;
const frontendDirectory = process.cwd();
const repositoryDirectory = resolve(frontendDirectory, "..");
const backendDirectory = resolve(repositoryDirectory, "backend");
const fakeProxySecret = "playwright-fake-proxy-secret-32-bytes-minimum";
// Windows may reserve 8100 in an excluded TCP port range; allow an override.
const fakeAgentPort = process.env.E2E_FAKE_AGENT_PORT ?? "8100";
const fakeAgentOrigin = `http://127.0.0.1:${fakeAgentPort}`;

export const frontendWebServer = {
  command: usesTls
    ? "node e2e/support/frontend-tls-server.mjs --hostname 127.0.0.1 --port 3100"
    : "corepack pnpm@10.15.1 dev --hostname 127.0.0.1 --port 3100",
  url: baseURL,
  ignoreHTTPSErrors: usesTls,
  reuseExistingServer: false,
  timeout: 120_000,
  env: {
    API_PROXY_URL: fakeAgentOrigin,
    OTAKUNEKO_FRONTEND_PROXY_SECRET: fakeProxySecret,
    PLAYWRIGHT_TEST: "1",
  },
};

export const fakeAgentApiServer = {
  command:
    "uv run --locked python ../frontend/e2e/support/agent_fake_server.py",
  cwd: backendDirectory,
  url: `${fakeAgentOrigin}/__e2e_readyz`,
  reuseExistingServer: false,
  timeout: 120_000,
  env: {
    E2E_PUBLIC_ORIGIN: baseURL,
    E2E_FAKE_AGENT_PORT: fakeAgentPort,
    PYTHONUNBUFFERED: "1",
  },
};

export default defineConfig({
  testDir: "./e2e",
  outputDir: ".runtime/frontend-qa/test-results",
  forbidOnly: Boolean(process.env.CI),
  retries: 0,
  workers: 1,
  reporter: [
    ["list"],
    [
      "html",
      { outputFolder: ".runtime/frontend-qa/html-report", open: "never" },
    ],
  ],
  use: {
    baseURL,
    ignoreHTTPSErrors: usesTls,
    browserName: "chromium",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    ...(chromiumExecutablePath
      ? { launchOptions: { executablePath: chromiumExecutablePath } }
      : {}),
  },
  projects: [
    {
      name: "desktop",
      testMatch: "**/*.mock.spec.ts",
      use: { viewport: { width: 1440, height: 900 } },
    },
    {
      name: "fake-backend",
      testMatch: "**/*.fake.spec.ts",
      use: { viewport: { width: 1440, height: 900 } },
    },
    {
      name: "tablet",
      testMatch: "**/*.mock.spec.ts",
      use: { viewport: { width: 768, height: 1024 } },
    },
    {
      name: "mobile",
      testMatch: "**/*.mock.spec.ts",
      use: { ...devices["iPhone 13"], viewport: { width: 390, height: 844 } },
    },
  ],
  webServer: useExternalServer
    ? undefined
    : [fakeAgentApiServer, frontendWebServer],
});
