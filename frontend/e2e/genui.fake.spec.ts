import { mkdirSync } from "node:fs";
import { resolve } from "node:path";

import { expect, test, type Page, type Request } from "@playwright/test";

import {
  clearFakeAgentSessions,
  seedChatModel,
} from "./support/seedChatModel";

/**
 * GENUI-V1 real-chain coverage against the Playwright fake backend.
 *
 * The fake model answers the canonical `v2/acceptance.json` prompt with two
 * interactive cards streamed in controlled slices (gates: one HTTP release per
 * slice), then records the second-round model request so this spec can prove
 * that readable option labels + the composer note reached the model while the
 * removed date did not.
 */

const LOCAL_SETUP_SECRET = "playwright-fake-setup-secret";
const FAKE_SERVER_ORIGIN = "http://127.0.0.1:8100";
const PROMPT =
  "帮我挑电影，先让我多选喜欢的类型，再用另一张卡选 2027 年 1 月的观影日期。";
const SCREENS_DIR = resolve(__dirname, "../.artifacts/review-genui-v2/screens");

test.setTimeout(120_000);

test.beforeEach(async ({ page }) => {
  // Pin GenUI capability negotiation to v1: this spec keeps end-to-end coverage
  // of the legacy v1 card renderer. Production backends advertise [1, 2] and the
  // client prefers v2 (covered by rich.fake.spec.ts), which would otherwise route
  // this v1 fixture through the v2 RichParts renderer.
  await page.route("**/api/v2/agent/models/capabilities", async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ genui: { spec_versions: [1] } }),
    });
  });
  await page.route("**/api/v2/agent/sessions/*/title", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ schema_version: "1.0", title: "Genui session" }),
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
        body: JSON.stringify({ display_name: "Genui Browser Owner" }),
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

/** Release one controlled GenUI stream slice (gate releases the next slice). */
async function releaseGenuiSlice(page: Page, index: number): Promise<void> {
  const response = await page.request.post(
    `${FAKE_SERVER_ORIGIN}/__e2e_genui_release/${index}`,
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

test("two-round flow: cards stream in order, composer references are sent as ui_selection", async ({
  page,
}) => {
  const runPosts = observeRunPosts(page);
  await page.goto("/");
  await setupLocalOwner(page);
  await clearFakeAgentSessions(page);
  await seedChatModel(page);
  await page.reload();
  await expect(page.getByTestId("chat-composer")).toBeVisible();

  const textbox = page
    .getByTestId("chat-composer")
    .getByRole("textbox", { name: "消息内容" });
  await textbox.fill(PROMPT);
  await page.getByRole("button", { name: "Send" }).click();

  const assistant = liveAssistant(page);
  await expect(assistant).toBeVisible();

  // Chunk 0 (leading paragraph) streamed with the request: no card yet. The fake
  // model gates between chunks, so each assertion below needs no sleeps.
  await expect(assistant).toContainText("先选喜欢的类型。");
  await expect(assistant.getByTestId("genui-block")).toHaveCount(0);

  // Release chunk 1 (types card): the first card must be visible now.
  await releaseGenuiSlice(page, 1);
  await expect(assistant.getByTestId("genui-block")).toHaveCount(1);
  await expect(
    assistant.getByTestId("genui-block").first().getByRole("button", { name: "悬疑" }),
  ).toBeVisible();

  // Chunk 2 is the connecting paragraph; the first card stays put.
  await releaseGenuiSlice(page, 2);
  await expect(assistant).toContainText("可以再选一天。");
  await expect(assistant.getByTestId("genui-block")).toHaveCount(1);

  // Chunk 3 adds the date card, chunk 4 closes the answer.
  await releaseGenuiSlice(page, 3);
  await expect(assistant.getByTestId("genui-block")).toHaveCount(2);
  await expect(
    assistant.getByTestId("genui-block").nth(1).getByTestId("genui-date-input"),
  ).toBeVisible();
  await releaseGenuiSlice(page, 4);
  await expect(assistant).toContainText("选好后，我再按你的偏好推荐。");
  await expect(page.getByRole("button", { name: "Send" })).toBeEnabled();

  // Round 1 produced exactly one Run; card interactions below must add none.
  expect(runPosts).toHaveLength(1);
  const runsAfterFirstRound = runPosts.length;
  const genres = assistant.getByTestId("genui-block").first();
  await genres.getByRole("button", { name: "悬疑" }).click();
  await genres.getByRole("button", { name: "科幻" }).click();
  await genres.getByRole("button", { name: "加入输入框" }).click();
  expect(runPosts).toHaveLength(runsAfterFirstRound);

  const chips = page
    .getByTestId("chat-composer")
    .getByTestId("reference-chip-list");
  // `exact` avoids substring collisions with the "移除引用：…" chip button.
  await expect(
    chips.getByRole("button", { name: "引用：喜欢的类型", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByTestId("chat-composer").getByTestId("reference-detail"),
  ).toContainText("悬疑、科幻");
  await expect(textbox).toHaveValue("");

  const dayBlock = assistant.getByTestId("genui-block").nth(1);
  const dayInput = dayBlock.getByTestId("genui-date-input");
  await dayInput.fill("2027-01-12");
  await expect(dayInput).toHaveValue("2027-01-12");
  await dayBlock.getByRole("button", { name: "加入输入框" }).click();
  await expect(
    chips.getByRole("button", { name: "引用：观影日期", exact: true }),
  ).toBeVisible();
  // Acceptance `removeBeforeSend`: the date card is removed before sending.
  await chips
    .getByRole("button", { name: "移除引用：观影日期", exact: true })
    .click();
  await expect(
    chips.getByRole("button", { name: "引用：观影日期", exact: true }),
  ).toHaveCount(0);

  await page.screenshot({
    path: resolve(SCREENS_DIR, "genui-fake-1440-composer-after-remove.png"),
    fullPage: true,
  });

  await textbox.fill("只想看短片");
  await page.getByRole("button", { name: "Send" }).click();
  // Round 1 already produced one Run, so the follow-up is the second Run.
  await expect.poll(() => runPosts.length).toBe(2);

  const followupBody = runPosts[1].postDataJSON() as {
    input: {
      text: string;
      references?: Array<{
        type: string;
        target: {
          message_id: string;
          revision_id: string;
          block_index: number;
          control_id: string;
          values: string[];
        };
      }>;
    };
  };
  expect(followupBody.input.text).toBe("只想看短片");
  expect(followupBody.input.references).toHaveLength(1);
  expect(followupBody.input.references?.[0]).toMatchObject({
    type: "ui_selection",
    target: {
      block_index: 0,
      control_id: "genre",
      values: ["mystery", "scifi"],
    },
  });
  expect(JSON.stringify(followupBody)).not.toContain("2027-01-12");

  // The fake model records the next-round input: readable labels + note only.
  await expect(liveAssistant(page)).toContainText(
    "已按你选的类型和备注整理了一份短片清单。",
  );
  const captured = await page.request.get(
    `${FAKE_SERVER_ORIGIN}/__e2e_model_requests`,
  );
  expect(captured.ok()).toBe(true);
  const requests = (await captured.json()) as {
    requests: Array<{
      model_call_id: string;
      run_id: string;
      messages: Array<{ role: string; content: string; source_kind?: string }>;
    }>;
  };
  expect(requests.requests.length).toBeGreaterThanOrEqual(2);
  const followup = requests.requests.find((request) =>
    request.messages.some(
      (message) => message.role === "user" && message.content.includes("只想看短片"),
    ),
  );
  expect(followup, "second-round model request must be captured").toBeTruthy();
  const followupText = followup!.messages
    .map((message) => message.content)
    .join("\n");
  expect(followupText).toContain("悬疑");
  expect(followupText).toContain("科幻");
  // The in-context assistant answer legitimately lists every option, so scope the
  // exclusion checks to the new user input (note + ui_selection projection only).
  const newUserInput = followupText.slice(followupText.lastIndexOf("只想看短片"));
  expect(newUserInput).toContain("悬疑");
  expect(newUserInput).toContain("科幻");
  expect(newUserInput).not.toContain("喜剧");
  expect(newUserInput).not.toContain("2027-01-12");
  console.log(
    `[genui-e2e] new user input projection: ${JSON.stringify(newUserInput)}`,
  );

  mkdirSync(SCREENS_DIR, { recursive: true });
  await page.screenshot({
    path: resolve(SCREENS_DIR, "genui-fake-1440-result.png"),
    fullPage: true,
  });

  // Reload: committed answer still shows both cards from history.
  await page.reload();
  await expect(page.getByTestId("chat-composer")).toBeVisible();
  const restored = page
    .locator('article[data-message-role="assistant"]')
    .filter({ hasText: "先选喜欢的类型。" })
    .first();
  await expect(restored.getByTestId("genui-block")).toHaveCount(2);
  await expect(
    restored.getByTestId("genui-block").first().getByRole("button", { name: "悬疑" }),
  ).toBeVisible();
  expect(runPosts).toHaveLength(2);

  // 390px dark rendering of the same restored answer.
  await page.setViewportSize({ width: 390, height: 844 });
  await page.emulateMedia({ colorScheme: "dark", reducedMotion: "reduce" });
  await page.reload();
  await expect(page.getByTestId("chat-composer")).toBeVisible();
  const mobileRestored = page
    .locator('article[data-message-role="assistant"]')
    .filter({ hasText: "先选喜欢的类型。" })
    .first();
  await expect(mobileRestored.getByTestId("genui-block")).toHaveCount(2);
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1,
  );
  expect(overflow).toBe(true);
  await page.screenshot({
    path: resolve(SCREENS_DIR, "genui-fake-390-dark.png"),
    fullPage: true,
  });
});

// DEPENDENCY: plain / code-fence / legacy-answer non-parsing is covered by
// genui.mock.spec.ts; the fake chain intentionally covers only the accepted
// two-round interaction so the real-LLM evidence stays one deterministic run.
