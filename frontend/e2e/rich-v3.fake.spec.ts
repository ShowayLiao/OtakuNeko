import { expect, test, type Locator, type Page, type Request } from "@playwright/test";

import {
  clearFakeAgentSessions,
  seedChatModel,
} from "./support/seedChatModel";

/**
 * Rich Content v3 (`spec_version: 3`, `:::otaku-ui-v3 `) real-chain coverage
 * against the Playwright fake backend (ZERO capability mocking — verifies the
 * real default `[1, 2, 3]` negotiation end-to-end).
 */

const LOCAL_SETUP_SECRET = "playwright-fake-setup-secret";
const FAKE_SERVER_ORIGIN = "http://127.0.0.1:8100";
const V3_PROMPT = "帮我总结本周追番进度、排期并给出模型设置入口（v3 验收）。";
const V3_FOLLOWUP = "按这份 v3 摘要继续。";

test.setTimeout(120_000);

test.beforeEach(async ({ page }) => {
  await page.route("**/api/v2/agent/sessions/*/title", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ schema_version: "1.0", title: "Rich v3 session" }),
    }),
  );
});

async function setupLocalOwner(page: Page): Promise<void> {
  const setup = await page.evaluate(
    async (secret) => {
      const response = await fetch("/api/v2/auth/setup", {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          "X-Local-Setup-Secret": secret,
        },
        body: JSON.stringify({ display_name: "Rich v3 Browser Owner" }),
      });
      return response.status;
    },
    LOCAL_SETUP_SECRET,
  );
  if (setup === 201) return;
  const status = await page.evaluate(async () => {
    const response = await fetch("/api/v2/auth/sessions/local", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: "{}",
    });
    return response.status;
  });
  expect(status, "local owner must be available for the fake backend").toBe(200);
  await page.evaluate(() => {
    window.dispatchEvent(new Event("agent:identity-changed"));
  });
}

async function releaseV3Slice(page: Page, index: number): Promise<void> {
  const response = await page.request.post(
    `${FAKE_SERVER_ORIGIN}/__e2e_rich_v3_release/${index}`,
  );
  expect(response.ok(), `release rich v3 slice ${index}`).toBe(true);
}

function observeRunPosts(page: Page): Array<{ body: unknown }> {
  const posts: Array<{ body: unknown }> = [];
  page.on("request", (request: Request) => {
    if (
      request.method() === "POST" &&
      /\/api\/v2\/agent\/sessions\/[^/]+\/runs$/.test(new URL(request.url()).pathname)
    ) {
      posts.push({ body: request.postDataJSON() });
    }
  });
  return posts;
}

async function openChat(page: Page): Promise<void> {
  await page.goto("/");
  await setupLocalOwner(page);
  await clearFakeAgentSessions(page);
  await seedChatModel(page);
  await page.reload();
  await expect(page.getByTestId("chat-composer")).toBeVisible();
  await expect(page.getByRole("button", { name: "Send" })).toBeEnabled();
}

function liveAssistant(page: Page): Locator {
  return page.locator('article[data-message-role="assistant"]').last();
}

async function sendPrompt(page: Page, text: string): Promise<void> {
  const input = page.getByTestId("chat-composer").locator("textarea");
  await input.fill(text);
  await page.getByRole("button", { name: "Send" }).click();
}

test("rich content v3 negotiates spec_version 3, fail-closes ScheduleTimeline, gates Navigate, persists on reload, and summarizes history", async ({
  page,
}) => {
  const runPosts = observeRunPosts(page);
  await openChat(page);

  await sendPrompt(page, V3_PROMPT);

  try {
    // Real default capability negotiation MUST send genui: { spec_version: 3 }.
    await expect.poll(() => runPosts.length).toBe(1);
    expect(runPosts[0].body).toMatchObject({
      genui: { spec_version: 3 },
    });

    const assistant = liveAssistant(page);
    await expect(assistant).toBeVisible();
    await expect(assistant).toContainText("这是你的 v3 综合看板。");
    await expect(assistant.getByTestId("rich-block")).toHaveCount(0);

    // Release slice 1: Navigate + spoofed-committed ScheduleTimeline + PeriodicReport.
    await releaseV3Slice(page, 1);
    await expect(assistant.getByTestId("rich-block")).toHaveCount(3);

    // Navigate MUST remain disabled/inert while streaming.
    const navButton = assistant.getByTestId("restricted-nav-button");
    await expect(navButton).toBeDisabled();

    // Fail-closed ScheduleTimeline: model spoofed `committed`, UI must show 「计划预览」!
    const provenance = assistant.getByTestId("rich-schedule-provenance");
    await expect(provenance).toContainText("计划预览");
    await expect(provenance).not.toContainText("已添加");

    // PeriodicReport + WatchProgressBar rendered cleanly without raw protocol text.
    await expect(assistant).toContainText("本周追番周报");
    await expect(assistant).toContainText("葬送的芙莉莲");
    await expect(assistant).not.toContainText(":::otaku-ui-v3");

    // Release final slice: once settled, Navigate becomes enabled.
    await releaseV3Slice(page, 2);
    await expect(assistant).toContainText("以上内容全部按 v3 协议渲染。");
    await expect(page.getByRole("button", { name: "Send" })).toBeEnabled();
  } finally {
    // Best-effort release both gates so an assertion failure mid-stream never
    // leaves an active Run open on the shared fake backend for later specs.
    for (const index of [1, 2]) {
      await page.request
        .post(`${FAKE_SERVER_ORIGIN}/__e2e_rich_v3_release/${index}`)
        .catch(() => {});
    }
  }

  // History restore: reload keeps v3 blocks and zero write requests.
  const writeRequests: string[] = [];
  const writeListener = (request: Request) => {
    const method = request.method();
    const path = new URL(request.url()).pathname;
    if (
      (method === "POST" || method === "PUT" || method === "PATCH" || method === "DELETE") &&
      path.startsWith("/api/v2/") &&
      !path.endsWith("/agent/models/capabilities") &&
      !path.endsWith("/title") &&
      !/^\/api\/v2\/agent\/sessions\/[^/]+\/read$/.test(path)
    ) {
      writeRequests.push(`${method} ${path}`);
    }
  };
  page.on("request", writeListener);

  await page.reload();
  const restored = page
    .locator('article[data-message-role="assistant"]')
    .filter({ hasText: "这是你的 v3 综合看板。" })
    .last();
  await expect(restored.getByTestId("rich-block")).toHaveCount(3);
  await expect(restored.getByTestId("rich-schedule-provenance")).toContainText("计划预览");
  await expect(restored.getByTestId("rich-schedule-provenance")).not.toContainText("已添加");
  await expect(restored.getByTestId("restricted-nav-button")).toBeEnabled();

  // Follow-up turn must receive deterministic v3 summaries (never raw :::otaku-ui-v3 JSON).
  page.off("request", writeListener);
  expect(writeRequests, "history reload must fire zero write requests").toEqual([]);

  await sendPrompt(page, V3_FOLLOWUP);
  await expect(page.locator('article[data-message-role="assistant"]').last()).toContainText(
    "已收到你的 v3 摘要追问。",
  );
  await expect(page.getByRole("button", { name: "Send" })).toBeEnabled();
  const captured = await page.request.get(`${FAKE_SERVER_ORIGIN}/__e2e_model_requests`);
  expect(captured.ok()).toBe(true);
  const capturedBody = (await captured.json()) as {
    requests: Array<{ messages: Array<{ role: string; content: string }> }>;
  };
  const followupReq = capturedBody.requests.find((req) =>
    req.messages.some(
      (m) => m.role.toLowerCase().includes("user") && m.content.includes(V3_FOLLOWUP),
    ),
  );
  expect(followupReq, "follow-up model call must be captured").toBeTruthy();
  const assistantHistory = (followupReq?.messages ?? [])
    .filter((m) => m.role.toLowerCase() === "assistant")
    .map((m) => m.content)
    .join("\n");
  expect(assistantHistory).not.toContain(":::otaku-ui-v3");
  expect(assistantHistory).toContain("Navigate(settings:section=ai.models)");
  expect(assistantHistory).toContain("ScheduleTimeline《本周观影安排》");
  expect(assistantHistory).toContain("PeriodicReport(month，《本周追番周报》");

  // Settled Navigate click routes to /console/models with zero write requests!
  writeRequests.length = 0;
  page.on("request", writeListener);
  await restored.getByTestId("restricted-nav-button").click();
  await expect(page).toHaveURL(/\/console\/models$/);
  page.off("request", writeListener);
  expect(writeRequests, "Navigate click must fire zero write requests").toEqual([]);
});
