import { mkdirSync } from "node:fs";
import { resolve } from "node:path";

import { expect, test, type Page, type Route } from "@playwright/test";

import { seedChatModel } from "./support/seedChatModel";

/**
 * GENUI-V1 mock coverage: parsing/rendering of `:::otaku-ui-v1` blocks, the
 * composer bridge (`ui_selection`), fallbacks for malformed blocks, and the
 * responsive/visual acceptance gates. Everything here runs against a fully
 * mocked `/api/**` surface (desktop/tablet/mobile projects); the real fake
 * backend flow lives in `genui.fake.spec.ts`.
 *
 * Source of truth for the accepted wire format and cases:
 * docs/frontend-qa/deepseek/v2/acceptance.json.
 */

const SESSION_ID = "session-genui-mock";
const SCREENS_DIR = resolve(__dirname, "../.artifacts/review-genui-v2/screens");

const TYPES_SPEC = {
  specVersion: 1,
  root: {
    type: "Stack",
    gap: 8,
    children: [
      {
        type: "ChoiceGroup",
        id: "genre",
        label: "喜欢的类型",
        multiple: true,
        options: [
          { value: "mystery", label: "悬疑" },
          { value: "comedy", label: "喜剧" },
          { value: "scifi", label: "科幻" },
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

const DATE_SPEC = {
  specVersion: 1,
  root: {
    type: "Stack",
    gap: 8,
    children: [
      {
        type: "DatePicker",
        id: "day",
        label: "观影日期",
        min: "2027-01-01",
        max: "2027-01-31",
      },
      {
        type: "Button",
        label: "加入输入框",
        action: "addSelectionToComposer",
        sources: ["day"],
      },
    ],
  },
} as const;

/** Newer spec version: must fall back instead of rendering. */
const DATE_SPEC_V2 = {
  specVersion: 2,
  root: {
    type: "Stack",
    gap: 8,
    children: [
      {
        type: "DatePicker",
        id: "day",
        label: "观影日期",
        min: "2027-01-01",
        max: "2027-01-31",
      },
      {
        type: "Button",
        label: "加入输入框",
        action: "addSelectionToComposer",
        sources: ["day"],
      },
    ],
  },
} as const;

const BAD_SOURCE_SPEC = {
  specVersion: 1,
  root: {
    type: "Stack",
    gap: 8,
    children: [
      {
        type: "ChoiceGroup",
        id: "genre",
        label: "喜欢的类型",
        multiple: true,
        options: [{ value: "mystery", label: "悬疑" }],
      },
      {
        type: "Button",
        label: "加入输入框",
        action: "addSelectionToComposer",
        sources: ["absent"],
      },
    ],
  },
} as const;

const UNKNOWN_ACTION_SPEC = {
  specVersion: 1,
  root: {
    type: "Stack",
    gap: 8,
    children: [
      {
        type: "ChoiceGroup",
        id: "genre",
        label: "喜欢的类型",
        multiple: true,
        options: [{ value: "mystery", label: "悬疑" }],
      },
      {
        type: "Button",
        label: "加入输入框",
        action: "sendToAgent",
        sources: ["genre"],
      },
    ],
  },
} as const;

const INVALID_DATE_SPEC = {
  specVersion: 1,
  root: {
    type: "Stack",
    gap: 8,
    children: [
      { type: "DatePicker", id: "day", defaultValue: "2027-02-29" },
      {
        type: "Button",
        label: "加入输入框",
        action: "addSelectionToComposer",
        sources: ["day"],
      },
    ],
  },
} as const;

function uiLine(spec: unknown): string {
  return `:::otaku-ui-v1 ${JSON.stringify(spec)}\n`;
}

const EXAMPLE_LINE = "```text\n" + uiLine(TYPES_SPEC) + "```\n";

/** Accepted answer: text, card, text, card, text. */
const TURN_CONTENT =
  "先选喜欢的类型。\n" +
  uiLine(TYPES_SPEC) +
  "可以再选一天。\n" +
  uiLine(DATE_SPEC) +
  "选好后，我再按你的偏好推荐。";

interface MockReferencedItem {
  id: string;
  type: string;
  target: Record<string, unknown>;
  annotation?: string;
}

interface MockTranscriptEntry {
  entry_id: string;
  run_id: string;
  turn_id: string;
  attempt_no: number;
  role: "user" | "assistant";
  content: string;
  source_version: string;
  references?: MockReferencedItem[];
  genui?: { spec_version: number } | null;
}

interface MockState {
  transcript: MockTranscriptEntry[];
  runs: Map<string, { status: string; state_version: number }>;
  /** Every accepted `POST .../runs` body, in order. */
  runPosts: Array<{ body: unknown; idempotencyKey?: string }>;
  /** Capability-negotiation request bodies, to pin the POST + model contract. */
  capabilityRequests: Array<{ schema_version?: string; model?: unknown }>;
  unexpectedApiRequests: string[];
  pageErrors: string[];
}

const diagnosticsByPage = new WeakMap<Page, MockState>();

function seededTranscript(): MockTranscriptEntry[] {
  return [
    {
      entry_id: "entry-user-1",
        run_id: "run-user-1",
        turn_id: "turn-user-1",
      attempt_no: 1,
      role: "user",
      content: "帮我挑电影，先让我多选喜欢的类型，再用另一张卡片选一个观影日期。",
      source_version: "rev-1",
    },
    {
      entry_id: "entry-assistant-1",
      run_id: "run-seed",
      turn_id: "turn-seed",
      attempt_no: 1,
      role: "assistant",
      content: TURN_CONTENT,
      source_version: "rev-2",
      genui: { spec_version: 1 },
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
    /** Terminal status per seeded run; defaults to `succeeded`. */
    runStatuses?: Record<string, string>;
  } = {},
) {
  // Mock state is captured once per test; expectations are asserted in afterEach
  // so any unexpected API call fails the test without masking its main assertion.
  diagnosticsByPage.set(page, {
    transcript: (options.entries ?? seededTranscript()).map((entry) => ({ ...entry })),
    runs: new Map(),
    runPosts: [],
    capabilityRequests: [],
    unexpectedApiRequests: [],
    pageErrors: [],
  });
  const state = diagnosticsByPage.get(page)!;
  // Seeded history runs are terminal; registering them keeps history rendering
  // from surfacing a "会话或 Run 已不可用" banner (mock-only artifact).
  for (const entry of state.transcript) {
    const status = options.runStatuses?.[entry.run_id] ?? "succeeded";
    state.runs.set(entry.run_id, { status, state_version: 3 });
  }
  page.on("pageerror", (error) => state.pageErrors.push(error.message));

  await page.addInitScript((sessionId) => {
    window.sessionStorage.setItem("otakuneko:chat:active-session", sessionId);
  }, SESSION_ID);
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
      // `genui.spec_versions` is the capability-negotiation contract; the
      // client only sends the top-level `genui` request field when 1 is listed.
      await json(route, {
        schema_version: "1.0",
        reasoning: { supported: false, selections: ["auto"], default: "auto" },
        genui: { spec_versions: [1] },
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
      const body = request.postDataJSON() as {
        input: { text: string; references?: MockReferencedItem[] };
      };
      state.runPosts.push({
        body,
        idempotencyKey: request.headers()["idempotency-key"],
      });
      const runId = `run-mock-${state.runPosts.length}`;
      state.runs.set(runId, { status: "succeeded", state_version: 3 });
      state.transcript.push({
        entry_id: `entry-user-${state.runPosts.length + 1}`,
        run_id: runId,
        turn_id: runId,
        attempt_no: 1,
        role: "user",
        content: body.input.text,
        source_version: "rev-3",
        ...(body.input.references?.length
          ? { references: body.input.references }
          : {}),
      });
      state.transcript.push({
        entry_id: `entry-assistant-${state.runPosts.length + 1}`,
        run_id: runId,
        turn_id: runId,
        attempt_no: 1,
        role: "assistant",
        content: "已收到结构化输入。",
        source_version: "rev-3",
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

function assistantArticle(page: Page, entryId = "entry-assistant-1") {
  return page.locator(`article[data-entry-id="${entryId}"]`);
}

function blocks(page: Page, entryId = "entry-assistant-1") {
  return assistantArticle(page, entryId).getByTestId("genui-block");
}

function composer(page: Page) {
  return page.getByTestId("chat-composer");
}

test("renders two interactive cards in answer order with readable option labels", async ({
  page,
}) => {
  await bootUi(page);
  const article = assistantArticle(page);

  await expect(blocks(page)).toHaveCount(2);
  await expect(article.getByTestId("genui-block").nth(0)).toHaveAttribute(
    "data-block-index",
    "0",
  );
  await expect(article.getByTestId("genui-block").nth(1)).toHaveAttribute(
    "data-block-index",
    "1",
  );
  await expect(article).toContainText("先选喜欢的类型。");
  await expect(article).toContainText("可以再选一天。");
  await expect(article).toContainText("选好后，我再按你的偏好推荐。");
  await expect(
    blocks(page).nth(0).getByRole("button", { name: "悬疑" }),
  ).toBeVisible();
  await expect(
    blocks(page).nth(0).getByRole("button", { name: "喜剧" }),
  ).toBeVisible();
  await expect(
    blocks(page).nth(0).getByRole("button", { name: "科幻" }),
  ).toBeVisible();
  await expect(blocks(page).nth(1).getByTestId("genui-date-input")).toBeVisible();
  await expect(
    blocks(page).nth(1).getByRole("button", { name: "加入输入框" }),
  ).toBeVisible();  // Capability negotiation must stay on the POST agent endpoint with the target model.
  const diagnostics = diagnosticsByPage.get(page)!;
  expect(diagnostics.capabilityRequests.length).toBeGreaterThan(0);
  expect(diagnostics.capabilityRequests[0]?.model).toMatchObject({
    name: "deepseek-flash",
    endpoint: "https://api.deepseek.com",
  });
});

test("composer discovery entry prefills the interactive-card draft without a Run", async ({
  page,
}, testInfo) => {
  // Narrow containers intentionally collapse secondary composer tools
  // (Composer.module.css:790-794), so the discovery entry is desktop-only.
  test.skip(
    testInfo.project.name !== "desktop",
    "the discovery entry lives in the desktop composer tools menu",
  );
  const state = await bootUi(page);
  const textbox = composer(page).getByRole("textbox", { name: "消息内容" });

  await page.getByRole("button", { name: "添加内容或工具" }).click();
  const discoveryEntry = page.getByTestId("genui-compose-draft-menu");
  await expect(discoveryEntry).toBeVisible();
  await expect(discoveryEntry).toContainText("用交互卡片回答");
  await expect(discoveryEntry).toContainText("预填草稿");

  mkdirSync(SCREENS_DIR, { recursive: true });
  const suffix =
    testInfo.project.name === "mobile"
      ? "390"
      : testInfo.project.name === "tablet"
        ? "768"
        : "1440";
  await page.screenshot({
    path: resolve(SCREENS_DIR, `genui-mock-${suffix}-discovery-entry.png`),
    // Viewport capture: full-page capture scrolls the page and antd auto-hides
    // the open popover, which would produce a screenshot of the closed menu.
    fullPage: false,
  });

  // Discovery entry only prefills the draft: it must never send or start a Run.
  await discoveryEntry.click();
  await expect(textbox).toHaveValue(/用交互卡片来问我/);
  await expect.poll(() => state.runPosts.length).toBe(0);
});

test("does not parse blocks for plain text, code fences, user rows, or old answers", async ({
  page,
}) => {
  const plain = "一般可以先按时长和类型筛选。";
  await bootUi(page, {
    entries: [
      {
        entry_id: "entry-user-1",
        run_id: "run-user-1",
        turn_id: "turn-user-1",
        attempt_no: 1,
        role: "user",
        content: "帮我挑电影。",
        source_version: "rev-1",
      },
      {
        entry_id: "entry-assistant-plain",
        run_id: "run-plain",
        turn_id: "turn-plain",
        attempt_no: 1,
        role: "assistant",
        content: plain,
        source_version: "rev-2",
        genui: { spec_version: 1 },
      },
      {
        entry_id: "entry-assistant-example",
        run_id: "run-example",
        turn_id: "turn-example",
        attempt_no: 1,
        role: "assistant",
        content: EXAMPLE_LINE,
        source_version: "rev-2",
        genui: { spec_version: 1 },
      },
      {
        entry_id: "entry-user-line",
        run_id: "run-user-line",
        turn_id: "turn-user-line",
        attempt_no: 1,
        role: "user",
        content: uiLine(TYPES_SPEC),
        source_version: "rev-2",
        genui: { spec_version: 1 },
      },
      {
        entry_id: "entry-assistant-legacy",
        run_id: "run-legacy",
        turn_id: "turn-legacy",
        attempt_no: 1,
        role: "assistant",
        content: uiLine(TYPES_SPEC),
        source_version: "rev-2",
        // No negotiated capability at creation: the line must stay raw text.
      },
    ],
  });

  await expect(assistantArticle(page, "entry-assistant-plain")).toContainText(plain);
  await expect(blocks(page, "entry-assistant-plain")).toHaveCount(0);
  await expect(blocks(page, "entry-assistant-example")).toHaveCount(0);
  await expect(blocks(page, "entry-user-line")).toHaveCount(0);
  await expect(blocks(page, "entry-assistant-legacy")).toHaveCount(0);
  const legacyArticle = assistantArticle(page, "entry-assistant-legacy");
  await expect(legacyArticle).toContainText("（这张富内容卡片无法显示）");
  await expect(legacyArticle).not.toContainText("otaku-ui-v1");
  await expect(legacyArticle).not.toContainText("specVersion");
});

test("falls back for unsupported versions and malformed blocks while keeping text", async ({
  page,
}) => {
  const middle =
    "前文\n" + uiLine(TYPES_SPEC) + uiLine(DATE_SPEC_V2) + uiLine(DATE_SPEC) + "尾文";
  const brokenJson = `:::otaku-ui-v1 {"specVersion":1,\n后面的 **文字**\n${uiLine(DATE_SPEC)}`;
  await bootUi(page, {
    entries: [
      {
        entry_id: "entry-user-1",
        run_id: "run-user-1",
        turn_id: "turn-user-1",
        attempt_no: 1,
        role: "user",
        content: "帮我挑电影。",
        source_version: "rev-1",
      },
      {
        entry_id: "entry-assistant-middle",
        run_id: "run-middle",
        turn_id: "turn-middle",
        attempt_no: 1,
        role: "assistant",
        content: middle,
        source_version: "rev-2",
        genui: { spec_version: 1 },
      },
      {
        entry_id: "entry-assistant-broken",
        run_id: "run-broken",
        turn_id: "turn-broken",
        attempt_no: 1,
        role: "assistant",
        content: brokenJson,
        source_version: "rev-2",
        genui: { spec_version: 1 },
      },
      {
        entry_id: "entry-assistant-bad-source",
        run_id: "run-bad-source",
        turn_id: "turn-bad-source",
        attempt_no: 1,
        role: "assistant",
        content: uiLine(BAD_SOURCE_SPEC),
        source_version: "rev-2",
        genui: { spec_version: 1 },
      },
      {
        entry_id: "entry-assistant-unknown-action",
        run_id: "run-unknown-action",
        turn_id: "turn-unknown-action",
        attempt_no: 1,
        role: "assistant",
        content: uiLine(UNKNOWN_ACTION_SPEC),
        source_version: "rev-2",
        genui: { spec_version: 1 },
      },
      {
        entry_id: "entry-assistant-invalid-date",
        run_id: "run-invalid-date",
        turn_id: "turn-invalid-date",
        attempt_no: 1,
        role: "assistant",
        content: uiLine(INVALID_DATE_SPEC),
        source_version: "rev-2",
        genui: { spec_version: 1 },
      },
    ],
  });

  const middleArticle = assistantArticle(page, "entry-assistant-middle");
  await expect(blocks(page, "entry-assistant-middle")).toHaveCount(2);
  await expect(
    middleArticle.getByTestId("genui-fallback"),
  ).toHaveCount(1);
  await expect(middleArticle).toContainText("前文");
  await expect(middleArticle).toContainText("尾文");

  const brokenArticle = assistantArticle(page, "entry-assistant-broken");
  await expect(blocks(page, "entry-assistant-broken")).toHaveCount(1);
  await expect(brokenArticle.getByTestId("genui-fallback")).toHaveCount(1);
  await expect(brokenArticle).toContainText("后面的");
  await expect(brokenArticle).toContainText("文字");

  for (const id of [
    "entry-assistant-bad-source",
    "entry-assistant-unknown-action",
    "entry-assistant-invalid-date",
  ]) {
    await expect(blocks(page, id)).toHaveCount(0);
    await expect(
      assistantArticle(page, id).getByTestId("genui-fallback"),
    ).toHaveCount(1);
  }
});

test("card selections become composer references and only Send starts one run", async ({
  page,
}) => {
  const state = await bootUi(page);
  const genres = blocks(page).nth(0);

  await genres.getByRole("button", { name: "悬疑" }).click();
  await genres.getByRole("button", { name: "科幻" }).click();
  await expect(genres.getByRole("button", { name: "悬疑" })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await expect(genres.getByRole("button", { name: "科幻" })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await genres.getByRole("button", { name: "加入输入框" }).click();

  const chips = composer(page).getByTestId("reference-chip-list");
  await expect(
    chips.getByRole("button", { name: "引用：喜欢的类型", exact: true }),
  ).toBeVisible();
  // The chip shows the control label; the selected values live in its detail view.
  await expect(composer(page).getByTestId("reference-detail")).toContainText(
    "悬疑、科幻",
  );
  // Selecting/adding cards is a composer draft action, never a Run.
  await expect.poll(() => state.runPosts.length).toBe(0);

  const dayBlock = blocks(page).nth(1);
  await dayBlock.getByTestId("genui-date-input").fill("2027-01-12");
  await expect(dayBlock.getByTestId("genui-date-input")).toHaveValue("2027-01-12");
  await dayBlock.getByRole("button", { name: "加入输入框" }).click();
  await expect(
    chips.getByRole("button", { name: "引用：观影日期", exact: true }),
  ).toBeVisible();
  // Remove the date card before sending (acceptance `removeBeforeSend`).
  await chips.getByRole("button", { name: "移除引用：观影日期", exact: true }).click();
  await expect(
    chips.getByRole("button", { name: "引用：观影日期", exact: true }),
  ).toHaveCount(0);

  await composer(page)
    .getByRole("textbox", { name: "消息内容" })
    .fill("只想看短片");
  await page.getByRole("button", { name: "Send" }).click();
  await expect.poll(() => state.runPosts.length).toBe(1);

  const body = state.runPosts[0].body as {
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
  expect(body.input.text).toBe("只想看短片");
  expect(body.input.references).toHaveLength(1);
  expect(body.input.references?.[0]).toMatchObject({
    type: "ui_selection",
    target: {
      message_id: "entry-assistant-1",
      revision_id: "rev-2",
      block_index: 0,
      control_id: "genre",
      values: ["mystery", "scifi"],
    },
  });
  expect(JSON.stringify(body)).not.toContain("2027-01-12");
});

test("zoom preview opens, traps nothing and closes with Escape", async ({ page }) => {
  await bootUi(page);
  const genres = blocks(page).nth(0);

  await genres.getByTestId("genui-zoom-open").click();
  const dialog = page.getByTestId("genui-zoom-dialog");
  await expect(dialog).toBeVisible();
  await expect(dialog).toHaveAttribute("aria-modal", "true");
  await expect(dialog.getByRole("button", { name: "悬疑" })).toBeVisible();

  await page.keyboard.press("Escape");
  await expect(page.getByTestId("genui-zoom-dialog")).toHaveCount(0);
});

test("option buttons are keyboard operable and keep the draft untouched", async ({
  page,
}) => {
  const state = await bootUi(page);
  const genres = blocks(page).nth(0);
  const mystery = genres.getByRole("button", { name: "悬疑" });

  await mystery.focus();
  await page.keyboard.press("Enter");
  await expect(mystery).toHaveAttribute("aria-pressed", "true");
  await expect(
    composer(page).getByRole("textbox", { name: "消息内容" }),
  ).toHaveValue("");
  await expect.poll(() => state.runPosts.length).toBe(0);
});

test("answer cards do not cause horizontal overflow at the project viewport", async ({
  page,
}, testInfo) => {
  await bootUi(page);
  await expect(blocks(page)).toHaveCount(2);

  const overflow = await page.evaluate(() => {
    const root = document.documentElement;
    return {
      scrollWidth: root.scrollWidth,
      clientWidth: root.clientWidth,
      bodyOverflowX: getComputedStyle(document.body).overflowX,
    };
  });
  expect(overflow.scrollWidth).toBeLessThanOrEqual(overflow.clientWidth + 1);

  for (const index of [0, 1]) {
    const box = await blocks(page).nth(index).boundingBox();
    expect(box).not.toBeNull();
    const viewport = page.viewportSize();
    expect(box!.x).toBeGreaterThanOrEqual(0);
    expect(box!.x + box!.width).toBeLessThanOrEqual(viewport!.width + 1);
  }

  mkdirSync(SCREENS_DIR, { recursive: true });
  const suffix =
    testInfo.project.name === "mobile"
      ? "390"
      : testInfo.project.name === "tablet"
        ? "768"
        : "1440";
  if (suffix !== "768") {
    await page.screenshot({
      path: resolve(SCREENS_DIR, `genui-mock-${suffix}.png`),
      fullPage: true,
    });
  }
});

test("dark theme and reduced motion keep the cards readable and contained", async ({
  page,
}, testInfo) => {
  await page.emulateMedia({ colorScheme: "dark", reducedMotion: "reduce" });
  await bootUi(page, { theme: "dark" });
  await expect(blocks(page)).toHaveCount(2);

  const overflow = await page.evaluate(() => {
    const root = document.documentElement;
    return root.scrollWidth <= root.clientWidth + 1;
  });
  expect(overflow).toBe(true);

  mkdirSync(SCREENS_DIR, { recursive: true });
  const name =
    testInfo.project.name === "mobile"
      ? "genui-mock-390-dark.png"
      : testInfo.project.name === "tablet"
        ? "genui-mock-768-dark.png"
        : "genui-mock-1440-dark.png";
  await page.screenshot({ path: resolve(SCREENS_DIR, name), fullPage: true });
});

test("mobile date selection works without stealing the composer position", async ({
  page,
}, testInfo) => {
  test.skip(testInfo.project.name !== "mobile", "mobile-only date interaction");
  await bootUi(page);
  const day = blocks(page).nth(1).getByTestId("genui-date-input");
  await day.scrollIntoViewIfNeeded();
  await day.fill("2027-01-12");
  await expect(day).toHaveValue("2027-01-12");

  const composerVisible = await composer(page).isVisible();
  expect(composerVisible).toBe(true);
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1,
  );
  expect(overflow).toBe(true);
});

// G3 degradation: a cancelled/failed Run keeps the already-shown blocks but they
// must be read-only, so no second Run can be started from an interrupted answer.
test("interrupted answer renders blocks read-only with no submittable card", async ({
  page,
}) => {
  await bootUi(page, {
    entries: [
      {
        entry_id: "entry-user-cancelled",
        run_id: "run-cancelled-user",
        turn_id: "turn-cancelled-user",
        attempt_no: 1,
        role: "user",
        content: "帮我挑电影，先让我多选喜欢的类型，再用另一张卡片选一个观影日期。",
        source_version: "rev-cancelled-user",
      },
      {
        entry_id: "entry-assistant-cancelled",
        run_id: "run-cancelled",
        turn_id: "turn-cancelled",
        attempt_no: 1,
        role: "assistant",
        content: TURN_CONTENT,
        source_version: "rev-cancelled",
        genui: { spec_version: 1 },
      },
    ],
    runStatuses: { "run-cancelled": "cancelled" },
  });

  const cancelledBlocks = blocks(page, "entry-assistant-cancelled");
  await expect(cancelledBlocks).toHaveCount(2);
  await expect(
    cancelledBlocks.nth(0).getByRole("button", { name: "加入输入框" }),
  ).toBeDisabled();
  await expect(
    cancelledBlocks.nth(0).getByRole("button", { name: "悬疑" }),
  ).toBeDisabled();
  await expect(
    cancelledBlocks.nth(1).getByTestId("genui-date-input"),
  ).toBeDisabled();
  // The composer chip list exists but stays empty for a read-only answer.
  await expect(
    composer(page).getByTestId("reference-chip-list").getByRole("button"),
  ).toHaveCount(0);
});
