import { expect, test, type Page, type Route } from "@playwright/test";
import { SEEDED_CHAT_MODEL, seedChatModel } from "./support/seedChatModel";

type MockMode =
  | "pending"
  | "pending-delta"
  | "succeeded"
  | "failed"
  | "unknown"
  | "cancel-conflict";
type MockState = {
  mode: MockMode;
  sessions: Array<{ session_id: string; created_at: string | null }>;
  transcript: Array<{
    entry_id: string;
    run_id: string;
    role: "user" | "assistant";
    content: string;
  }>;
  runs: Map<
    string,
    {
      status: string;
      state_version: number;
      last_durable_sequence: number;
      safe_error_code?: string;
    }
  >;
  eventsRequests: number;
  pageLoads: number;
  runPosts: Array<{
    url: string;
    body: unknown;
    authorization: string | undefined;
    idempotencyKey: string | undefined;
  }>;
  cancelPosts: Array<{ body: unknown; idempotencyKey: string | undefined }>;
  unexpectedApiRequests: string[];
  pageErrors: string[];
};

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

function eventStream(runId: string) {
  const envelope = {
    schema_version: "1.0",
    event_id: "mock-model-completed",
    run_id: runId,
    sequence: 2,
    occurred_at: "2026-11-18T10:00:00Z",
    event_type: "model.completed",
    payload_type: "ModelCompleted",
    durability: "durable_fact",
    payload: { reasoning_canary: "REASONING_CANARY", api_key: "SECRET_CANARY" },
  };
  return `id: 2\nevent: run.event\ndata: ${JSON.stringify(envelope)}\n\n`;
}

function deltaStream(runId: string) {
  const envelope = {
    schema_version: "1.0",
    event_id: "mock-resumed-delta",
    run_id: runId,
    sequence: null,
    occurred_at: "2026-11-18T10:00:00Z",
    event_type: "message.delta",
    payload_type: "MessageDelta",
    durability: "ephemeral_delta",
    payload: { text: "A resumed safe delta." },
  };
  return `event: run.event\ndata: ${JSON.stringify(envelope)}\n\n`;
}

async function bootUi(page: Page, mode: MockMode = "pending", guest = false) {
  const state: MockState = {
    mode,
    sessions: [{ session_id: "session-mock-1", created_at: null }],
    transcript: [],
    runs: new Map(),
    runPosts: [],
    cancelPosts: [],
    eventsRequests: 0,
    pageLoads: 0,
    unexpectedApiRequests: [],
    pageErrors: [],
  };
  diagnosticsByPage.set(page, state);
  page.on("pageerror", (error) => state.pageErrors.push(error.message));
  page.on("load", () => state.pageLoads++);
  await page.route("**/api/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    const method = request.method();

    if (method === "GET" && path === "/api/v2/auth/bootstrap") {
      await json(route, { mode: "local_single_user", owner_initialized: true });
      return;
    }
    if (method === "POST" && path === "/api/v2/auth/sessions/local") {
      guest = false;
      return json(route, {});
    }
    if (method === "GET" && path === "/api/v2/me") {
      if (guest) return json(route, { error: { code: "unauthenticated" } }, 401);
      await json(route, { user_id: "owner-1", tenant_id: "local", display_name: "Owner", status: "active" });
      return;
    }
    if (method === "GET" && path === "/api/v2/library/stats") {
      await json(route, {
        total: 0,
        by_media_type: { anime: 0, book: 0, game: 0, manga: 0, movie: 0, music: 0, other: 0, tv: 0 },
      });
      return;
    }
    if (method === "GET" && ["/api/v2/library/items", "/api/v2/plans"].includes(path)) {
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
    if (method === "PATCH" && path === "/api/v2/settings") {
      const body = route.request().postDataJSON() as {
        settings?: { theme?: string };
      } | null;
      await json(route, {
        settings: { onboarding: { dismissed: true }, theme: body?.settings?.theme ?? "system" },
        revisions: { theme: 2 },
      });
      return;
    }
    if (
      method === "POST" &&
      path === "/api/v2/agent/models/capabilities"
    ) {
      await json(route, {
        schema_version: "1.0",
        reasoning: { supported: false, selections: ["auto"], default: "auto" },
      });
      return;
    }
    if (method === "GET" && path === "/api/v2/features") {
      await json(route, {
        features: [
          { id: "data_sources", version: 1, access: "available" },
        ],
      });
      return;
    }
    if (method === "GET" && path === "/api/v2/agent/web-retrieval/config") {
      await json(route, {
        schema_version: "2.0",
        deployment: {
          available: false,
          unavailable_reason: "web_retrieval_not_authorized",
          feature_enabled: true,
          owner_managed: false,
          configured: false,
          key_configured: false,
          enabled: false,
          paused: false,
          revision: null,
          updated_at: null,
          parameters: {
            max_calls_per_run: 5,
            max_fetch_urls_per_run: 4,
            default_search_results: 5,
            search_timeout_seconds: 15,
            fetch_timeout_seconds: 20,
            max_response_bytes: 524288,
          },
          parameter_limits: {
            max_calls_per_run: { min: 0, max: 5 },
            max_fetch_urls_per_run: { min: 0, max: 4 },
            default_search_results: { min: 1, max: 5 },
            search_timeout_seconds: { min: 5, max: 30 },
            fetch_timeout_seconds: { min: 1, max: 30 },
            max_response_bytes: { min: 1024, max: 1048576 },
          },
          max_calls_per_run: 0,
          max_fetch_urls_per_run: 0,
          max_search_results: 0,
          last_outcome: null,
          billed_principal: "local-owner",
          estimated_unit_price: null,
          credential_storage: "encrypted_local_store",
        },
      });
      return;
    }
    if (method === "GET" && path === "/api/v2/agent/events/snapshot") {
      await json(route, {
        schema_version: "1.0",
        cursor: 0,
        earliest_cursor: 0,
        sessions: state.sessions.map((session) => ({
          ...session,
          session_id: session.session_id,
        })),
        active_runs: [...state.runs.entries()]
          .filter(([, run]) => run.status === "running")
          .map(([runId, run]) => ({
            run_id: runId,
            session_id: "session-mock-1",
            ...run,
          })),
      });
      return;
    }
    if (method === "GET" && path === "/api/v2/agent/events") {
      await route.fulfill({
        status: 200,
        headers: {
          "content-type": "text/event-stream; charset=utf-8",
          "cache-control": "no-cache",
        },
        body: "",
      });
      return;
    }
    if (method === "GET" && path === "/api/v2/agent/sessions") {
      await json(route, {
        schema_version: "1.0",
        items: state.sessions,
        next_cursor: null,
      });
      return;
    }
    if (method === "POST" && path === "/api/v2/agent/sessions") {
      const session = {
        session_id: "session-mock-created",
        created_at: "2026-11-18T10:00:00Z",
      };
      state.sessions.unshift(session);
      await json(route, { schema_version: "1.0", ...session }, 201);
      return;
    }
    if (method === "GET" && path.endsWith("/transcript")) {
      await json(route, {
        schema_version: "1.0",
        entries: state.transcript,
        next_cursor: null,
      });
      return;
    }
    if (method === "POST" && path === "/api/v2/agent/runs/statuses") {
      const body = request.postDataJSON() as { run_ids?: string[] };
      const runs = (body.run_ids ?? [])
        .map((runId) => ({ runId, run: state.runs.get(runId) }))
        .filter(
          (item): item is { runId: string; run: NonNullable<typeof item.run> } =>
            item.run !== undefined,
        )
        .map((item) => ({
          run_id: item.runId,
          session_id: "session-mock-1",
          ...item.run,
        }));
      await json(route, { schema_version: "1.0", runs });
      return;
    }

    const runCollection = path.match(
      /\/api\/v2\/agent\/sessions\/([^/]+)\/runs$/,
    );
    if (method === "POST" && runCollection) {
      const body = request.postDataJSON();
      state.runPosts.push({
        url: path,
        body,
        authorization: request.headers().authorization,
        idempotencyKey: request.headers()["idempotency-key"],
      });
      if (state.mode === "unknown") {
        await route.abort("failed");
        return;
      }

      const runId = `run-mock-${state.runPosts.length}`;
      const status =
        state.mode === "succeeded"
          ? "succeeded"
          : state.mode === "failed"
            ? "failed"
            : "running";
      state.runs.set(runId, {
        status,
        state_version: status === "running" ? 1 : 3,
        last_durable_sequence: 1,
        ...(status === "failed"
          ? { safe_error_code: "provider_authentication_failed" }
          : {}),
      });
      state.transcript.push({
        entry_id: `user-${runId}`,
        run_id: runId,
        role: "user",
        content: body.input.text,
      });
      if (state.mode === "succeeded") {
        state.transcript.push({
          entry_id: `assistant-${runId}`,
          run_id: runId,
          role: "assistant",
          content: "A safe synthetic answer.",
        });
      }
      await json(
        route,
        {
          schema_version: "1.0",
          session_id: runCollection[1],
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
      state.eventsRequests++;
      const run = state.runs.get(runPath[2]);
      const body =
        run?.status === "succeeded"
          ? eventStream(runPath[2])
          : state.mode === "pending-delta" && state.pageLoads > 1
            ? deltaStream(runPath[2])
            : "";
      await route.fulfill({
        status: 200,
        contentType: "text/event-stream",
        headers: { "cache-control": "no-store" },
        body,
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
        ...run,
      });
      return;
    }
    if (runPath && method === "POST" && runPath[3] === "cancel") {
      const run = state.runs.get(runPath[2]);
      state.cancelPosts.push({
        body: request.postDataJSON(),
        idempotencyKey: request.headers()["idempotency-key"],
      });
      if (state.mode === "cancel-conflict") {
        if (run) run.state_version += 1;
        await json(route, { error: { code: "conflict" } }, 409);
        return;
      }
      if (run) {
        run.status = "cancelled";
        run.state_version += 1;
      }
      await json(route, {
        schema_version: "1.0",
        run_id: runPath[2],
        ...(run ?? {
          status: "cancelled",
          state_version: 2,
          last_durable_sequence: 1,
        }),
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
  await seedChatModel(page);
  await page.goto("/");
  await page.addStyleTag({
    content: "nextjs-portal { pointer-events: none !important; }",
  });
  await expect(page.getByTestId("chat-composer")).toBeVisible();
  expect(state.unexpectedApiRequests).toEqual([]);
}

test("composer stays within the viewport and shows server session history", async ({
  page,
}) => {
  await bootUi(page);
  const viewportWidth = page.viewportSize()?.width ?? 0;
  const layout = await page.evaluate(() => ({
    documentWidth: document.documentElement.scrollWidth,
    viewportWidth: window.innerWidth,
  }));
  expect(layout.documentWidth).toBeLessThanOrEqual(viewportWidth);
  expect(layout.documentWidth).toBeLessThanOrEqual(layout.viewportWidth);
  expect(await page.getByTestId("chat-composer").boundingBox()).not.toBeNull();
  if (viewportWidth < 768) {
    await page.getByRole("button", { name: "打开会话历史" }).click();
  }
  await expect(
    page.locator('[data-testid="session-item"] button[aria-pressed]').last(),
  ).toBeVisible();
});

test("identity change clears an unsent composer draft", async ({ page }) => {
  await bootUi(page);
  const input = page.getByTestId("chat-composer").locator("textarea");
  await input.fill("unsent old identity draft");
  const sessionsRefresh = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" &&
      new URL(response.url()).pathname === "/api/v2/agent/sessions",
  );
  await page.evaluate(() =>
    window.dispatchEvent(new Event("agent:identity-changed")),
  );
  await sessionsRefresh;
  await expect(input).toHaveValue("");
});

test("changing the theme color in settings keeps the selected session and draft", async ({ page }) => {
  test.skip((page.viewportSize()?.width ?? 0) < 768, "Desktop settings navigation");
  await bootUi(page);
  const sessions = page.locator(
    '[data-testid="session-item"] button[aria-pressed]',
  );
  await expect(sessions).toHaveCount(1);
  await page.getByRole("button", { name: "新建会话" }).click();
  await expect(sessions).toHaveCount(2);
  await expect(sessions.first()).toHaveAttribute("aria-pressed", "true");
  const previousItem = page.locator('[data-testid="session-item"]').last();
  const previousSessionId = await previousItem.getAttribute("data-session-id");
  const previousSession = previousItem.locator("button[aria-pressed]");
  await previousSession.click();
  await expect(previousSession).toHaveAttribute("aria-pressed", "true");

  const input = page.getByTestId("chat-composer").locator("textarea");
  await input.fill("Draft for the older session");

  // 主题色入口已从侧栏浮层移入自定义设置的外观页。
  await page.getByRole("button", { name: "自定义设置" }).click();
  await expect(page).toHaveURL(/\/console\/appearance$/);
  const sakura = page.getByRole("button", { name: "樱花粉主题色" });
  await sakura.click();
  await expect(sakura).toHaveAttribute("aria-pressed", "true");

  await page.getByTestId("settings-back-to-chat").click();
  await expect(page).toHaveURL(/\/$/);
  await expect(
    page.locator('[data-testid="session-item"][data-active="true"]'),
  ).toHaveAttribute("data-session-id", previousSessionId ?? "");
  await expect(input).toHaveValue("Draft for the older session");
});

test("Stop sends one idempotent cancel command and waits for server terminal state", async ({
  page,
}) => {
  await bootUi(page, "pending");
  const input = page.getByTestId("chat-composer").locator("textarea");
  await input.fill("cancel this synthetic run");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByText("cancel this synthetic run")).toBeVisible();
  await expect(page.getByRole("button", { name: "Stop" })).toBeVisible();
  await page.getByRole("button", { name: "Stop" }).click();
  await expect(page.getByRole("button", { name: "Send" })).toBeVisible();
  await expect(
    page.getByRole("status").filter({ hasText: "运行已取消" }),
  ).toBeVisible();

  const state = diagnosticsByPage.get(page)!;
  expect(state.runPosts).toHaveLength(1);
  expect(state.runPosts[0].body).toEqual({
    schema_version: "1.0",
    client_request_id: expect.any(String),
    input: { text: "cancel this synthetic run" },
    model: SEEDED_CHAT_MODEL,
    permission_mode: "manual",
    reasoning: "auto",
  });
  expect(state.runPosts[0].idempotencyKey).toBe(
    (state.runPosts[0].body as { client_request_id: string }).client_request_id,
  );
  expect(state.cancelPosts).toHaveLength(1);
  expect(state.cancelPosts[0].idempotencyKey).toBe(
    (state.cancelPosts[0].body as { command_id: string }).command_id,
  );
  expect(state.runPosts[0].authorization).toBeUndefined();
});

test("409 refreshes Run status without automatically resending cancel", async ({
  page,
}) => {
  await bootUi(page, "cancel-conflict");
  await page
    .getByTestId("chat-composer")
    .locator("textarea")
    .fill("cancel with version conflict");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByRole("button", { name: "Stop" })).toBeVisible();
  await page.getByRole("button", { name: "Stop" }).click();
  await expect(
    page
      .locator('[role="alert"]')
      .filter({ hasText: "Run 状态已变化，已刷新当前状态。" }),
  ).toBeVisible();

  const state = diagnosticsByPage.get(page)!;
  expect(state.runPosts).toHaveLength(1);
  expect(state.cancelPosts).toHaveLength(1);
  expect(state.runs.get("run-mock-1")?.state_version).toBeGreaterThan(1);
});

test("refresh restores a pending Run from server state without posting it again", async ({
  page,
}) => {
  await bootUi(page, "pending-delta");
  const input = page.getByTestId("chat-composer").locator("textarea");
  await input.fill("restore this run");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByRole("button", { name: "Stop" })).toBeVisible();
  await expect
    .poll(() => diagnosticsByPage.get(page)!.eventsRequests)
    .toBeGreaterThan(0);
  await page.reload();
  await expect(page.getByText("A resumed safe delta.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Stop" })).toBeVisible();
  expect(diagnosticsByPage.get(page)!.runPosts).toHaveLength(1);
});

test("failed Run explains the safe reason once and offers a retry inside the message", async ({
  page,
}) => {
  await bootUi(page, "failed");
  await page
    .getByTestId("chat-composer")
    .locator("textarea")
    .fill("fail safely");
  await page.getByRole("button", { name: "Send" }).click();

  const reason = "API Key 无效或已被服务商拒绝";
  const notice = page.getByRole("status").filter({ hasText: reason });
  await expect(notice).toHaveCount(1);
  await expect(notice).toBeVisible();
  // The old full-width red banner used to duplicate the same text.
  await expect(page.getByRole("alert").filter({ hasText: reason })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "重新尝试" })).toBeVisible();
  const rendered = await page.locator("body").innerText();
  expect(rendered.split(reason)).toHaveLength(2);
  expect(rendered).not.toContain("provider stack trace");
});

test("only transcript text is shown for successful output", async ({
  page,
}) => {
  await bootUi(page, "succeeded");
  await page
    .getByTestId("chat-composer")
    .locator("textarea")
    .fill("show safe output");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByText("A safe synthetic answer.")).toBeVisible();
  const rendered = await page.locator("body").innerText();
  expect(rendered).not.toContain("REASONING_CANARY");
  expect(rendered).not.toContain("SECRET_CANARY");
  expect(diagnosticsByPage.get(page)!.runPosts).toHaveLength(1);
});

test("unknown POST outcome is not resubmitted", async ({ page }) => {
  await bootUi(page, "unknown");
  await page
    .getByTestId("chat-composer")
    .locator("textarea")
    .fill("unknown result");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(
    page.locator('[role="alert"]').filter({ hasText: "不会重复提交" }),
  ).toBeVisible();
  expect(diagnosticsByPage.get(page)!.runPosts).toHaveLength(1);
});

test("model management opens from the account menu inside the settings shell", async ({ page }) => {
  test.skip((page.viewportSize()?.width ?? 0) < 1024, "Desktop account menu");
  await bootUi(page);
  await page.getByRole("button", { name: /Owner.*账户与设置/ }).click();
  await page.getByText("模型管理", { exact: true }).click();

  // 旧设置弹窗中的 API Key 管理已迁移到独立的模型管理页。
  await expect(page).toHaveURL(/\/console\/models$/);
  await expect(page.getByTestId("settings-back-to-chat")).toBeVisible();
  await expect(page.getByRole("heading", { name: "模型管理" })).toBeVisible();

  await page.getByTestId("settings-back-to-chat").click();
  await expect(page).toHaveURL(/\/$/);
  await expect(page.getByTestId("chat-composer")).toBeVisible();
});

test("local login falls back to setup when the backend has no local owner", async ({ page }) => {
  test.skip((page.viewportSize()?.width ?? 0) < 1024, "Desktop account menu");
  await bootUi(page, "pending", true);
  await page.route("**/api/v2/auth/sessions/local", (route) =>
    json(route, { error: { code: "local_owner_not_initialized" } }, 404),
  );
  await page.route("**/api/v2/auth/setup", (route) =>
    json(route, { error: { code: "authentication_required" } }, 401),
  );
  await page.getByRole("button", { name: "登录", exact: true }).first().click();
  const dialog = page.locator('[role="dialog"][aria-modal="true"]');
  await expect(dialog.getByRole("heading", { name: "欢迎回来" })).toBeVisible();
  await expect(dialog).not.toContainText("HttpOnly Cookie");

  // 登录请求返回「本地账户未初始化」时，弹窗切换到首次设置状态。
  await dialog.getByRole("button", { name: "进入 NekoMeow" }).click();
  await expect(dialog.getByRole("heading", { name: "初始化本地账户" })).toBeVisible();
  await expect(dialog.getByText("尚未初始化本地账户，请先完成初始化。")).toBeVisible();

  // 首次设置需要显示名称（后端契约）与 Setup Secret，并展示密钥校验失败提示。
  const setupButton = dialog.getByRole("button", { name: "初始化账户" });
  await expect(setupButton).toBeDisabled();
  await dialog.getByLabel("显示名称").fill("Synthetic Owner");
  await dialog.getByLabel("Setup Secret").fill("synthetic-invalid-secret");
  await expect(setupButton).toBeEnabled();
  await setupButton.click();
  await expect(dialog.getByText("初始化密钥不正确，请核对应用启动时配置的 Setup Secret。")).toBeVisible();

  // 关闭后弹窗消失，再次打开回到登录状态。
  await dialog.getByRole("button", { name: "关闭" }).click();
  await expect(page.locator('[role="dialog"][aria-modal="true"]')).toBeHidden();
  await page.getByRole("button", { name: "登录", exact: true }).first().click();
  await expect(
    page.locator('[role="dialog"][aria-modal="true"]').getByRole("heading", { name: "欢迎回来" }),
  ).toBeVisible();
});

test("guest login keeps draft and defers account requests until confirmed", async ({ page }) => {
  const personal: string[] = [];
  page.on("request", request => {
    const path = new URL(request.url()).pathname;
    if (path.endsWith("/agent/sessions") || path.endsWith("/web-retrieval/config")) personal.push(path);
  });
  await bootUi(page, "pending", true);
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect(page.getByText("用本机账户开始聊天")).toBeVisible();
  await expect(page.getByText("作品与口碑检索")).toHaveCount(0);
  const input = page.getByLabel("消息内容");
  await input.fill("推荐一部轻松的番");
  await input.press("Enter");
  await page.getByRole("button", { name: "关闭", exact: true }).click();
  await expect(input).toHaveValue("推荐一部轻松的番");
  expect(personal).toEqual([]);
  await page.getByText("用本机账户开始聊天").click();
  await page.getByRole("button", { name: "进入 NekoMeow" }).click();
  await expect(page.getByText("作品与口碑检索")).toBeVisible();
  await expect(input).toHaveValue("推荐一部轻松的番");
  await expect.poll(() => personal.length).toBeGreaterThanOrEqual(2);
  expect(diagnosticsByPage.get(page)!.runPosts).toHaveLength(0);
});
