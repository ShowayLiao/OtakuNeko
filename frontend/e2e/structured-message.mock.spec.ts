import { expect, test, type Page, type Route } from "@playwright/test";
import { seedChatModel } from "./support/seedChatModel";

/**
 * Structured message composer/history against a scripted HTTP mock.
 *
 * Runs on the desktop/tablet/mobile projects. The mock mirrors the frozen
 * `structured-message-input-v1` shapes: persisted transcript rows carry
 * `references`/`display`/`source_version`, and Run creation must receive
 * `input: { text, references }` with code-point quote ranges.
 */

const SESSION_ID = "session-mock-1";

type TranscriptEntry = {
  entry_id: string;
  run_id: string;
  turn_id: string;
  attempt_no: number;
  role: "user" | "assistant";
  content: string;
  source_version: string | null;
  references?: unknown[];
  display?: unknown[];
};

type MockState = {
  transcript: TranscriptEntry[];
  runs: Map<string, { status: string; state_version: number }>;
  runPosts: Array<{ body: unknown; idempotencyKey: string | undefined }>;
  unexpectedApiRequests: string[];
  pageErrors: string[];
};

const mediaReference = {
  id: "ref-media-1",
  type: "media",
  target: { kind: "local", media_id: "42" },
};

const quoteReference = {
  id: "ref-quote-1",
  type: "quote",
  target: {
    message_id: "entry-user-1",
    revision_id: "rev-1",
    selected_text: "第一句",
    range: { start: 0, end: 3 },
  },
};

const SEEDED_TRANSCRIPT: TranscriptEntry[] = [
  {
    entry_id: "entry-user-1",
    run_id: "run-1",
    turn_id: "run-1",
    attempt_no: 1,
    role: "user",
    content: "第一句。第二句！",
    source_version: "rev-1",
    references: [mediaReference],
    display: [
      {
        reference_id: "ref-media-1",
        type: "media",
        available: true,
        title: "千与千寻",
        subtitle: "2001 · 剧场版",
      },
    ],
  },
  {
    entry_id: "entry-assistant-1",
    run_id: "run-1",
    turn_id: "run-1",
    attempt_no: 1,
    role: "assistant",
    content: "已收到媒体引用。",
    source_version: "rev-1",
  },
  {
    entry_id: "entry-user-2",
    run_id: "run-2",
    turn_id: "run-2",
    attempt_no: 1,
    role: "user",
    content: "再引用上一句。",
    source_version: "rev-2",
    references: [quoteReference],
    display: [
      {
        reference_id: "ref-quote-1",
        type: "quote",
        available: true,
        title: "引用「第一句」",
        subtitle: "引用消息",
      },
    ],
  },
  {
    entry_id: "entry-assistant-2",
    run_id: "run-2",
    turn_id: "run-2",
    attempt_no: 1,
    role: "assistant",
    content: "已收到引用。",
    source_version: "rev-2",
  },
];

const diagnosticsByPage = new WeakMap<Page, MockState>();

test.afterEach(async ({ page }) => {
  const state = diagnosticsByPage.get(page);
  if (!state) return;
  expect(state.unexpectedApiRequests).toEqual([]);
  expect(state.pageErrors).toEqual([]);
});

function json(route: Route, body: unknown, status = 200) {
  return route.fulfill({
    status,
    contentType: "application/json",
    headers: { "cache-control": "no-store" },
    body: JSON.stringify(body),
  });
}

function displayEcho(reference: { id: string; type: string; target: unknown }) {
  const target = reference.target as Record<string, unknown>;
  const quoteText =
    typeof target.selected_text === "string" ? target.selected_text : "";
  return {
    reference_id: reference.id,
    type: reference.type,
    available: true,
    title:
      reference.type === "quote"
        ? `引用「${quoteText}」`
        : `媒体 ${String(target.media_id ?? "")}`,
    subtitle: reference.type === "quote" ? "引用消息" : "本地媒体",
  };
}

async function bootUi(page: Page) {
  const state: MockState = {
    transcript: SEEDED_TRANSCRIPT.map((entry) => ({ ...entry })),
    runs: new Map([
      ["run-1", { status: "succeeded", state_version: 3 }],
      ["run-2", { status: "succeeded", state_version: 3 }],
    ]),
    runPosts: [],
    unexpectedApiRequests: [],
    pageErrors: [],
  };
  diagnosticsByPage.set(page, state);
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
        settings: { onboarding: { dismissed: true }, theme: "system" },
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
      await json(route, {
        schema_version: "1.0",
        reasoning: { supported: false, selections: ["auto"], default: "auto" },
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

    const runCollection = path.match(
      /\/api\/v2\/agent\/sessions\/([^/]+)\/runs$/,
    );
    if (method === "POST" && runCollection) {
      const body = request.postDataJSON() as {
        input: { text: string; references?: Array<{ id: string; type: string; target: unknown }> };
      };
      state.runPosts.push({
        body,
        idempotencyKey: request.headers()["idempotency-key"],
      });
      const runId = `run-mock-${state.runPosts.length}`;
      state.runs.set(runId, { status: "succeeded", state_version: 3 });
      state.transcript.push({
        entry_id: `entry-user-${state.runPosts.length + 2}`,
        run_id: runId,
        turn_id: runId,
        attempt_no: 1,
        role: "user",
        content: body.input.text,
        source_version: "rev-3",
        ...(body.input.references?.length
          ? {
              references: body.input.references,
              display: body.input.references.map(displayEcho),
            }
          : {}),
      });
      state.transcript.push({
        entry_id: `entry-assistant-${state.runPosts.length + 2}`,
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
  await expect(
    page.locator('article[data-message-role="user"]'),
  ).toHaveCount(2);
  return state;
}

function selectMessageText(
  page: Page,
  entryId: string,
  start: number,
  end: number,
) {
  return page.evaluate(
    ({ entryId: id, start: from, end: to }) => {
      const article = document.querySelector(
        `article[data-entry-id="${id}"]`,
      );
      const container = article?.querySelector("[data-message-content]");
      if (!container) throw new Error("message content missing");
      const walker = document.createTreeWalker(container, NodeFilter.SHOW_TEXT);
      const node = walker.nextNode();
      if (!node) throw new Error("message text node missing");
      const range = document.createRange();
      range.setStart(node, from);
      range.setEnd(node, to);
      const selection = window.getSelection();
      selection?.removeAllRanges();
      selection?.addRange(range);
      const rect = range.getBoundingClientRect();
      container.dispatchEvent(
        new MouseEvent("mouseup", {
          bubbles: true,
          clientX: rect.left + rect.width / 2,
          clientY: rect.top,
        }),
      );
    },
    { entryId, start, end },
  );
}

test("shows persisted reference cards collapsed, read-only, one open at a time", async ({
  page,
}) => {
  await bootUi(page);

  const historyChips = page
    .locator('article[data-entry-id="entry-user-1"]')
    .getByTestId("reference-chip-list");
  await expect(historyChips.getByRole("button", { name: "引用：千与千寻" })).toBeVisible();
  await expect(page.getByTestId("reference-detail")).toHaveCount(0);

  await historyChips.getByRole("button", { name: "引用：千与千寻" }).click();
  await expect(page.getByTestId("reference-detail")).toHaveCount(1);
  await expect(page.getByTestId("reference-detail")).toContainText("千与千寻");
  await expect(page.getByTestId("reference-detail")).toContainText("作品引用");
  await expect(page.getByTestId("reference-detail")).not.toContainText("媒体库");
  await expect(page.getByRole("textbox", { name: "引用评论" })).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: /移除引用/ }),
  ).toHaveCount(0);

  await page
    .locator('article[data-entry-id="entry-user-2"]')
    .getByRole("button", { name: "引用：第一句", exact: true })
    .click();
  await expect(page.getByTestId("reference-detail")).toHaveCount(1);
  await expect(page.getByTestId("reference-quote-text")).toContainText("第一句");
});

test("sends a selection quote with an empty body and no annotation", async ({
  page,
}) => {
  const state = await bootUi(page);

  await selectMessageText(page, "entry-user-1", 4, 7);
  const menu = page.getByRole("menu", { name: "选中文字操作" });
  await expect(menu).toBeVisible();
  await menu.getByRole("menuitem", { name: "引用" }).click();

  const composerChips = page
    .getByTestId("chat-composer")
    .getByTestId("reference-chip-list");
  await expect(
    composerChips.getByRole("button", { name: "引用：第二句", exact: true }),
  ).toBeVisible();
  await expect(
    page
      .getByTestId("chat-composer")
      .getByRole("textbox", { name: "消息内容" }),
  ).toHaveValue("");

  await page.getByRole("button", { name: "Send" }).click();
  await expect.poll(() => state.runPosts.length).toBe(1);
  const body = state.runPosts[0].body as {
    input: {
      text: string;
      references: Array<{
        type: string;
        target: unknown;
        annotation?: string;
      }>;
    };
  };
  expect(body.input.text).toBe("");
  expect(body.input.references).toHaveLength(1);
  expect(body.input.references[0]).toMatchObject({
    type: "quote",
    target: {
      message_id: "entry-user-1",
      revision_id: "rev-1",
      selected_text: "第二句",
      range: { start: 4, end: 7 },
    },
  });
  expect(body.input.references[0].annotation).toBeUndefined();
  expect(state.runPosts[0].idempotencyKey).toBeTruthy();

  // The optimistic bubble and the refreshed transcript share the card component.
  const lastUser = page.locator('article[data-message-role="user"]').last();
  await expect(
    lastUser.getByTestId("reference-chip-list").getByRole("button", {
      name: "引用：第二句",
      exact: true,
    }),
  ).toBeVisible();
  await expect(lastUser).not.toContainText("参考媒体：");
});

test("edits a reference comment before sending", async ({ page }) => {
  const state = await bootUi(page);

  await selectMessageText(page, "entry-user-1", 4, 7);
  await page
    .getByRole("menu", { name: "选中文字操作" })
    .getByRole("menuitem", { name: "引用" })
    .click();

  const composer = page.getByTestId("chat-composer");
  await expect(
    composer
      .getByTestId("reference-chip-list")
      .getByRole("button", { name: "引用：第二句", exact: true }),
  ).toBeVisible();
  // Adding a quote auto-expands its editable detail card and focuses the
  // comment box; clicking the chip again would collapse it.
  await expect(composer.getByTestId("reference-detail")).toBeVisible();
  await composer.getByRole("textbox", { name: "引用评论" }).fill("很喜欢的片段");
  await page.getByRole("button", { name: "Send" }).click();

  await expect.poll(() => state.runPosts.length).toBe(1);
  const body = state.runPosts[0].body as {
    input: { references: Array<{ annotation?: string }> };
  };
  expect(body.input.references[0].annotation).toBe("很喜欢的片段");
});
