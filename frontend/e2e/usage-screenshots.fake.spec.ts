import { mkdirSync } from "node:fs";
import { resolve } from "node:path";

import { expect, test, type Page } from "@playwright/test";

import {
  clearFakeAgentSessions,
  seedChatModel,
} from "./support/seedChatModel";

/**
 * Opt-in screenshot harness for the Token Usage status bar / popover.
 *
 * Run with `CAPTURE_USAGE_SCREENS=1` and `--project=fake-backend` to write the
 * after screenshots used by `docs/reports/Token-Usage-Optimization.md`. The
 * spec is skipped in CI.
 */

const FAKE_AGENT_ORIGIN = "http://127.0.0.1:8100";
const LOCAL_SETUP_SECRET = "playwright-fake-setup-secret";
const OUTPUT_DIR = resolve(__dirname, "../../docs/reports/assets/token-usage");

let pageErrors: string[];

test.skip(
  process.env.CAPTURE_USAGE_SCREENS !== "1",
  "screenshot capture is opt-in (CAPTURE_USAGE_SCREENS=1)",
);

test.beforeEach(async ({ page }) => {
  pageErrors = [];
  page.on("pageerror", (error) => pageErrors.push(error.message));
  await page.route("**/api/v2/agent/sessions/*/title", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ schema_version: "1.0", title: "Fake session" }),
    }),
  );
});

test.afterEach(() => {
  expect(pageErrors).toEqual([]);
});

async function setupLocalOwner(page: Page) {
  const setup = await page.evaluate(async (secret) => {
    const result = await fetch("/api/v2/auth/setup", {
      method: "POST",
      credentials: "same-origin",
      headers: {
        "Content-Type": "application/json",
        "X-Local-Setup-Secret": secret,
      },
      body: JSON.stringify({ display_name: "Fake Browser Owner" }),
    });
    return { status: result.status };
  }, LOCAL_SETUP_SECRET);
  if (setup.status !== 201) {
    const localSession = await page.evaluate(async () => {
      const result = await fetch("/api/v2/auth/sessions/local", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: "{}",
      });
      return result.status;
    });
    expect(localSession).toBe(200);
  }
  const reset = await page.evaluate(async () => {
    const list = await fetch("/api/v2/agent/sessions?limit=50", {
      credentials: "same-origin",
    });
    if (!list.ok) return { status: list.status, failures: [] as number[] };
    const body = (await list.json()) as {
      items: Array<{ session_id: string }>;
    };
    const failures: number[] = [];
    for (const session of body.items) {
      const response = await fetch(
        `/api/v2/agent/sessions/${encodeURIComponent(session.session_id)}`,
        { method: "DELETE", credentials: "same-origin" },
      );
      if (response.status !== 204 && response.status !== 404) {
        failures.push(response.status);
      }
    }
    return { status: list.status, failures };
  });
  expect(reset).toEqual({ status: 200, failures: [] });
  await page.evaluate(() =>
    window.dispatchEvent(new Event("agent:identity-changed")),
  );
}

async function bootstrapChatPage(page: Page) {
  await page.goto("/");
  await setupLocalOwner(page);
  await clearFakeAgentSessions(page);
  await seedChatModel(page);
  await page.reload();
  await expect(page.getByTestId("chat-composer")).toBeVisible();
  await expect(page.getByRole("button", { name: "Send" })).toBeEnabled();
}

async function releaseUsage(page: Page, name: string) {
  const response = await page.request.post(
    `${FAKE_AGENT_ORIGIN}/__e2e_usage_release/${name}`,
  );
  expect(response.ok()).toBe(true);
}

test("capture token usage status bar and popover", async ({ page }) => {
  mkdirSync(OUTPUT_DIR, { recursive: true });
  await bootstrapChatPage(page);

  await page
    .getByTestId("chat-composer")
    .locator("textarea")
    .fill("usage complete only");
  await page.getByRole("button", { name: "Send" }).click();
  await releaseUsage(page, "usage-complete");
  await expect(page.getByTestId("run-usage-status")).toContainText("120 tok", {
    timeout: 20_000,
  });

  const composer = page.getByTestId("chat-composer");
  await composer.screenshot({
    path: resolve(OUTPUT_DIR, "after-composer.png"),
  });

  await page.getByTestId("run-usage-trigger").click();
  const popover = page.locator(".ant-popover").filter({ hasText: "模型用量" });
  await expect(popover).toBeVisible();
  await popover.screenshot({
    path: resolve(OUTPUT_DIR, "after-popover.png"),
  });
  await page.keyboard.press("Escape");
  await expect(popover).toBeHidden();

  await page.setViewportSize({ width: 390, height: 844 });
  await expect(composer).toBeVisible();
  await expect(page.getByTestId("run-usage-status")).toBeVisible();
  await composer.screenshot({
    path: resolve(OUTPUT_DIR, "after-narrow.png"),
  });
});
