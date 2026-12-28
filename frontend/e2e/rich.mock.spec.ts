import { mkdirSync } from "node:fs";
import { resolve } from "node:path";

import { expect, test, type Page, type Route } from "@playwright/test";

import { seedChatModel } from "./support/seedChatModel";

/**
 * R3 rich-content v2 mock coverage: parsing/rendering of `:::otaku-ui-v2`
 * blocks (MediaCollection cards), readable fallbacks for malformed blocks,
 * history restoration, the client display preference, image-failure
 * placeholders and the responsive/visual acceptance gates.
 *
 * Everything runs against a fully mocked `/api/**` surface so the desktop,
 * tablet and mobile projects stay offline; the real fake-backend flow lives in
 * `rich.fake.spec.ts`. Wire format and limits: docs/contracts/rich-content-v2.md.
 * Fixtures: docs/frontend-qa/deepseek/v3/fixtures/.
 */

const SESSION_ID = "session-rich-mock";
const SCREENS_DIR = resolve(__dirname, "../.artifacts/review-rich-r3/screens");
const GENUI_PREFS_KEY = "nkn:genui:prefs:v1";

const RICH_INTRO = "先给你挑了三部适合周末一口气看完的科幻片。\n";
const RICH_TRAILER = "如果想要更轻松一点的，也可以换成《火星救援》。";
const RICH_BLOCK = {
  specVersion: 2,
  root: {
    type: "MediaCollection",
    layout: "grid",
    title: "周末科幻推荐",
    items: [
      {
        provider: "tmdb",
        provider_id: "603",
        media_type: "movie",
        title: "黑客帝国",
        original_title: "The Matrix",
        year: 1999,
        genres: ["科幻", "动作"],
        poster_url:
          "https://image.tmdb.org/t/p/w500/f89U3ADr1oiB1s9GkdPOEpXUk5H.jpg",
        rating: { value: 8.7, scale: 10, source: "TMDB" },
        overview: "程序员尼奥发现自己身处一个由机器构建的虚拟世界。",
        recommendation: "赛博朋克入门必看，动作与哲思并重。",
        source_name: "TMDB",
        source_url: "https://www.themoviedb.org/movie/603",
      },
      {
        provider: "tmdb",
        provider_id: "157336",
        media_type: "movie",
        title: "星际穿越",
        original_title: "Interstellar",
        year: 2014,
        genres: ["科幻", "冒险"],
        poster_url:
          "https://image.tmdb.org/t/p/w500/gEU2QniE6E77NI6lCU6MxlNBvIx.jpg",
        rating: { value: 8.6, scale: 10, source: "TMDB" },
        overview: "在粮食危机中，一队宇航员穿越虫洞寻找人类新家园。",
        recommendation: "硬科幻与亲情的平衡，适合大屏观看。",
        source_name: "TMDB",
        source_url: "https://www.themoviedb.org/movie/157336",
      },
      {
        provider: "tmdb",
        provider_id: "27205",
        media_type: "movie",
        title: "盗梦空间",
        original_title: "Inception",
        year: 2010,
        genres: ["科幻", "悬疑"],
        poster_url:
          "https://image.tmdb.org/t/p/w500/oYuLEt3zVCKq57qu2F8dT7NIa6f.jpg",
        rating: { value: 8.4, scale: 10, source: "TMDB" },
        overview: "盗梦者进入他人梦境，在层层梦境中植入一个想法。",
        recommendation: "结构精巧，适合二刷。",
        source_name: "TMDB",
        source_url: "https://www.themoviedb.org/movie/27205",
      },
    ],
  },
} as const;

const INTERACTIVE_BLOCK = {
  specVersion: 2,
  root: {
    type: "Stack",
    gap: 8,
    children: [
      { type: "Text", text: "先选你喜欢的类型，再加入输入框。" },
      {
        type: "ChoiceGroup",
        id: "genre",
        label: "喜欢的类型",
        multiple: true,
        options: [
          { value: "scifi", label: "科幻" },
          { value: "drama", label: "剧情" },
        ],
      },
      {
        type: "Button",
        label: "加入输入框",
        action: "addSelectionToComposer",
        sources: ["genre"],
      },
    ],
  },
} as const;

/** Malformed v2 line (unknown node type) that must degrade to a readable hint. */
const BAD_LINE =
  ':::otaku-ui-v2 {"specVersion":2,"root":{"type":"VideoPlayer","src":"https://example.com/a.mp4"}}';

const PLAIN_CONTENT = "黑洞是时空曲率极大的天体，光也无法从中逃逸。";

function uiLine(spec: unknown): string {
  return `:::otaku-ui-v2 ${JSON.stringify(spec)}\n`;
}

const RICH_CONTENT = RICH_INTRO + uiLine(RICH_BLOCK) + RICH_TRAILER;
const BAD_CONTENT = RICH_INTRO + BAD_LINE + "\n" + RICH_TRAILER;
const INTERACTIVE_CONTENT = uiLine(INTERACTIVE_BLOCK);

interface MockTranscriptEntry {
  entry_id: string;
  run_id: string;
  turn_id: string;
  attempt_no: number;
  role: "user" | "assistant";
  content: string;
  source_version: string;
  references?: Array<{ id: string; type: string; target: Record<string, unknown> }>;
  genui?: { spec_version: number } | null;
}

interface MockState {
  transcript: MockTranscriptEntry[];
  runs: Map<string, { status: string; state_version: number }>;
  runPosts: Array<{ body: unknown; idempotencyKey?: string }>;
  capabilityRequests: Array<{ schema_version?: string; model?: unknown }>;
  unexpectedApiRequests: string[];
  pageErrors: string[];
}

const diagnosticsByPage = new WeakMap<Page, MockState>();

function seededTranscript(): MockTranscriptEntry[] {
  return [
    {
      entry_id: "entry-user-rich",
      run_id: "run-rich",
      turn_id: "turn-rich",
      attempt_no: 1,
      role: "user",
      content: "推荐几部适合周末看的科幻电影，用卡片展示。",
      source_version: "rev-1",
    },
    {
      entry_id: "entry-assistant-rich",
      run_id: "run-rich",
      turn_id: "turn-rich",
      attempt_no: 1,
      role: "assistant",
      content: RICH_CONTENT,
      source_version: "rev-2",
      genui: { spec_version: 2 },
    },
    {
      entry_id: "entry-user-plain",
      run_id: "run-plain",
      turn_id: "turn-plain",
      attempt_no: 1,
      role: "user",
      content: "给我讲讲黑洞。",
      source_version: "rev-1",
    },
    {
      entry_id: "entry-assistant-plain",
      run_id: "run-plain",
      turn_id: "turn-plain",
      attempt_no: 1,
      role: "assistant",
      content: PLAIN_CONTENT,
      source_version: "rev-2",
    },
    {
      entry_id: "entry-assistant-bad",
      run_id: "run-bad",
      turn_id: "turn-bad",
      attempt_no: 1,
      role: "assistant",
      content: BAD_CONTENT,
      source_version: "rev-2",
      genui: { spec_version: 2 },
    },
    {
      entry_id: "entry-assistant-interactive",
      run_id: "run-interactive",
      turn_id: "turn-interactive",
      attempt_no: 1,
      role: "assistant",
      content: INTERACTIVE_CONTENT,
      source_version: "rev-2",
      genui: { spec_version: 2 },
    },
  ];
}

function json(route: Route, body: unknown, status = 200) {
  return route.fulfill({
    status,
    contentType: "application/json",
    headers: { "cache-control": "no-store" },
    body: JSON.stringify(body),
  });
}

async function bootUi(
  page: Page,
  options: {
    entries?: MockTranscriptEntry[];
    theme?: string;
    disabledGenui?: boolean;
    failImages?: boolean;
  } = {},
) {
  diagnosticsByPage.set(page, {
    transcript: (options.entries ?? seededTranscript()).map((entry) => ({ ...entry })),
    runs: new Map(),
    runPosts: [],
    capabilityRequests: [],
    unexpectedApiRequests: [],
    pageErrors: [],
  });
  const state = diagnosticsByPage.get(page)!;
  for (const entry of state.transcript) {
    state.runs.set(entry.run_id, { status: "succeeded", state_version: 3 });
  }
  page.on("pageerror", (error) => state.pageErrors.push(error.message));

  await page.addInitScript(
    ({ sessionId, prefsKey, disabled }) => {
      if (window !== window.top) return;
      window.sessionStorage.setItem("otakuneko:chat:active-session", sessionId);
      if (disabled) {
        window.localStorage.setItem(
          prefsKey,
          JSON.stringify({ version: 1, enabled: false }),
        );
      }
    },
    { sessionId: SESSION_ID, prefsKey: GENUI_PREFS_KEY, disabled: !!options.disabledGenui },
  );
  await seedChatModel(page);

  await page.route("**/api/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    const method = request.method();

    if (method === "GET" && path === "/api/v2/auth/bootstrap") {
      await json(route, { mode: "local_single_user", owner_initialized: true });
      return;
    }
    if (method === "GET" && ["/api/v2/library/items", "/api/v2/plans"].includes(path)) {
      await json(route, { items: [], next_cursor: null });
      return;
    }
    if (method === "GET" && path === "/api/v2/me") {
      await json(route, {
        user_id: "owner-1",
        tenant_id: "local",
        display_name: "Owner",
        status: "active",
      });
      return;
    }
    if (method === "GET" && path === "/api/v2/library/items") {
      await json(route, { items: [], next_cursor: null });
      return;
    }
    if (method === "GET" && path === "/api/v2/settings") {
      await json(route, {
        settings: { onboarding: { dismissed: true }, theme: options.theme ?? "system" },
        revisions: { theme: 1 },
      });
      return;
    }
    if (method === "GET" && path === "/api/v2/agent/web-retrieval/config") {
      await json(route, {
        schema_version: "1.0",
        deployment: {
          available: false,
          unavailable_reason: "web_retrieval_disabled",
          billed_principal: "deployment",
          estimated_unit_price: null,
          key_configured: false,
          max_calls_per_run: 0,
          max_fetch_urls_per_run: 0,
          max_search_results: 0,
        },
        preferences: { allow_paid_calls: false, confirm_each_call: false },
      });
      return;
    }
    if (method === "POST" && path === "/api/v2/agent/models/capabilities") {
      state.capabilityRequests.push(
        request.postDataJSON() as { schema_version?: string; model?: unknown },
      );
      // v2 negotiation: the client may request `genui: {"spec_version": 2}`.
      await json(route, {
        schema_version: "1.0",
        reasoning: { supported: false, selections: ["auto"], default: "auto" },
        genui: { spec_versions: [1, 2] },
      });
      return;
    }
    if (method === "GET" && path === "/api/v2/agent/sessions") {
      await json(route, {
        schema_version: "1.0",
        items: [{ session_id: SESSION_ID, created_at: null }],
        next_cursor: null,
      });
      return;
    }
    if (method === "GET" && path === "/api/v2/agent/events") {
      await route.fulfill({
        status: 200,
        contentType: "text/event-stream",
        headers: { "cache-control": "no-store" },
        body: "",
      });
      return;
    }
    if (method === "GET" && path === "/api/v2/features") {
      await json(route, { features: [] });
      return;
    }
    if (method === "GET" && path === "/api/v2/agent/events/snapshot") {
      await json(route, {
        schema_version: "1.0",
        cursor: 0,
        earliest_cursor: 0,
        sessions: [],
        active_runs: [],
      });
      return;
    }
    if (method === "GET" && path === `/api/v2/agent/sessions/${SESSION_ID}/transcript`) {
      await json(route, {
        schema_version: "1.0",
        entries: state.transcript,
        next_cursor: null,
      });
      return;
    }

    const runCollection = path.match(/\/api\/v2\/agent\/sessions\/([^/]+)\/runs$/);
    if (method === "POST" && runCollection) {
      const body = request.postDataJSON() as { input: { text: string } };
      state.runPosts.push({
        body,
        idempotencyKey: request.headers()["idempotency-key"],
      });
      const runId = `run-mock-${state.runPosts.length}`;
      state.runs.set(runId, { status: "succeeded", state_version: 3 });
      state.transcript.push({
        entry_id: `entry-user-${state.runPosts.length + 10}`,
        run_id: runId,
        turn_id: runId,
        attempt_no: 1,
        role: "user",
        content: body.input.text,
        source_version: "rev-3",
      });
      state.transcript.push({
        entry_id: `entry-assistant-${state.runPosts.length + 10}`,
        run_id: runId,
        turn_id: runId,
        attempt_no: 1,
        role: "assistant",
        content: "已按你选的科幻片单排好周末观影顺序。",
        source_version: "rev-3",
        genui: { spec_version: 2 },
      });
      await json(
        route,
        {
          schema_version: "1.0",
          session_id: SESSION_ID,
          run_id: runId,
          status: "running",
          state_version: 1,
          last_durable_sequence: 1,
          genui: { spec_version: 2 },
        },
        202,
      );
      return;
    }

    const runPath = path.match(
      /\/api\/v2\/agent\/sessions\/([^/]+)\/runs\/([^/]+)(?:\/(events|cancel))?$/,
    );
    if (runPath && method === "GET" && runPath[3] === "events") {
      await route.fulfill({
        status: 200,
        contentType: "text/event-stream",
        headers: { "cache-control": "no-store" },
        body: "",
      });
      return;
    }
    if (runPath && method === "GET" && !runPath[3]) {
      const run = state.runs.get(runPath[2]);
      if (!run) {
        await json(route, { error: { code: "not_found" } }, 404);
        return;
      }
      await json(route, {
        schema_version: "1.0",
        run_id: runPath[2],
        status: run.status,
        state_version: run.state_version,
        last_durable_sequence: 1,
      });
      return;
    }

    state.unexpectedApiRequests.push(`${method} ${path}`);
    await route.abort();
  });

  if (options.failImages) {
    // image.tmdb.org is unreachable on this machine; make the failure explicit
    // and deterministic instead of relying on the network sandbox.
    await page.route(/image\.tmdb\.org/, (route) => route.abort());
  }
  const appOrigin = new URL(test.info().project.use.baseURL!).origin;
  await page.route(
    (url) => url.protocol === "https:" && url.origin !== appOrigin,
    (route) => route.fulfill({ status: 200, body: "" }),
  );
  await page.goto("/");
  await page.addStyleTag({
    content: "nextjs-portal { pointer-events: none !important; }",
  });
  await expect(page.getByTestId("chat-composer")).toBeVisible();
  await expect(page.getByRole("button", { name: "Send" })).toBeEnabled();
  return state;
}

test.afterEach(async ({ page }) => {
  const state = diagnosticsByPage.get(page);
  if (!state) return;
  expect(state.unexpectedApiRequests).toEqual([]);
  expect(state.pageErrors).toEqual([]);
});

function assistantArticle(page: Page, entryId: string) {
  return page.locator(`article[data-entry-id="${entryId}"]`);
}

function composer(page: Page) {
  return page.getByTestId("chat-composer");
}

function screenshot(page: Page, name: string) {
  mkdirSync(SCREENS_DIR, { recursive: true });
  const project = test.info().project.name;
  return page.screenshot({
    path: resolve(SCREENS_DIR, `rich-mock-${project}-${name}.png`),
    fullPage: true,
  });
}

/** Positions of needles inside the article's text, to pin rendering order. */
async function textOrder(page: Page, entryId: string, needles: string[]) {
  return assistantArticle(page, entryId).evaluate((node, list) => {
    const text = node.textContent ?? "";
    return list.map((needle) => text.indexOf(needle));
  }, needles);
}

test("renders rich media cards between surrounding text in answer order", async ({
  page,
}) => {
  await bootUi(page);
  const article = assistantArticle(page, "entry-assistant-rich");

  await expect(article).toContainText("先给你挑了三部适合周末一口气看完的科幻片。");
  const richBlocks = article.getByTestId("rich-block");
  await expect(richBlocks).toHaveCount(1);
  await expect(article.getByTestId("rich-media-card")).toHaveCount(3);

  // Media card fields required by the contract: title, year, source, rating —
  // rendered as readable text on the card itself.
  await expect(article).toContainText("黑客帝国");
  await expect(article).toContainText("星际穿越");
  await expect(article).toContainText("盗梦空间");
  await expect(article).toContainText("1999");
  await expect(article).toContainText("TMDB");
  await expect(article).toContainText("8.7");

  // The model's recommendation lives in the detail panel (the card shows the
  // overview when both exist); open it from the card and verify readable text.
  await article.getByRole("button", { name: "查看《黑客帝国》详情" }).click();
  const detail = page.getByTestId("rich-detail-panel");
  await expect(detail).toBeVisible();
  await expect(detail).toContainText("赛博朋克入门必看，动作与哲思并重。");
  await expect(detail).toContainText("TMDB");
  await page.getByTestId("rich-detail-close").click();
  await expect(detail).toHaveCount(0);
  await expect(article).toContainText("如果想要更轻松一点的，也可以换成《火星救援》。");

  // Order: intro text -> cards -> trailing text (textContent offsets).
  const [introAt, firstCardAt, trailerAt] = await textOrder(page, "entry-assistant-rich", [
    "先给你挑了三部",
    "黑客帝国",
    "如果想要更轻松一点的",
  ]);
  expect(introAt).toBeGreaterThanOrEqual(0);
  expect(firstCardAt).toBeGreaterThan(introAt);
  expect(trailerAt).toBeGreaterThan(firstCardAt);

  await screenshot(page, "rich-order-light");
});

test("plain text answers never render rich blocks", async ({ page }) => {
  await bootUi(page);
  const article = assistantArticle(page, "entry-assistant-plain");
  await expect(article).toContainText("黑洞是时空曲率极大的天体");
  await expect(article.getByTestId("rich-block")).toHaveCount(0);
  await expect(article.getByTestId("rich-fallback")).toHaveCount(0);
});

test("malformed v2 block falls back with adjacent text preserved", async ({ page }) => {
  await bootUi(page);
  const article = assistantArticle(page, "entry-assistant-bad");
  await expect(article.getByTestId("rich-fallback")).toHaveCount(1);
  await expect(article).toContainText("先给你挑了三部");
  await expect(article).toContainText("如果想要更轻松一点的");
  // Never leak the raw protocol line/JSON into the DOM as visible text.
  await expect(article).not.toContainText(":::otaku-ui-v2");
});

test("refresh restores rich content and fallbacks from history", async ({ page }) => {
  await bootUi(page);
  await page.reload();
  const richArticle = assistantArticle(page, "entry-assistant-rich");
  await expect(richArticle.getByTestId("rich-block")).toHaveCount(1);
  await expect(richArticle.getByTestId("rich-media-card")).toHaveCount(3);
  await expect(assistantArticle(page, "entry-assistant-bad").getByTestId("rich-fallback")).toHaveCount(1);
  await screenshot(page, "rich-history-light");
});

test("older HTML works verify the original Run on demand after restore", async ({ page }) => {
  const fence = "\x60".repeat(4);
  const entries: MockTranscriptEntry[] = [];
  for (let i = 0; i < 23; i++) {
    const row = { turn_id: "t" + i, run_id: "r" + i, source_version: "v1", attempt_no: 1 };
    entries.push({ ...row, entry_id: "u" + i, role: "user", content: "问题" + i });
    const title = "历史作品" + i;
    const artifact = {
      genui: { spec_version: 2 },
      html_artifact: {
        spec_version: 1, kit_version: "1.0", mode: "kit", status: "ready", title,
        first_line: 3, last_line: 3,
      },
    };
    entries.push({
      ...row, entry_id: "a" + i, role: "assistant",
      ...(i < 2 ? artifact : {}),
      content: i < 2
        ? "作品前文\n" + fence + "otaku-artifact-v1 kit " + title + "\n<p>合成示例</p>\n" + fence + "\n作品后文"
        : "回答" + i,
    });
  }
  const checks: string[] = [];
  page.on("request", (request) => {
    const match = new URL(request.url()).pathname.match(/\/runs\/(r[01])$/);
    if (match) checks.push(match[1]);
  });
  const state = await bootUi(page, { entries });
  state.runs.set("r0", { status: "failed", state_version: 3 });
  const first = assistantArticle(page, "a0");
  const second = assistantArticle(page, "a1");
  await expect(first.getByText("确认并打开")).toBeVisible();
  await expect(first.getByText("作品前文")).toBeVisible();
  await expect(first.getByText("作品后文")).toBeVisible();
  expect(checks).toEqual([]);
  await first.getByText("确认并打开").click();
  await expect(first).toContainText("未运行作品");
  await expect(page.locator("iframe")).toHaveCount(0);
  await second.getByText("确认并打开").click();
  await expect(page.frameLocator('iframe[title^="隔离预览"]').locator("p")).toHaveText("合成示例");
  expect(checks).toEqual(["r0", "r1"]);
});

test("disabling rich display degrades to readable text without raw protocol", async ({
  page,
}) => {
  await bootUi(page, { disabledGenui: true });
  const article = assistantArticle(page, "entry-assistant-rich");
  await expect(article.getByTestId("rich-block")).toHaveCount(0);
  await expect(article.getByTestId("rich-fallback")).toHaveCount(0);
  await expect(article).toContainText("先给你挑了三部");
  await expect(article).toContainText("如果想要更轻松一点的");
  await expect(article).not.toContainText(":::otaku-ui-v2");
  await expect(article).not.toContainText('"specVersion"');
});

test("image load failures keep media cards readable at 390px dark", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await bootUi(page, { theme: "dark", failImages: true });
  await page.emulateMedia({ colorScheme: "dark" });
  await page.reload();
  const article = assistantArticle(page, "entry-assistant-rich");
  await expect(article.getByTestId("rich-media-card")).toHaveCount(3);
  await expect(article.getByTestId("rich-media-title").first()).toBeVisible();
  await expect(article).toContainText("黑客帝国");
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(1);
  await screenshot(page, "rich-image-failure-390-dark");
});

test("interactive v2 nodes can be selected and added to the composer", async ({
  page,
}) => {
  await bootUi(page);
  const article = assistantArticle(page, "entry-assistant-interactive");
  const options = article.getByTestId("rich-choice-option");
  await expect(options).toHaveCount(2);

  const scifi = options.filter({ hasText: "科幻" });
  await scifi.click();
  await expect(scifi).toHaveAttribute("aria-checked", "true");

  await article.getByTestId("rich-add-to-composer").click();
  const chips = composer(page).getByTestId("reference-chip-list");
  // The chip is labelled by the control title; its values travel in the
  // ui_selection reference and must reach the next Run body unchanged.
  await expect(
    chips.getByRole("button", { name: "引用：喜欢的类型", exact: true }),
  ).toBeVisible();
  await screenshot(page, "rich-interactive-light");

  const state = diagnosticsByPage.get(page)!;
  await composer(page).getByRole("textbox", { name: "消息内容" }).fill("就按这些类型推荐");
  await page.getByRole("button", { name: "Send" }).click();
  await expect.poll(() => state.runPosts.length).toBe(1);
  const body = state.runPosts[0].body as {
    input: { text: string; references: Array<Record<string, unknown>> };
  };
  expect(body.input.text).toBe("就按这些类型推荐");
  expect(body.input.references).toHaveLength(1);
  expect(body.input.references[0]).toMatchObject({
    type: "ui_selection",
    target: {
      message_id: "entry-assistant-interactive",
      revision_id: "rev-2",
      block_index: 0,
      control_id: "genre",
      values: ["scifi"],
    },
  });
});

test("renders rich cards at 1440 dark", async ({ page }) => {
  await bootUi(page, { theme: "dark" });
  await page.emulateMedia({ colorScheme: "dark" });
  await page.reload();
  await expect(
    assistantArticle(page, "entry-assistant-rich").getByTestId("rich-media-card"),
  ).toHaveCount(3);
  await screenshot(page, "rich-order-1440-dark");
});

test("renders rich cards at 390 light", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await bootUi(page);
  const article = assistantArticle(page, "entry-assistant-rich");
  await expect(article.getByTestId("rich-media-card")).toHaveCount(3);
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(1);
  await screenshot(page, "rich-order-390-light");
});
