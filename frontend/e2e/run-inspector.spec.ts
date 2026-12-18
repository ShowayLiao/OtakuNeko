import { spawn, spawnSync, type ChildProcess } from "node:child_process";
import { existsSync } from "node:fs";
import https from "node:https";
import { resolve } from "node:path";
import { test, expect, type Page } from "@playwright/test";

/**
 * Browser acceptance for the independent Run Inspector build (V2-9).
 *
 * The spec starts the scripted backend support app (real HTTP/Auth/Inspector
 * routes over SQLite + scripted fakes) and the trusted same-origin front over
 * TLS, then drives the real `/run-inspector/` build in Chromium. Both servers
 * are read-only: the backend support app never executes runtime commands.
 */

const FRONTEND_DIR = resolve(__dirname, "..");
const REPO_DIR = resolve(FRONTEND_DIR, "..");
const BACKEND_DIR = resolve(REPO_DIR, "backend");
const INSPECTOR_DIST = resolve(REPO_DIR, "run-inspector", "dist");
const BASE = process.env.E2E_INSPECTOR_BASE_URL ?? "https://localhost:3443";
const PROXY_SECRET = "synthetic-frontend-proxy-secret-with-32-bytes";

/**
 * The sandbox's first `openssl` on PATH can point at an install whose compiled
 * config file is missing. Prefer the bundled Git OpenSSL, which is self
 * contained, unless the caller names an explicit binary.
 */
function resolveOpenssl(): string | undefined {
  const candidates = [
    process.env.E2E_OPENSSL,
    "C:\\Program Files\\Git\\usr\\bin\\openssl.exe",
    "C:\\ProgramData\\anaconda3\\Library\\bin\\openssl.exe",
  ];
  return candidates.find((candidate): candidate is string =>
    Boolean(candidate && existsSync(candidate)),
  );
}

interface Seed {
  base_url: string;
  session_id: string;
  session_id_secondary: string;
  run_ids: Record<string, string>;
}

let backend: ChildProcess | undefined;
let frontend: ChildProcess | undefined;
let seed: Seed;
const backendLog: string[] = [];
const frontendLog: string[] = [];

function capture(child: ChildProcess, sink: string[], label: string): void {
  child.stdout?.on("data", (chunk: Buffer) => sink.push(chunk.toString("utf8")));
  child.stderr?.on("data", (chunk: Buffer) => sink.push(chunk.toString("utf8")));
  child.on("exit", (code) => sink.push(`[${label} exited ${code}]`));
}

function waitForJsonLine(child: ChildProcess, timeoutMs: number): Promise<Seed> {
  return new Promise((resolvePromise, reject) => {
    let buffer = "";
    const timer = setTimeout(() => {
      reject(new Error(`support app did not print its seed JSON in ${timeoutMs}ms`));
    }, timeoutMs);
    child.stdout?.on("data", (chunk: Buffer) => {
      buffer += chunk.toString("utf8");
      const newline = buffer.indexOf("\n");
      if (newline < 0) return;
      clearTimeout(timer);
      try {
        resolvePromise(JSON.parse(buffer.slice(0, newline)) as Seed);
      } catch (error) {
        reject(error);
      }
    });
    child.on("exit", (code) => {
      clearTimeout(timer);
      reject(new Error(`support app exited ${code} before printing its seed`));
    });
  });
}

function probeFront(): Promise<boolean> {
  return new Promise((resolvePromise) => {
    const request = https.get(
      `${BASE}/run-inspector/`,
      { rejectUnauthorized: false, timeout: 2_000 },
      (response) => {
        response.resume();
        resolvePromise(response.statusCode === 200);
      },
    );
    request.on("timeout", () => {
      request.destroy();
      resolvePromise(false);
    });
    request.on("error", () => resolvePromise(false));
  });
}

async function waitForFront(timeoutMs: number): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (await probeFront()) return;
    await new Promise((resolvePromise) => setTimeout(resolvePromise, 500));
  }
  throw new Error(`frontend did not serve ${BASE}/run-inspector/ in ${timeoutMs}ms`);
}

function stopChild(child: ChildProcess | undefined): void {
  if (!child || child.exitCode !== null || child.signalCode !== null) return;
  if (process.platform === "win32" && child.pid !== undefined) {
    spawnSync("taskkill", ["/pid", String(child.pid), "/T", "/F"], { stdio: "ignore" });
    return;
  }
  child.kill("SIGTERM");
}

test.beforeAll(async () => {
  const uvCache = resolve(REPO_DIR, ".uv-cache");
  backend = spawn(
    "uv",
    ["run", "--locked", "python", "-m", "tests.backend.support.inspector_browser_app"],
    {
      cwd: BACKEND_DIR,
      env: {
        ...process.env,
        UV_CACHE_DIR: uvCache,
        PYTHONUNBUFFERED: "1",
        PYTHONIOENCODING: "utf-8",
      },
      stdio: ["ignore", "pipe", "pipe"],
    },
  );
  capture(backend, backendLog, "support-app");
  seed = await waitForJsonLine(backend, 120_000);

  frontend = spawn(
    process.execPath,
    [
      "e2e/support/frontend-tls-server.mjs",
      "--hostname",
      "localhost",
      "--port",
      "3443",
    ],
    {
      cwd: FRONTEND_DIR,
      env: {
        ...process.env,
        NODE_ENV: "development",
        PLAYWRIGHT_TEST: "1",
        API_PROXY_URL: seed.base_url,
        OTAKUNEKO_FRONTEND_PROXY_SECRET: PROXY_SECRET,
        OTAKUNEKO_INSPECTOR_DIR: INSPECTOR_DIST,
        ...(resolveOpenssl() ? { E2E_OPENSSL: resolveOpenssl() } : {}),
      },
      stdio: ["ignore", "pipe", "pipe"],
    },
  );
  capture(frontend, frontendLog, "frontend");
  await waitForFront(240_000);
});

test.afterAll(async () => {
  stopChild(frontend);
  stopChild(backend);
  frontend = undefined;
  backend = undefined;
});

async function login(page: Page): Promise<void> {
  const response = await page.request.post(`${BASE}/api/v2/auth/sessions/local`, {
    headers: { Origin: BASE },
  });
  expect(response.status(), await response.text()).toBe(200);
}

function inspectorUrl(runId: string, view: string, extra = ""): string {
  const params = new URLSearchParams({
    session_id: seed.session_id,
    run_id: runId,
    view,
  });
  return `${BASE}/run-inspector/?${params.toString()}${extra}`;
}

async function openRun(page: Page, runId: string, view: string): Promise<void> {
  await page.goto(inspectorUrl(runId, view));
  await expect(page.locator(".run-header")).toContainText(runId, { timeout: 60_000 });
}

test.describe.configure({ mode: "serial" });

test("workspace: graph deep link renders evidenced operations, export and share", async ({
  page,
}) => {
  const pageErrors: string[] = [];
  page.on("pageerror", (error) => pageErrors.push(String(error)));
  await login(page);
  await openRun(page, "run-long-tool-46100", "graph");

  await expect(page.getByTestId("graph-view")).toBeVisible();
  // Graph renders React Flow nodes once ELK layout finishes; the text fallback
  // is also acceptable evidence of a rendered projection.
  await expect
    .poll(
      async () =>
        (await page.locator(".react-flow__node").count()) +
        (
          await page
            .locator(
              "[data-testid='graph-text-ops'], [data-testid='graph-text-rounds'], [data-testid='graph-text-relations']",
            )
            .count()
        ),
      { timeout: 60_000 },
    )
    .toBeGreaterThan(0);

  const downloadPromise = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export JSON" }).click();
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toContain("run-long-tool-46100");

  await expect(page.getByRole("button", { name: "Copy link" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Health" })).toBeVisible();
  expect(pageErrors).toEqual([]);
});

test("trace: 46.1s tool is selectable, freeze pins the visible prefix and resumes live", async ({
  page,
}) => {
  await login(page);
  await openRun(page, "run-long-tool-46100", "trace");
  await expect(page.getByTestId("trace-domain")).toBeVisible();

  // 46.1 s is the evidenced tool span; the row label carries the duration.
  const toolRow = page.locator(".waterfall-row", { hasText: /46\.1 ?s|46,100/ }).first();
  await expect(toolRow).toBeVisible({ timeout: 30_000 });
  await toolRow.locator(".waterfall-label button").first().click();
  await expect(page.getByTestId("operation-detail")).toBeVisible();
  await expect(page.getByTestId("operation-detail")).toContainText(/tool/i);

  await page.getByRole("button", { name: "Freeze prefix" }).click();
  await expect(page.getByTestId("replay-position")).toBeVisible();
  await expect(page.getByTestId("live-status")).toContainText(/paused|frozen/i);

  await page.getByRole("button", { name: "Resume live" }).click();
  await expect(page.getByTestId("replay-position")).toContainText("following", {
    timeout: 30_000,
  });
  await expect(page.getByTestId("live-status")).not.toContainText("paused");
  await expect(page.getByRole("button", { name: "Freeze prefix" })).toBeVisible();
});

test("sequence and events views expose the same durable operations", async ({ page }) => {
  await login(page);
  await openRun(page, "run-long-tool-46100", "sequence");
  await expect(page.getByTestId("sequence-view")).toBeVisible();
  await expect(page.getByTestId("sequence-stats")).toBeVisible();
  await expect(page.getByTestId("sequence-participant-header").first()).toBeVisible();
  await expect(page.getByTestId("sequence-lifeline").first()).toBeVisible();

  // Completed rounds start collapsed; expand so their activations are rendered.
  const round = page.getByTestId("sequence-round-marker").first();
  await expect(round).toBeVisible();
  if ((await round.getAttribute("aria-expanded")) === "false") {
    await round.click();
  }

  const activation = page
    .locator('[data-testid="sequence-activation"][title*="kind=tool"]')
    .first();
  await expect(activation).toBeVisible({ timeout: 30_000 });
  await activation.click();
  await expect(page.getByTestId("operation-detail")).toBeVisible();

  await page.getByRole("button", { name: "Events", exact: true }).click();
  await expect(page.getByTestId("events-page-status")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId("event-row").first()).toBeVisible();
});

test("workbench panes resize by keyboard and the view toggles fullscreen", async ({ page }) => {
  await login(page);
  await openRun(page, "run-long-tool-46100", "graph");

  const workbench = page.locator(".app-workbench");
  const before = await workbench.evaluate((node) =>
    getComputedStyle(node).getPropertyValue("--pane-left").trim(),
  );
  const separator = page.getByRole("separator", { name: "Resize run list pane" });
  await separator.focus();
  await separator.press("ArrowRight");
  await expect
    .poll(async () =>
      workbench.evaluate((node) =>
        getComputedStyle(node).getPropertyValue("--pane-left").trim(),
      ),
    )
    .not.toBe(before);

  await page.getByRole("button", { name: "Fullscreen" }).click();
  await expect(page.locator(".view-surface.is-fullscreen")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.locator(".view-surface.is-fullscreen")).toHaveCount(0);

  // Collapsing both side panes must leave the workspace column in its own grid
  // track; a placeholder splitter used to shift it into a 6px track (blank page).
  await page.getByRole("button", { name: "Runs", exact: true }).click();
  await page.getByRole("button", { name: "Details", exact: true }).click();
  const centerColumn = page.locator("main.app-workbench > .center-column");
  await expect(centerColumn).toBeVisible();
  await expect
    .poll(async () => (await centerColumn.boundingBox())?.width ?? 0)
    .toBeGreaterThan(600);
  await page.reload({ waitUntil: "domcontentloaded" });
  await expect(centerColumn).toBeVisible();
  await expect
    .poll(async () => (await centerColumn.boundingBox())?.width ?? 0)
    .toBeGreaterThan(600);
});

test("replay prefix API never exposes events beyond the frozen through", async ({ page }) => {
  await login(page);
  const response = await page.request.get(
    `${BASE}/api/v2/agent/sessions/${seed.session_id}/runs/run-frozen-prefix/inspector/snapshot?through=2`,
  );
  expect(response.status()).toBe(200);
  const snapshot = (await response.json()) as {
    through_sequence: number;
    events: Array<{ sequence: number | string }>;
    operations: unknown[];
  };
  expect(snapshot.through_sequence).toBe(2);
  expect(snapshot.events.length).toBeGreaterThan(0);
  // The wire contract serializes Journal sequences as strings; the client
  // normalizes them to numbers, so compare numerically here.
  for (const event of snapshot.events) expect(Number(event.sequence)).toBeLessThanOrEqual(2);

  const outOfRange = await page.request.get(
    `${BASE}/api/v2/agent/sessions/${seed.session_id}/runs/run-old-history/inspector/snapshot?through=1`,
  );
  expect(outOfRange.status()).toBe(400);
  expect(await outOfRange.text()).toContain("through_out_of_retention");
});
