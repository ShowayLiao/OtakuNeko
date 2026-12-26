/**
 * WEB-R1 end-to-end acceptance against deterministic API mocks.
 *
 * The spec runs on the desktop/tablet/mobile projects because it matches
 * `*.mock.spec.ts`. It walks the whole offline journey: settings navigation →
 * synthetic key → save & enable → back to chat → paid web retrieval chip →
 * per-call approval → sources with unresolved citations → pause → remove key.
 *
 * Hard rules enforced by assertions:
 * - the synthetic key never leaks into the DOM, storage or the URL;
 * - no real third-party request leaves the browser (cross-origin requests are
 *   recorded and fulfilled locally);
 * - the page never gains horizontal overflow;
 * - no uncaught page error / console error is produced.
 *
 * Screenshots are written to `<repo>/docs/reports/assets/web-r1/` for the
 * desktop (1440×900) and mobile (390×844) projects.
 */
import { expect, test, type Page, type Route, type TestInfo } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { resolve } from "node:path";

import { seedChatModel } from "./support/seedChatModel";

const SESSION_ID = "session-web-r1";
const RUN_ID = "run-web-r1";
const APPROVAL_ID = "approval-web-r1";
const INVOCATION_ID = "invocation-web-r1";
const TURN_ID = "turn-web-r1";
const SOURCE_VERSION = "rev-web-r1";

/** Synthetic secrets. They must never look like or be usable as real keys. */
const SYNTHETIC_KEY = "your-api-key";
const SYNTHETIC_QUERY = "网页检索验收：合成查询词 2026-12-14";
const SYNTHETIC_ANSWER = [
  "已完成网页检索（合成验收）。以下为服务端投影的来源结果，其中部分来源无法验证。",
  "",
  "![合成追踪像素](https://tracker.example.com/synthetic-pixel.png)",
].join("\n");

/**
 * Existing Lobe UI chrome assets (remote webfonts / KaTeX CSS / avatar) that the
 * app shell requests on every route. They are intercepted by the recorder below
 * and fulfilled locally, so no real outbound traffic happens; they are not part
 * of web retrieval and must not be attributed to it.
 */
const PREEXISTING_UI_ASSET_HOSTS = new Set([
  "registry.npmmirror.com",
  "cdn.jsdelivr.net",
]);

const ANSWER_WITH_SOURCES = [
  {
    entry_id: "entry-user-web-r1",
    run_id: RUN_ID,
    turn_id: TURN_ID,
    attempt_no: 1,
    position: 1,
    role: "user",
    content: SYNTHETIC_QUERY,
    source_version: SOURCE_VERSION,
  },
];

const SOURCE_CITATIONS = [
  {
    schema_version: "web-source-reference-v1",
    source_id: "source-web-r1-1",
    url: "https://example.com/acceptance/verified-source",
    title: "合成验收来源（已验证）",
    read: true,
    available: true,
  },
  {
    schema_version: "web-source-reference-v1",
    source_id: "source-web-r1-2",
    url: "https://example.com/acceptance/unverified-source",
    title: "合成验收来源（未解析）",
    read: false,
    available: false,
  },
];

const SCREENSHOT_DIR = resolve(process.cwd(), "../docs/reports/assets/web-r1");

type ParamKey =
  | "max_calls_per_run"
  | "max_fetch_urls_per_run"
  | "default_search_results"
  | "search_timeout_seconds"
  | "fetch_timeout_seconds"
  | "max_response_bytes";

const PARAM_DEFAULTS: Record<ParamKey, number> = {
  max_calls_per_run: 5,
  max_fetch_urls_per_run: 4,
  default_search_results: 5,
  search_timeout_seconds: 10,
  fetch_timeout_seconds: 20,
  max_response_bytes: 524288,
};

const PARAMETER_LIMITS: Record<ParamKey, { min: number; max: number }> = {
  max_calls_per_run: { min: 1, max: 8 },
  max_fetch_urls_per_run: { min: 1, max: 4 },
  default_search_results: { min: 1, max: 10 },
  search_timeout_seconds: { min: 1, max: 30 },
  fetch_timeout_seconds: { min: 1, max: 30 },
  max_response_bytes: { min: 1024, max: 1048576 },
};

type RetrievalState = "never_configured" | "enabled" | "paused";

interface MockState {
  state: RetrievalState;
  revision: number;
  keyConfigured: boolean;
  params: Record<ParamKey, number>;
  stateVersion: number;
  runStatus: "running" | "waiting_approval" | "succeeded";
  transcript: Array<Record<string, unknown>>;
  patchBodies: Array<Record<string, unknown>>;
  patchIdempotencyKeys: string[];
  runPosts: Array<Record<string, unknown>>;
  approvalPosts: Array<Record<string, unknown>>;
  resumePosts: number;
  unexpectedApiRequests: string[];
  thirdPartyRequests: string[];
  pageErrors: string[];
  consoleErrors: string[];
}

const statesByPage = new WeakMap<Page, MockState>();

function newState(): MockState {
  return {
    state: "never_configured",
    revision: 0,
    keyConfigured: false,
    params: { ...PARAM_DEFAULTS },
    stateVersion: 1,
    runStatus: "running",
    transcript: [],
    patchBodies: [],
    patchIdempotencyKeys: [],
    runPosts: [],
    approvalPosts: [],
    resumePosts: 0,
    unexpectedApiRequests: [],
    thirdPartyRequests: [],
    pageErrors: [],
    consoleErrors: [],
  };
}

function buildConfig(state: MockState) {
  const configured = state.state !== "never_configured";
  return {
    schema_version: "2.0",
    deployment: {
      available: state.state === "enabled",
      unavailable_reason:
        state.state === "never_configured"
          ? "web_retrieval_unconfigured"
          : state.state === "paused"
            ? "web_retrieval_paused"
            : null,
      feature_enabled: true,
      owner_managed: true,
      configured,
      key_configured: state.keyConfigured,
      enabled: state.state === "enabled",
      paused: state.state === "paused",
      revision: state.revision === 0 ? null : state.revision,
      updated_at: state.revision === 0 ? null : "2026-12-14T07:00:00Z",
      parameters: { ...state.params },
      parameter_limits: PARAMETER_LIMITS,
      max_calls_per_run: state.params.max_calls_per_run,
      max_fetch_urls_per_run: state.params.max_fetch_urls_per_run,
      max_search_results: state.params.default_search_results,
      last_outcome: null,
      billed_principal: "当前登录账号（合成）",
      estimated_unit_price: "¥0.01/次（合成价，仅用于验收）",
      credential_storage: "encrypted_local",
    },
  };
}

function buildRunStatus(state: MockState) {
  const waiting = state.runStatus === "waiting_approval";
  return {
    schema_version: "1.0",
    run_id: RUN_ID,
    session_id: SESSION_ID,
    status: state.runStatus,
    state_version: state.stateVersion,
    last_durable_sequence: waiting ? 0 : 1,
    pending_approval_ref: waiting ? APPROVAL_ID : null,
    pending_invocation_ref: waiting ? INVOCATION_ID : null,
    ...(state.runStatus === "succeeded"
      ? { final_answer: SYNTHETIC_ANSWER, safe_error_code: null }
      : {}),
  };
}

function buildApprovalDetail(status: string) {
  return {
    approval_id: APPROVAL_ID,
    run_id: RUN_ID,
    invocation_id: INVOCATION_ID,
    capability_id: "web-retrieval",
    capability_version: "1.0",
    action_id: "web.search",
    status,
    requested_at: "2026-12-14T07:00:00Z",
    expires_at: "2030-01-01T00:00:00Z",
    display_arguments: {
      query: SYNTHETIC_QUERY,
      url: "https://example.com/acceptance/target",
      remaining_calls: 2,
    },
    capability_description:
      "调用部署配置的 DeepSeek 联网检索；搜索词与目标网址会发送给 DeepSeek，可能产生费用。",
    available_authorization_scopes: ["once"],
  };
}

async function json(route: Route, body: unknown, status = 200) {
  await route.fulfill({
    status,
    contentType: "application/json",
    headers: { "cache-control": "no-store" },
    body: JSON.stringify(body),
  });
}

async function emptyEventStream(route: Route) {
  await route.fulfill({
    status: 200,
    contentType: "text/event-stream",
    headers: { "cache-control": "no-store" },
    body: "",
  });
}

async function expectNoHorizontalOverflow(page: Page, where: string) {
  const overflow = await page.evaluate(() => {
    const documentElement = document.documentElement;
    const body = document.body;
    return Math.max(
      documentElement.scrollWidth,
      body ? body.scrollWidth : 0,
    ) - documentElement.clientWidth;
  });
  expect(overflow, `${where} 出现横向溢出（${overflow}px）`).toBeLessThanOrEqual(2);
}

async function setTheme(page: Page, theme: "light" | "dark") {
  await page.evaluate((value) => {
    window.localStorage.setItem("theme", value);
  }, theme);
  await page.reload();
}

async function shot(page: Page, testInfo: TestInfo, name: string) {
  mkdirSync(SCREENSHOT_DIR, { recursive: true });
  await page.screenshot({
    path: resolve(SCREENSHOT_DIR, `${name}-${testInfo.project.name}.png`),
    animations: "disabled",
  });
}

function isDesktop(testInfo: TestInfo) {
  return testInfo.project.name === "desktop";
}

/** Any request that does not target the app origin is recorded and faked. */
async function installThirdPartyRecorder(page: Page, state: MockState) {
  // The Next.js dev overlay (<nextjs-portal>) floats above the composer on
  // narrow viewports and intercepts pointer events. Hide it in the test
  // harness; runtime errors are still captured via the pageerror/console
  // listeners, so nothing escapes verification.
  await page.addInitScript(() => {
    const hide = () => {
      if (document.getElementById("e2e-hide-next-dev-overlay")) return;
      const style = document.createElement("style");
      style.id = "e2e-hide-next-dev-overlay";
      style.textContent = "nextjs-portal { display: none !important; }";
      document.head.appendChild(style);
    };
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", hide, { once: true });
    } else {
      hide();
    }
  });

  const appOrigin = new URL(test.info().project.use.baseURL!).origin;
  await page.route(
    (url) => url.origin !== appOrigin,
    async (route) => {
      state.thirdPartyRequests.push(route.request().url());
      await route.fulfill({ status: 204, body: "" });
    },
  );
}

async function installApiMock(page: Page, state: MockState) {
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
    if (method === "GET" && path === "/api/v2/agent/events") {
      await emptyEventStream(route);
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
    if (
      method === "POST" &&
      /\/api\/v2\/agent\/sessions\/[^/]+\/read$/.test(path)
    ) {
      await json(route, {
        schema_version: "1.0",
        session_id: SESSION_ID,
        read_position: 2,
        max_position: 2,
        unread_count: 0,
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
    if (path === "/api/v2/agent/web-retrieval/config") {
      if (method === "GET") {
        await json(route, buildConfig(state));
        return;
      }
      if (method === "PATCH") {
        const body = (request.postDataJSON() ?? {}) as Record<string, unknown>;
        state.patchBodies.push(body);
        state.patchIdempotencyKeys.push(
          request.headers()["idempotency-key"] ?? "",
        );
        // First save has no stored revision yet; later writes must match it.
        const expected = state.revision === 0 ? null : state.revision;
        if ((body.expected_revision ?? null) !== expected) {
          await json(
            route,
            { error: "revision_mismatch", current_revision: expected },
            409,
          );
          return;
        }
        const action = body.action;
        if (action === "remove") {
          state.keyConfigured = false;
          state.state = "never_configured";
        } else if (action === "pause") {
          state.state = "paused";
        } else if (action === "resume") {
          state.state = "enabled";
        } else if (action === "save" || action === "replace_key") {
          const submittedKey = body["api_key"];
          if (typeof submittedKey === "string" && submittedKey.length > 0) {
            state.keyConfigured = true;
          }
          if (action === "save") {
            if (!state.keyConfigured) {
              await json(
                route,
                { error: "web_retrieval_unconfigured" },
                409,
              );
              return;
            }
            state.state = "enabled";
            if (body.parameters && typeof body.parameters === "object") {
              state.params = {
                ...state.params,
                ...(body.parameters as Partial<Record<ParamKey, number>>),
              };
            }
          }
        }
        state.revision += 1;
        await json(route, { ...buildConfig(state), saved: true });
        return;
      }
    }

    if (
      method === "GET" &&
      path === `/api/v2/agent/sessions/${SESSION_ID}/transcript`
    ) {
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
      const body = (request.postDataJSON() ?? {}) as Record<string, unknown>;
      state.runPosts.push(body);
      state.resumePosts = 0;
      state.transcript = ANSWER_WITH_SOURCES.map((entry) => ({ ...entry }));
      const input = body.input as { text?: string } | undefined;
      if (typeof input?.text === "string" && input.text.length > 0) {
        state.transcript[0].content = input.text;
      }
      state.runStatus = "waiting_approval";
      state.stateVersion += 1;
      await json(
        route,
        {
          schema_version: "1.0",
          session_id: SESSION_ID,
          run_id: RUN_ID,
          status: "running",
          state_version: state.stateVersion,
          last_durable_sequence: 0,
        },
        202,
      );
      return;
    }

    const runPath = path.match(
      /\/api\/v2\/agent\/sessions\/([^/]+)\/runs\/([^/]+)(?:\/(events|cancel|resume))?$/,
    );
    if (runPath && method === "GET" && runPath[3] === "events") {
      await emptyEventStream(route);
      return;
    }
    if (runPath && method === "GET" && !runPath[3]) {
      await json(route, buildRunStatus(state));
      return;
    }
    if (runPath && method === "POST" && runPath[3] === "resume") {
      state.resumePosts += 1;
      state.runStatus = "succeeded";
      state.stateVersion += 1;
      await json(route, buildRunStatus(state));
      return;
    }

    const approvalCollection = path.match(
      /\/api\/v2\/agent\/sessions\/([^/]+)\/runs\/([^/]+)\/approvals\/([^/]+)$/,
    );
    if (approvalCollection && method === "GET") {
      await json(route, {
        schema_version: "1.0",
        approval: buildApprovalDetail("pending"),
      });
      return;
    }
    if (approvalCollection && method === "POST") {
      const body = (request.postDataJSON() ?? {}) as Record<string, unknown>;
      state.approvalPosts.push(body);
      state.runStatus = "succeeded";
      state.stateVersion += 1;
      state.transcript.push({
        entry_id: "entry-assistant-web-r1",
        run_id: RUN_ID,
        turn_id: TURN_ID,
        attempt_no: 1,
        position: 2,
        role: "assistant",
        content: SYNTHETIC_ANSWER,
        source_version: SOURCE_VERSION,
        citations: SOURCE_CITATIONS,
        unresolved_citation_count: 2,
      });
      await json(route, {
        schema_version: "1.0",
        status: "approved",
        approval: buildApprovalDetail("approved"),
      });
      return;
    }

    state.unexpectedApiRequests.push(`${method} ${path}`);
    await route.abort();
  });
}

async function bootApp(
  page: Page,
  startPath = "/console/settings/external-links",
): Promise<MockState> {
  const state = newState();
  statesByPage.set(page, state);
  page.on("pageerror", (error) => state.pageErrors.push(error.message));
  page.on("console", (message) => {
    if (message.type() === "error") state.consoleErrors.push(message.text());
  });
  await page.addInitScript((sessionId) => {
    window.sessionStorage.setItem("otakuneko:chat:active-session", sessionId);
  }, SESSION_ID);
  await seedChatModel(page);
  await installThirdPartyRecorder(page, state);
  await installApiMock(page, state);
  await page.goto(startPath);
  if (startPath.startsWith("/console")) {
    await expect(page.getByTestId("settings-back-to-chat")).toBeVisible();
  }
  return state;
}

test.describe("WEB-R1 网页检索设置与聊天链路", () => {
  test.beforeEach(async ({ page }) => {
    page.setDefaultTimeout(20_000);
  });

  test("聊天内未配置时进入真实设置页并可返回聊天", async ({ page }) => {
    const state = await bootApp(page, "/");
    await expect(page.getByTestId("chat-composer")).toBeVisible();

    const chip = page.getByRole("button", { name: "网页检索" });
    await expect(chip).toBeVisible();
    await expect(chip).toHaveAttribute("title", "尚未配置网页检索，点击前往设置");
    await chip.click();

    await page.waitForURL(
      (url) => url.pathname === "/console/settings/web-retrieval",
    );
    await expect(page.getByTestId("web-retrieval-status")).toHaveAttribute(
      "data-state",
      "never_configured",
    );

    // Trusted in-app return link back to the chat (via SettingsShell top bar).
    await page.getByTestId("settings-back-to-chat").click();
    await page.waitForURL((url) => url.pathname === "/");
    await expect(page.getByTestId("chat-composer")).toBeVisible();

    expect(state.unexpectedApiRequests).toEqual([]);
    expect(state.pageErrors).toEqual([]);
  });

  test("离线走完配置、审批、来源、暂停与移除密钥流程", async ({
    page,
  }, testInfo) => {
    const state = await bootApp(page);

    // --- 进入设置（从真实设置导航点击，而不是直接改 URL） ---------------
    const nav = page
      .locator('[data-testid="settings-nav-web-retrieval"]:visible')
      .or(page.locator('[data-testid="settings-nav-mobile-web-retrieval"]:visible'));
    await expect(nav.first()).toBeVisible();
    await nav.first().click();
    await page.waitForURL((url) =>
      url.pathname.startsWith("/console/settings/web-retrieval"),
    );

    const status = page.getByTestId("web-retrieval-status");
    await expect(status).toBeVisible();
    await expect(status).toHaveAttribute("data-state", "never_configured");
    await expect(status).toContainText("未配置");
    await expectNoHorizontalOverflow(page, "未配置首屏");
    await shot(page, testInfo, "settings-never-configured");

    if (isDesktop(testInfo)) {
      await setTheme(page, "dark");
      await expect(page.getByTestId("web-retrieval-status")).toBeVisible();
      await expectNoHorizontalOverflow(page, "未配置首屏（深色）");
      await shot(page, testInfo, "settings-never-configured-dark");
      await setTheme(page, "light");
      await expect(page.getByTestId("web-retrieval-status")).toBeVisible();
    }

    // --- 打开专用密钥管理弹窗，填写合成 Key 并保存启用 -----------------
    await page.getByTestId("web-retrieval-manage-key").click();
    const keyDialog = page.getByTestId("web-retrieval-key-dialog");
    await expect(keyDialog).toBeVisible();
    const keyInput = keyDialog.getByLabel("DeepSeek API Key");
    await expect(keyInput).toBeVisible();
    await expect(keyInput).toHaveAttribute("type", "password");
    await keyInput.fill(SYNTHETIC_KEY);
    await expect(keyInput).toHaveValue(SYNTHETIC_KEY);
    await keyDialog.getByTestId("web-retrieval-key-submit").click();

    await expect(page.getByTestId("web-retrieval-status")).toHaveAttribute(
      "data-state",
      "enabled",
    );
    await expect(page.getByText("已保存并启用").first()).toBeVisible();

    expect(state.patchBodies.length).toBe(1);
    expect(state.patchBodies[0]).toMatchObject({
      expected_revision: null,
      action: "save",
      parameters: PARAM_DEFAULTS,
    });
    expect(state.patchBodies[0]["api_key"]).toBe(SYNTHETIC_KEY);
    expect(state.patchIdempotencyKeys[0]).not.toBe("");
    await expectNoHorizontalOverflow(page, "已启用");
    await shot(page, testInfo, "settings-enabled");

    // The synthetic key is cleared from the form and never persisted.
    const keyLeftInDom = await page.evaluate((secret) => {
      const inputs = Array.from(document.querySelectorAll("input"));
      return inputs.some((input) => input.value.includes(secret));
    }, SYNTHETIC_KEY);
    expect(keyLeftInDom, "保存后仍可在表单中读到合成 Key").toBe(false);
    const storageLeak = await page.evaluate((secret) => {
      const hits: string[] = [];
      for (const area of [window.localStorage, window.sessionStorage]) {
        for (let index = 0; index < area.length; index += 1) {
          const key = area.key(index) ?? "";
          const value = area.getItem(key) ?? "";
          if (key.includes(secret) || value.includes(secret)) hits.push(key);
        }
      }
      return hits;
    }, SYNTHETIC_KEY);
    expect(storageLeak, "合成 Key 出现在 localStorage/sessionStorage").toEqual(
      [],
    );
    expect(JSON.stringify(state.thirdPartyRequests)).not.toContain(
      SYNTHETIC_KEY,
    );

    if (isDesktop(testInfo)) {
      await setTheme(page, "dark");
      await expect(page.getByTestId("web-retrieval-primary")).toBeVisible();
      await expectNoHorizontalOverflow(page, "已启用（深色）");
      await shot(page, testInfo, "settings-enabled-dark");
      await setTheme(page, "light");
      await expect(page.getByTestId("web-retrieval-primary")).toBeVisible();
    }

    // --- 返回聊天，勾选网页检索并发送（设置页已移除重复的返回聊天按钮） ----
    await page.goto("/");
    await page.waitForURL((url) => url.pathname === "/");
    await expect(page.getByTestId("chat-composer")).toBeVisible();
    await expect(page.getByRole("button", { name: "Send" })).toBeEnabled();
    await page.addStyleTag({
      content: "nextjs-portal { display: none !important; }",
    });

    const webRetrievalChip = page.getByRole("button", { name: "网页检索" });
    await expect(webRetrievalChip).toBeEnabled();
    await expect(webRetrievalChip).toHaveAttribute("aria-pressed", "false");
    await webRetrievalChip.click();
    await expect(webRetrievalChip).toHaveAttribute("aria-pressed", "true");

    await page.getByLabel("消息内容").fill(SYNTHETIC_QUERY);
    await page.getByRole("button", { name: "Send" }).click();

    // --- 逐次人工确认 ------------------------------------------------
    const approvalPanel = page.getByTestId("approval-panel");
    await expect(approvalPanel).toBeVisible();
    await expect(approvalPanel).toContainText("允许执行此操作？");
    await expect(
      approvalPanel.getByTestId("web-retrieval-approval"),
    ).toBeVisible();
    await expect(
      approvalPanel.getByTestId("web-retrieval-operation"),
    ).toHaveText("搜索（Search）");
    await expect(approvalPanel).toContainText(SYNTHETIC_QUERY);
    await expect(
      approvalPanel.getByTestId("web-retrieval-quota"),
    ).toContainText("设置上限 5 次");
    // Verifiable remaining-call budget from the server payload is labelled,
    // not leaked as a raw snake_case argument.
    await expect(
      approvalPanel.getByTestId("web-retrieval-remaining"),
    ).toContainText("2 次");
    await expect(approvalPanel).not.toContainText("remaining_calls");
    await expect(approvalPanel).not.toContainText(SYNTHETIC_KEY);
    await expectNoHorizontalOverflow(page, "聊天审批");

    expect(state.runPosts.length).toBe(1);
    expect(
      (state.runPosts[0] as { web_retrieval?: unknown }).web_retrieval,
    ).toEqual({ enabled: true });
    await shot(page, testInfo, "chat-web-retrieval-approval");

    await page.getByRole("button", { name: "允许本次操作" }).click();
    await expect(approvalPanel).toBeHidden();

    // --- 来源结果 + 未解析引用提示 ------------------------------------
    const sources = page.getByTestId("message-sources");
    await expect(sources).toBeVisible();
    await expect(sources.getByTestId("message-source")).toHaveCount(2);
    await expect(
      page.getByTestId("message-sources-unresolved"),
    ).toContainText("2 条来源无法验证");
    // 不可用的来源不得渲染为可点击链接。
    await expect(sources.locator('a[href*="unverified-source"]')).toHaveCount(0);
    await expect(
      sources.locator('a[href*="verified-source"]'),
    ).toHaveCount(1);
    await expectNoHorizontalOverflow(page, "来源结果");
    await shot(page, testInfo, "chat-web-retrieval-sources");

    if (isDesktop(testInfo)) {
      // Reload with a dark theme: the restore path must re-read the server
      // projection and still show the verified sources without any real fetch.
      await setTheme(page, "dark");
      await expect(page.getByTestId("message-sources")).toBeVisible();
      await expectNoHorizontalOverflow(page, "来源结果（深色）");
      await shot(page, testInfo, "chat-web-retrieval-sources-dark");
      await setTheme(page, "light");
      await expect(page.getByTestId("message-sources")).toBeVisible();
    }

    // --- 暂停与移除密钥 ----------------------------------------------
    await page.goto("/console/settings/web-retrieval");
    await expect(page.getByTestId("web-retrieval-status")).toHaveAttribute(
      "data-state",
      "enabled",
    );
    await page.getByRole("button", { name: "暂停使用" }).click();
    const pauseConfirm = page.locator(".ant-popconfirm");
    await expect(pauseConfirm).toBeVisible();
    await pauseConfirm.getByRole("button", { name: "暂停使用" }).click();
    await expect(page.getByTestId("web-retrieval-status")).toHaveAttribute(
      "data-state",
      "paused",
    );
    expect(state.patchBodies.at(-1)).toMatchObject({
      expected_revision: 1,
      action: "pause",
    });
    await expectNoHorizontalOverflow(page, "已暂停");
    await shot(page, testInfo, "settings-paused");

    await page.getByTestId("web-retrieval-manage-key").click();
    const removeDialog = page.getByTestId("web-retrieval-key-dialog");
    await expect(removeDialog).toBeVisible();
    await removeDialog.getByRole("button", { name: "移除密钥" }).click();
    const removeConfirm = page.locator(".ant-popconfirm");
    await expect(removeConfirm).toBeVisible();
    await expect(removeConfirm).toContainText("不可撤销");
    await removeConfirm.getByRole("button", { name: "移除密钥" }).click();
    await expect(page.getByText("密钥已移除").first()).toBeVisible();
    expect(state.patchBodies.at(-1)).toMatchObject({
      expected_revision: 2,
      action: "remove",
    });
    expect(state.patchBodies.at(-1)).not.toHaveProperty("api_key");

    // --- 全局安全与布局断言 ------------------------------------------
    // Every non-app-origin request is intercepted and served locally, so no
    // real outbound traffic ever happens. The only allowed third-party hosts
    // are the pre-existing Lobe UI shell assets (webfonts / avatar), which are
    // unrelated to web retrieval.
    const nonUiThirdParty = state.thirdPartyRequests.filter((raw) => {
      try {
        return !PREEXISTING_UI_ASSET_HOSTS.has(new URL(raw).hostname);
      } catch {
        return true;
      }
    });
    expect(nonUiThirdParty, "出现了非 UI 壳层的真实第三方请求").toEqual([]);
    expect(
      state.thirdPartyRequests.filter(
        (raw) => raw.includes("example.com") || raw.includes("example.org"),
      ),
      "检索来源域或 Markdown 第三方资源被自动加载",
    ).toEqual([]);
    expect(state.unexpectedApiRequests, "存在未 mock 的 API 请求").toEqual([]);
    expect(state.pageErrors, "页面存在未捕获异常").toEqual([]);
    expect(
      state.consoleErrors.filter(
        (text) =>
          !text.includes("Download the React DevTools") &&
          // antd 6 migration deprecations emitted by pre-existing shared
          // components (e.g. static message without <App>, Image rootClassName).
          // They are warnings, not runtime errors; uncaught exceptions are
          // asserted separately via pageerror.
          !/^Warning: \[antd:/.test(text) &&
          !text.includes("Failed to load resource: the server responded with a status of 401"),
      ),
      "控制台存在错误输出",
    ).toEqual([]);
    await expectNoHorizontalOverflow(page, "最终状态");

    const finalLeak = await page.evaluate((secret) => {
      const hits: string[] = [];
      const html = document.documentElement.outerHTML;
      if (html.includes(secret)) hits.push("dom");
      if (window.location.href.includes(secret)) hits.push("url");
      for (const area of [window.localStorage, window.sessionStorage]) {
        for (let index = 0; index < area.length; index += 1) {
          const key = area.key(index) ?? "";
          const value = area.getItem(key) ?? "";
          if (key.includes(secret) || value.includes(secret)) hits.push(key);
        }
      }
      return hits;
    }, SYNTHETIC_KEY);
    expect(finalLeak, "合成 Key 出现在 DOM/URL/存储").toEqual([]);

    // The mock must have observed the per-call approval command.
    expect(state.approvalPosts.length).toBe(1);
    expect(state.approvalPosts[0]).toMatchObject({
      decision: "approve",
      schema_version: "1.0",
    });
  });
});
