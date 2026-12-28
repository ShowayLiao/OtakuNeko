import { mkdirSync } from "node:fs";
import { resolve } from "node:path";

import { expect, test, type Locator, type Page, type Request } from "@playwright/test";

import {
  clearFakeAgentSessions,
  seedChatModel,
} from "./support/seedChatModel";

/**
 * R3 rich-content v2 real-chain coverage against the Playwright fake backend.
 *
 * The fake model (`e2e/support/agent_fake_server.py`, scenario
 * `rich-two-rounds`) answers a normal user prompt — no special token — with
 * explanatory text, one valid `:::otaku-ui-v2` MediaCollection line and
 * trailing text, streamed through HTTP gates so the spec can observe ordering
 * without sleeps. The second round captures the model-facing conversation so
 * this spec can prove the rich history reached the next model call.
 */

const LOCAL_SETUP_SECRET = "playwright-fake-setup-secret";
const FAKE_SERVER_ORIGIN =
  "http://127.0.0.1:" + (process.env.E2E_FAKE_AGENT_PORT ?? "8100");
const RICH_PROMPT = "推荐几部适合周末看的科幻电影，用卡片展示。";
const RICH_FOLLOWUP = "就按这三部来安排周末。";
const GENUI_PREFS_KEY = "nkn:genui:prefs:v1";
const SCREENS_DIR = resolve(__dirname, "../.artifacts/review-rich-r3/screens");

test.setTimeout(120_000);

test.beforeEach(async ({ page }) => {
  await page.route("**/api/v2/agent/sessions/*/title", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ schema_version: "1.0", title: "Rich session" }),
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
        body: JSON.stringify({ display_name: "Rich Browser Owner" }),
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

/** Release one controlled rich-content stream slice (gate releases the next). */
async function releaseRichSlice(page: Page, index: number): Promise<void> {
  const response = await page.request.post(
    `${FAKE_SERVER_ORIGIN}/__e2e_rich_release/${index}`,
  );
  expect(response.ok()).toBe(true);
}

function observeRunPosts(page: Page): Request[] {
  const posts: Request[] = [];
  page.on("request", (request) => {
    if (
      request.method() === "POST" &&
      /\/api\/v2\/agent\/sessions\/[^/]+\/runs$/.test(new URL(request.url()).pathname)
    ) {
      posts.push(request);
    }
  });
  return posts;
}

function liveAssistant(page: Page) {
  return page.locator('article[data-message-role="assistant"]').last();
}

function composer(page: Page) {
  return page.getByTestId("chat-composer");
}

function textbox(page: Page) {
  return composer(page).getByRole("textbox", { name: "消息内容" });
}

function screenshot(page: Page, name: string) {
  mkdirSync(SCREENS_DIR, { recursive: true });
  const project = test.info().project.name;
  return page.screenshot({
    path: resolve(SCREENS_DIR, `rich-fake-${project}-${name}.png`),
    fullPage: true,
  });
}

async function openChat(page: Page, options: { disabledGenui?: boolean } = {}) {
  if (options.disabledGenui) {
    await page.addInitScript((prefsKey) => {
      window.localStorage.setItem(
        prefsKey,
        JSON.stringify({ version: 1, enabled: false }),
      );
    }, GENUI_PREFS_KEY);
  }
  await page.goto("/");
  await setupLocalOwner(page);
  await clearFakeAgentSessions(page);
  await seedChatModel(page);
  // Start from a persisted empty session so that the initial restore cannot
  // race the first streamed answer on a cold dev server.
  const created = await page.evaluate(async () => {
    const response = await fetch("/api/v2/agent/sessions", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "Idempotency-Key": crypto.randomUUID(),
      },
      body: "{}",
    });
    return response.status;
  });
  expect(created).toBe(201);
  const restored = page.waitForResponse(
    (r) => r.url().includes("/transcript") && r.ok(),
  );
  await page.reload();
  await restored;
  await expect(composer(page)).toBeVisible();
  await expect(page.getByRole("button", { name: "新建会话" })).toBeVisible();
  await expect(page.locator("article[data-message-role]")).toHaveCount(0, {
    timeout: 15_000,
  });
  // The dev server may be compiling while parallel R3 work lands; wait for
  // hydration instead of a fixed sleep before the composer accepts input.
  await expect(textbox(page)).toBeEditable({ timeout: 30_000 });
  // Send stays disabled until the composer has text; only require hydration here.
  await expect(page.getByRole("button", { name: "Send" })).toBeVisible({
    timeout: 30_000,
  });
}

async function sendPrompt(page: Page, text: string): Promise<void> {
  await textbox(page).fill(text);
  const send = page.getByRole("button", { name: "Send" });
  await expect(send).toBeEnabled({ timeout: 15_000 });
  await send.click();
}

// The fake server keeps sessions in a shared temp DB, so a later test can boot
// with an earlier test's transcript restored. Wait until the restored history has
// stopped growing, then key the assertion off the new message's entry id.
async function waitForTranscriptSettled(page: Page): Promise<void> {
  const articles = page.locator("article[data-message-role]");
  let previous = -1;
  for (let attempt = 0; attempt < 40; attempt += 1) {
    const count = await articles.count();
    if (count === previous) return;
    previous = count;
    await page.waitForTimeout(150);
  }
}

async function sendAndWaitForReply(page: Page, text: string): Promise<Locator> {
  const articles = page.locator('article[data-message-role="assistant"]');
  await waitForTranscriptSettled(page);
  const beforeIds = await articles.evaluateAll((nodes) =>
    nodes.map((node) => node.getAttribute("data-entry-id") ?? ""),
  );
  await sendPrompt(page, text);
  await page.waitForFunction(
    (known) =>
      Array.from(document.querySelectorAll('article[data-message-role="assistant"]')).some(
        (node) => !known.includes(node.getAttribute("data-entry-id") ?? ""),
      ),
    beforeIds,
    { timeout: 45_000 },
  );
  const reply = articles.last();
  await expect(reply).toBeVisible();
  return reply;
}

test("rich content streams media cards in order and reaches the next model call", async ({
  page,
}) => {
  const runPosts = observeRunPosts(page);
  await openChat(page);

  await sendPrompt(page, RICH_PROMPT);

  const assistant = liveAssistant(page);
  await expect(assistant).toBeVisible();

  // First slice is plain text: no card may render yet.
  await expect(assistant).toContainText("先给你挑了三部适合周末一口气看完的科幻片。");
  await expect(assistant.getByTestId("rich-block")).toHaveCount(0);

  // Release the card line: one rich block with three media cards.
  await releaseRichSlice(page, 1);
  await expect(assistant.getByTestId("rich-block")).toHaveCount(1);
  await expect(assistant.getByTestId("rich-media-card")).toHaveCount(3);
  await expect(assistant).toContainText("黑客帝国");
  await expect(assistant).toContainText("星际穿越");
  await expect(assistant).toContainText("盗梦空间");
  await expect(assistant).toContainText("1999");
  await expect(assistant).toContainText("TMDB");
  await expect(assistant).toContainText("8.7");
  // Trailing text has not arrived yet: order is text -> block.
  await expect(assistant).not.toContainText("如果想要更轻松一点的");

  await releaseRichSlice(page, 2);
  await expect(assistant).toContainText("如果想要更轻松一点的，也可以换成《火星救援》。");
  await expect(page.getByRole("button", { name: "Send" })).toBeEnabled();
  expect(runPosts).toHaveLength(1);
  await screenshot(page, "rich-order-light");

  // History restore: same rich content rebuilt after refresh.
  await page.reload();
  const restored = page
    .locator('article[data-message-role="assistant"]')
    .filter({ hasText: "先给你挑了三部" })
    .last();
  await expect(restored.getByTestId("rich-block")).toHaveCount(1);
  await expect(restored.getByTestId("rich-media-card")).toHaveCount(3);
  await expect(restored).toContainText("如果想要更轻松一点的");
  // The model's recommendation is readable in the detail panel, never lost.
  await restored.getByRole("button", { name: "查看《黑客帝国》详情" }).click();
  const detail = page.getByTestId("rich-detail-panel");
  await expect(detail).toBeVisible();
  await expect(detail).toContainText("赛博朋克入门必看，动作与哲思并重。");
  await page.getByTestId("rich-detail-close").click();
  await expect(detail).toHaveCount(0);
  await screenshot(page, "rich-history-light");

  // Second round: the follow-up turn must reach the model with the rich
  // history available (projected/summarized, never as broken markup).
  await sendPrompt(page, RICH_FOLLOWUP);
  await expect(page.locator('article[data-message-role="assistant"]').last()).toContainText(
    "已按你选的科幻片单排好周末观影顺序。",
  );
  expect(runPosts).toHaveLength(2);

  const captured = await page.request.get(
    `${FAKE_SERVER_ORIGIN}/__e2e_model_requests`,
  );
  expect(captured.ok()).toBe(true);
  const { requests } = (await captured.json()) as {
    requests: Array<{
      model_call_id: string;
      messages: Array<{ role: string; content: string; source_kind: string }>;
    }>;
  };
  expect(requests.length).toBeGreaterThanOrEqual(2);
  const followup = requests.find((request) =>
    request.messages.some(
      (message) => message.role.toLowerCase().includes("user") && message.content.includes(RICH_FOLLOWUP),
    ),
  );
  expect(followup, "second-round model call must be captured").toBeTruthy();
  // Restrict the assertion to assistant history: the trusted system instruction
  // contains the protocol example title too, so scanning every request message
  // would pass even if the previous assistant turn had been trimmed away.
  const assistantHistory = followup!.messages
    .filter((message) => message.role.toLowerCase() === "assistant")
    .map((message) => message.content)
    .join("\n----\n");
  expect(assistantHistory, "second-round model call must include projected assistant history").toContain(
    "黑客帝国",
  );
  expect(assistantHistory).not.toContain(":::otaku-ui-v2");
  console.log(
    "[rich] second-round model-facing assistant history:\n" + assistantHistory.slice(0, 4000),
  );

  // Mobile dark + reduced motion: cards stay readable, no horizontal overflow.
  await page.setViewportSize({ width: 390, height: 844 });
  await page.emulateMedia({ colorScheme: "dark", reducedMotion: "reduce" });
  await page.reload();
  const mobileRestored = page
    .locator('article[data-message-role="assistant"]')
    .filter({ hasText: "先给你挑了三部" })
    .last();
  await expect(mobileRestored.getByTestId("rich-media-card")).toHaveCount(3);
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(1);
  await screenshot(page, "rich-390-dark");
});

test("image load failures keep media cards readable", async ({ page }) => {
  // image.tmdb.org is unreachable on this machine; abort explicitly so the
  // placeholder path is deterministic rather than network-dependent.
  await page.route(/image\.tmdb\.org/, (route) => route.abort());
  await openChat(page);
  const assistant = await sendAndWaitForReply(page, RICH_PROMPT);
  await releaseRichSlice(page, 1);
  await releaseRichSlice(page, 2);
  await expect(assistant.getByTestId("rich-media-card")).toHaveCount(3);
  await expect(assistant.getByTestId("rich-media-title").first()).toBeVisible();
  await expect(assistant).toContainText("黑客帝国");
  await screenshot(page, "rich-image-failure");
});

test("disabling rich display keeps the same message as readable text", async ({
  page,
}) => {
  await openChat(page, { disabledGenui: true });
  const posts = observeRunPosts(page);
  await sendAndWaitForReply(page, RICH_PROMPT);
  expect(posts[0].postDataJSON()).not.toHaveProperty("html_artifact");
  await releaseRichSlice(page, 1);
  await releaseRichSlice(page, 2);

  const assistant = liveAssistant(page);
  await expect(assistant).toContainText("先给你挑了三部适合周末一口气看完的科幻片。");
  await expect(assistant).toContainText("如果想要更轻松一点的，也可以换成《火星救援》。");
  await expect(assistant.getByTestId("rich-block")).toHaveCount(0);
  await expect(assistant).not.toContainText(":::otaku-ui-v2");
  await screenshot(page, "rich-disabled");
});

test("HTML Artifact waits for commit, runs in isolation and reopens from history", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.name));
  await openChat(page);
  const posts = observeRunPosts(page);
  await waitForTranscriptSettled(page);
  await sendPrompt(page, "观影周报");
  const frame = page.locator('iframe[title^="隔离预览"]');
  const panel = page.getByRole("dialog", { name: "作品 · 观影周报" });
  const inside = page.frameLocator('iframe[title^="隔离预览"]');
  const card = page.getByRole("button", { name: "打开作品 观影周报" });
  await expect(liveAssistant(page)).toContainText("正在生成作品", {
    timeout: 30000,
  });
  await expect(liveAssistant(page)).not.toContainText("otaku-artifact");
  expect(posts[0].postDataJSON().html_artifact).toEqual({
    spec_version: 1,
    kit_version: "1.0",
  });
  await expect(frame).toHaveCount(0);
  const ready = page.waitForResponse((response) =>
    response.url().endsWith("/artifact-frame.html"),
  );
  expect(
    (await page.request.post(FAKE_SERVER_ORIGIN + "/__e2e_artifact_release")).ok(),
  ).toBe(true);
  await expect(panel).toBeVisible({ timeout: 20000 });
  const policy = (await ready).headers()["content-security-policy"];
  expect(policy).toContain("sandbox allow-scripts");
  expect(policy).toContain("connect-src 'none'");
  expect(policy).toContain("script-src 'sha256-");
  await expect(frame).toHaveAttribute("sandbox", "allow-scripts");
  await expect(inside.locator("#total")).toHaveText("30 集");
  await expect(liveAssistant(page)).toContainText("你可以继续提问");
  await expect(liveAssistant(page)).not.toContainText("otaku-artifact");
  await expect(card).toBeVisible();
  await screenshot(page, "artifact-desktop");
  await inside.locator("#next").click();
  await expect(inside.locator("#total")).toHaveText("20 集");
  await panel.getByRole("button", { name: "展开作品" }).click();
  await expect(inside.locator("#total")).toHaveText("20 集");
  await panel.getByRole("button", { name: "收起作品" }).click();
  await panel.getByRole("button", { name: "源码", exact: true }).click();
  await expect(panel.locator("pre")).toContainText("<script>");
  await panel.getByRole("button", { name: "预览", exact: true }).click();
  await expect(inside.locator("#total")).toHaveText("20 集");
  await panel.getByRole("button", { name: "停止运行" }).click();
  await expect(frame).toHaveCount(0);
  await panel.getByRole("button", { name: "重新运行" }).click();
  await expect(inside.locator("#total")).toHaveText("30 集");
  await panel.getByRole("button", { name: "关闭作品" }).click();
  await expect(frame).toHaveCount(0);
  await page.reload();
  await expect(card).toBeVisible({ timeout: 30000 });
  await expect(frame).toHaveCount(0);
  await page.setViewportSize({ width: 390, height: 844 });
  await card.click();
  await expect(inside.locator("#total")).toHaveText("30 集");
  await expect(panel).toHaveCSS("width", "390px");
  await screenshot(page, "artifact-mobile");
  await expect(inside.locator("body")).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(
    390,
  );
  await panel.getByRole("button", { name: "关闭作品" }).click();
  await page.setViewportSize({ width: 1440, height: 900 });
  await sendPrompt(page, "光影色卡");
  await inside.locator("#switch").click({ timeout: 20000 });
  await expect(inside.locator("#skyTitle")).toHaveText("日出");
  await page.getByRole("button", { name: "新建会话" }).click();
  await expect(frame).toHaveCount(0);
  await waitForTranscriptSettled(page);
  await sendPrompt(page, "输出截断");
  await expect(liveAssistant(page)).toContainText("未运行作品", {
    timeout: 20000,
  });
  await expect(frame).toHaveCount(0);
  await sendPrompt(page, "代码讲解");
  await expect(liveAssistant(page)).toContainText("<button>收藏</button>", {
    timeout: 20000,
  });
  await expect(
    liveAssistant(page).getByRole("button", { name: "收藏", exact: true }),
  ).toHaveCount(0);
  await expect(frame).toHaveCount(0);
  expect(errors).toEqual([]);
});
