import { expect, test, type Page } from "@playwright/test";
import {
  clearFakeAgentSessions,
  MODEL_CREDENTIAL,
  seedChatModel,
} from "./support/seedChatModel";

const FAKE_AGENT_ORIGIN = "http://127.0.0.1:8100";
const LOCAL_SETUP_VALUE = "playwright-fake-setup-secret";

let pageErrors: string[];

test.beforeEach(async ({ page }) => {
  pageErrors = [];
  page.on("pageerror", (error) => pageErrors.push(error.message));
  test.info().annotations.push({
    type: "synthetic-usage",
    description:
      "Model usage in this spec is deterministic synthetic fixture data emitted by agent_fake_server.py, not real provider telemetry.",
  });
  // Session title generation is a separate BYOK request. Keep fake-backend
  // browser runs fully offline even after successful Agent runs.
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
  }, LOCAL_SETUP_VALUE);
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

function usageStatus(page: Page) {
  return page.getByTestId("run-usage-status");
}

function usageTrigger(page: Page) {
  return page.getByTestId("run-usage-trigger");
}

async function sendPrompt(page: Page, prompt: string) {
  await page.getByTestId("chat-composer").locator("textarea").fill(prompt);
  await page.getByRole("button", { name: "Send" }).click();
}

async function releaseUsage(page: Page, name: string) {
  const response = await page.request.post(
    `${FAKE_AGENT_ORIGIN}/__e2e_usage_release/${name}`,
  );
  expect(response.ok()).toBe(true);
}

function usagePopover(page: Page) {
  return page.locator(".ant-popover").filter({ hasText: "模型用量" });
}

async function openUsageDetails(page: Page) {
  await usageTrigger(page).click();
  const popover = usagePopover(page);
  await expect(popover).toBeVisible();
  return popover;
}

test("desktop status settles the first model call and explains its usage in a popover", async ({
  page,
}) => {
  await bootstrapChatPage(page);
  await sendPrompt(page, "usage complete only");
  await expect(page.getByRole("button", { name: "Stop" })).toBeVisible();
  await expect(usageStatus(page)).toHaveCount(0);

  await releaseUsage(page, "usage-complete");
  const status = usageStatus(page);
  await expect(status).toContainText("120 tok", { timeout: 20_000 });
  await expect(status).toContainText("缓存命中 64%");
  await expect(status).not.toContainText("部分统计");
  await expect(page.getByTestId("run-usage-model-time")).toContainText("800ms");
  await expect(status).toHaveAttribute("data-run-state", "terminal");

  // Hover opens the popover without a click; Escape dismisses it.
  await usageTrigger(page).hover();
  await expect(usagePopover(page)).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(usagePopover(page)).toBeHidden();

  const popover = await openUsageDetails(page);
  await expect(popover).toContainText("模型用量");
  await expect(page.getByTestId("run-usage-total")).toHaveText("120 tok");
  await expect(popover).toContainText("缓存命中率");
  await expect(popover).toContainText("64.0%");
  await expect(popover).toContainText("未缓存输入");
  await expect(popover).toContainText("36 tok");
  await expect(popover).toContainText("缓存读取");
  await expect(popover).toContainText("64 tok");
  await expect(popover).toContainText("输出");
  await expect(popover).toContainText("20 tok");
  await expect(popover).not.toContainText("首字延迟");
  await expect(popover).not.toContainText("第 1 次调用");
  await expect(page.getByTestId("run-usage-note")).toHaveCount(0);
  await expect(page.locator("body")).not.toContainText(MODEL_CREDENTIAL);

  test.info().attach("run-usage-status", {
    body: await status.innerText(),
    contentType: "text/plain",
  });
  test.info().attach("run-usage-popover", {
    body: await popover.innerText(),
    contentType: "text/plain",
  });
});

test("a tool round keeps the status running with unknown totals while approval is pending", async ({
  page,
}) => {
  await bootstrapChatPage(page);
  await sendPrompt(page, "usage tool complete");
  const status = usageStatus(page);

  const approval = page.getByRole("region", { name: "待审批操作" });
  await expect(approval).toBeVisible({ timeout: 15_000 });
  await expect(status).toBeVisible({ timeout: 15_000 });
  await expect(status).toHaveAttribute("data-run-state", "running");
  await expect(page.getByTestId("run-usage-model-time")).toContainText(
    "运行中",
  );
  await expect(usageTrigger(page)).toContainText("—");
  await expect(usageTrigger(page)).not.toContainText("部分统计");

  // Settle the Run so the next test can delete its Session.
  await approval.getByRole("button", { name: "允许本次操作" }).click();
  await expect(approval).toBeHidden({ timeout: 15_000 });
  await releaseUsage(page, "usage-tool");
  await expect(page.getByText("Fake usage answer.")).toBeVisible({
    timeout: 20_000,
  });
});

test("a tool round accumulates both model calls once the approved run settles", async ({
  page,
}) => {
  await bootstrapChatPage(page);
  await sendPrompt(page, "usage tool complete");
  const status = usageStatus(page);

  const approval = page.getByRole("region", { name: "待审批操作" });
  await expect(approval).toBeVisible({ timeout: 15_000 });
  await expect(usageTrigger(page)).toContainText("—", { timeout: 15_000 });

  await approval.getByRole("button", { name: "允许本次操作" }).click();
  await expect(approval).toBeHidden({ timeout: 15_000 });
  await releaseUsage(page, "usage-tool");
  await expect(page.getByText("Fake usage answer.")).toBeVisible({
    timeout: 20_000,
  });

  // The resume command commits durable model events before it returns; the live
  // watch must replay from the pre-command cursor so no reload is needed.
  await expect(status).toContainText("108 tok", { timeout: 20_000 });
  await expect(status).toContainText("缓存命中 66%");
  await expect(status).toContainText("部分统计");
  await expect(status).toHaveAttribute("data-run-state", "terminal");
  await expect(page.getByTestId("run-usage-model-time")).toContainText("8ms");

  const popover = await openUsageDetails(page);
  await expect(page.getByTestId("run-usage-total")).toHaveText("108 tok");
  await expect(popover).toContainText("66.6%");
  await expect(popover).toContainText("32 tok");
  await expect(popover).toContainText("64 tok");
  await expect(popover).toContainText("12 tok");
  await expect(page.getByTestId("run-usage-note")).toContainText(
    "1 次调用缺少完整用量",
  );
  await expect(page.getByTestId("run-usage-note")).toContainText(
    "缓存命中率仅覆盖 1/2 次调用",
  );
  test.info().attach("run-usage-popover", {
    body: await popover.innerText(),
    contentType: "text/plain",
  });
});

test("reload replays the same usage numbers from durable events", async ({
  page,
}) => {
  await bootstrapChatPage(page);
  await sendPrompt(page, "usage complete only");
  await releaseUsage(page, "usage-complete");
  const status = usageStatus(page);
  await expect(status).toContainText("120 tok", { timeout: 20_000 });
  await expect(status).toHaveAttribute("data-run-state", "terminal");
  await expect(page.getByTestId("run-usage-model-time")).toContainText("800ms");
  const beforeReload = await status.innerText();

  await page.reload();
  await expect(page.getByTestId("chat-composer")).toBeVisible();
  await expect(usageStatus(page)).toContainText("120 tok", {
    timeout: 20_000,
  });
  await expect(usageStatus(page)).toHaveAttribute("data-run-state", "terminal");
  await expect(page.getByTestId("run-usage-model-time")).toContainText("800ms");
  expect(await usageStatus(page).innerText()).toBe(beforeReload);
});

test("switching Sessions keeps each Run's usage scoped to its own chat", async ({
  page,
}) => {
  await bootstrapChatPage(page);
  await sendPrompt(page, "usage complete only");
  await releaseUsage(page, "usage-complete");
  const status = usageStatus(page);
  await expect(status).toContainText("120 tok", { timeout: 20_000 });
  await expect(status).toContainText("缓存命中 64%");

  await expect(page.getByTestId("session-item")).toHaveCount(1, {
    timeout: 20_000,
  });
  const firstSessionId = await page
    .getByTestId("session-item")
    .first()
    .getAttribute("data-session-id");
  expect(firstSessionId).toBeTruthy();
  const firstSessionItem = page.locator(
    `[data-testid="session-item"][data-session-id="${firstSessionId}"]`,
  );

  await page.getByRole("button", { name: "新建会话" }).click();
  await expect(page.getByTestId("session-item")).toHaveCount(2, {
    timeout: 20_000,
  });
  await expect(status).toHaveCount(0);

  await sendPrompt(page, "usage partial");
  await releaseUsage(page, "usage-partial");
  await expect(status).toContainText("部分统计", { timeout: 20_000 });
  await expect(status).toContainText("缓存命中 0%");
  await expect(usageTrigger(page)).toContainText("—");
  await expect(page.getByTestId("run-usage-model-time")).toContainText("42ms");

  const popover = await openUsageDetails(page);
  await expect(page.getByTestId("run-usage-total")).toHaveText("—");
  await expect(popover).toContainText("0%");
  await expect(popover).toContainText("50 tok");
  await expect(popover).toContainText("0 tok");
  await page.keyboard.press("Escape");

  await firstSessionItem.locator("button").first().click();
  await expect(status).toContainText("120 tok", { timeout: 20_000 });
  await expect(status).not.toContainText("50 tok");
  await expect(firstSessionItem).toHaveAttribute("data-active", "true");
});

test("a Run without any reported usage still renders a stable missing-value status", async ({
  page,
}) => {
  await bootstrapChatPage(page);
  await sendPrompt(page, "usage missing");
  await releaseUsage(page, "usage-missing");
  const status = usageStatus(page);
  await expect(status).toContainText("部分统计", { timeout: 20_000 });
  await expect(status).toContainText("—");
  await expect(page.getByTestId("run-usage-model-time")).toContainText("30ms");

  const popover = await openUsageDetails(page);
  await expect(page.getByTestId("run-usage-total")).toHaveText("—");
  await expect(page.getByTestId("run-usage-note")).toContainText(
    "1 次调用缺少完整用量",
  );
  await expect(popover).not.toContainText("0 tok");
});

test("the usage status fits a 390x844 viewport without horizontal overflow", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await bootstrapChatPage(page);
  await sendPrompt(page, "usage complete only");
  await releaseUsage(page, "usage-complete");
  const status = usageStatus(page);
  await expect(status).toContainText("120 tok", { timeout: 20_000 });

  // Narrow mobile viewports (390px) still have room for the cache rate without overflowing.
  await expect(page.getByTestId("run-usage-cache-rate")).toBeVisible();
  await expect(usageTrigger(page)).toContainText("120 tok");

  const overflow = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    clientWidth: document.documentElement.clientWidth,
  }));
  expect(overflow.scrollWidth).toBeLessThanOrEqual(overflow.clientWidth);

  const statusBox = await status.boundingBox();
  expect(statusBox).not.toBeNull();
  if (statusBox) {
    expect(statusBox.x).toBeGreaterThanOrEqual(0);
    expect(statusBox.x + statusBox.width).toBeLessThanOrEqual(390);
    expect(statusBox.y).toBeGreaterThanOrEqual(0);
  }
  await expect(page.getByTestId("composer-card")).toBeVisible();
  await expect(usageTrigger(page)).toBeVisible();
});
