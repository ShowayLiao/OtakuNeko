import { expect, test, type Locator, type Page, type TestInfo } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { resolve } from "node:path";

/**
 * AI 控制台（个性化与回复风格 + 插件与 MCP）前端验收。
 *
 * 全部数据来自前端本地存储、静态配置，以及本文件用 page.route 模拟的
 * MCP 运行时目录 / 资源目录 / Bangumi 账号绑定接口；本用例在 desktop /
 * tablet / mobile 三个 project 下运行，同时检查交互闭环与响应式布局。
 */

const STYLE_STORAGE_KEY = "otakuneko.style-preferences.v1";
const SCREENSHOT_DIR = resolve(process.cwd(), ".runtime/console-qa");

test.describe.configure({ timeout: 180_000 });

const pageErrors = new WeakMap<Page, string[]>();

test.beforeEach(async ({ page }) => {
  page.setDefaultTimeout(20_000);
  page.setDefaultNavigationTimeout(90_000);
  const errors: string[] = [];
  pageErrors.set(page, errors);
  page.on("pageerror", (error) => errors.push(error.message));
  // Offline browser runs cannot reach third-party font hosts; answer those CSS
  // requests with an empty stylesheet so Next.js does not raise its dev error
  // overlay over otherwise healthy page interactions.
  await page.route("https://registry.npmmirror.com/**", (route) =>
    route.fulfill({ status: 200, contentType: "text/css", body: "" }),
  );
  await mockConsoleSession(page);
  await mockMcpApi(page);
});

test.afterEach(async ({ page }) => {
  expect(pageErrors.get(page) ?? []).toEqual([]);
});

async function openConsole(page: Page, path: string) {
  await page.goto(path);
  await expect(page.getByTestId("settings-back-to-chat")).toBeVisible();
  await expect(page.locator("h1")).not.toHaveCount(0);
  await expectNoHorizontalOverflow(page);
}

async function expectNoHorizontalOverflow(page: Page) {
  const overflow = await page.evaluate(() => ({
    document: document.documentElement.scrollWidth - document.documentElement.clientWidth,
    body: document.body.scrollWidth - window.innerWidth,
  }));
  expect(overflow.document).toBeLessThanOrEqual(2);
  expect(overflow.body).toBeLessThanOrEqual(2);
}

async function shot(page: Page, testInfo: TestInfo, name: string) {
  mkdirSync(SCREENSHOT_DIR, { recursive: true });
  const file = resolve(SCREENSHOT_DIR, `${testInfo.project.name}-${name}.png`);
  await page.screenshot({ path: file });
  await testInfo.attach(name, { path: file, contentType: "image/png" });
}

function consoleNav(page: Page, key: string): Locator {
  return page
    .locator(
      `[data-testid="settings-nav-${key}"]:visible, [data-testid="settings-nav-mobile-${key}"]:visible`,
    )
    .first();
}

async function seedStorage(page: Page, seed: Record<string, unknown>) {
  await page.addInitScript((data) => {
    for (const [key, value] of Object.entries(data)) {
      if (window.localStorage.getItem(key) === null) {
        window.localStorage.setItem(key, JSON.stringify(value));
      }
    }
  }, seed);
}

async function pickAntdOption(page: Page, label: string) {
  const option = page
    .locator(".ant-select-dropdown .ant-select-item-option", { hasText: label })
    .first();
  await option.waitFor({ state: "visible" });
  await option.click();
}

async function expectSwitch(scope: Locator, checked: boolean) {
  const type = await scope.getAttribute("type");
  if (type === "checkbox") {
    await expect(scope).toBeChecked({ checked });
    return;
  }
  const selfRole = await scope.getAttribute("aria-checked");
  if (selfRole !== null) {
    await expect(scope).toHaveAttribute("aria-checked", String(checked));
    return;
  }
  const switchRole = scope
    .locator('[role="switch"], [role="checkbox"]')
    .first();
  if ((await switchRole.count()) > 0) {
    await expect(switchRole).toHaveAttribute("aria-checked", String(checked));
    return;
  }
  const checkbox = scope.locator('input[type="checkbox"]').first();
  await expect(checkbox).toBeChecked({ checked });
}

function customCard(page: Page, name: string): Locator {
  return page.locator('[data-testid^="style-card-"]', { hasText: name }).first();
}

async function expectDialog(page: Page): Promise<Locator> {
  const dialog = page.getByRole("dialog").last();
  await expect(dialog).toBeVisible();
  return dialog;
}

/** antd 会在两个汉字的按钮文案中插入空格（如「删 除」），这里按 DOM 结构取主按钮。 */
async function clickDialogPrimary(dialog: Locator) {
  const primary = dialog
    .locator(".ant-modal-confirm-btns .ant-btn-primary")
    .last();
  if ((await primary.count()) > 0) {
    await primary.click();
    return;
  }
  await dialog.getByRole("button").last().click();
}

async function clickDialogCancel(dialog: Locator) {
  const cancel = dialog
    .locator(".ant-modal-confirm-btns button:not(.ant-btn-primary)")
    .last();
  if ((await cancel.count()) > 0) {
    await cancel.click();
    return;
  }
  await dialog.getByRole("button").first().click();
}


/* ---------- MCP 运行时目录 mock ---------- */

const MCP_DIRECTORY_TOOLS = [
  { name: "media_search", title: "搜索媒体", description: "搜索媒体作品与资料", read_only: true },
  { name: "media_get_detail", title: "媒体详情", description: "读取单部作品的详细信息", read_only: true },
  { name: "media_get_relations", title: "关联作品", description: "读取作品之间的关联", read_only: true },
  { name: "media_get_broadcasts", title: "播出信息", description: "读取播出与发行信息", read_only: true },
  { name: "media_get_staff", title: "制作人员", description: "读取制作人员信息", read_only: true },
  { name: "media_get_characters", title: "角色信息", description: "读取角色与声优信息", read_only: true },
  { name: "library_list", title: "收藏列表", description: "读取个人收藏列表", read_only: true },
  { name: "library_get", title: "收藏详情", description: "读取单条收藏记录", read_only: true },
  { name: "progress_get", title: "观看进度", description: "读取观看或阅读进度", read_only: true },
  { name: "calendar_list", title: "放送日历", description: "读取当季放送日历", read_only: true },
];

const MEDIA_SECTIONS = [
  {
    id: "sources",
    title: "数据源",
    type: "resource_list",
    resource_uri: "otakuneko://media/providers",
  },
  { id: "tools", title: "工具", type: "mcp_tools" },
  { id: "settings", title: "设置", type: "connection_settings" },
];

const BANGUMI_PROVIDER = {
  provider: "bangumi",
  version: "1.0.0",
  enabled: true,
  capabilities: ["public_search", "collection_read"],
  sources: [
    {
      source_id: "bangumi-public",
      label: "公开检索",
      kind: "online_api",
      capabilities: ["search"],
      priority: 1,
      default_ttl_seconds: 300,
    },
  ],
};

const MEDIA_PROVIDERS_RESOURCE = {
  schema_version: 1,
  items: [
    {
      id: "bangumi",
      title: "Bangumi",
      description: "动画资料与个人收藏",
      status: "个人账号未连接",
      href: "/console/integrations/mcp/media/providers/bangumi",
      details: [
        { label: "来源类型", value: "在线 API" },
        { label: "Provider", value: "bangumi" },
      ],
    },
  ],
};

type Json = Record<string, unknown>;

function mediaServer(overrides: Json = {}): Json {
  return {
    server_id: "otakuneko-media",
    origin: "builtin",
    status: "connected",
    name: "Media MCP",
    description: "媒体检索、个人收藏、观看进度",
    version: "0.3.0",
    icon: "/icons/media-mcp.svg",
    tools: MCP_DIRECTORY_TOOLS,
    tool_count: MCP_DIRECTORY_TOOLS.length,
    sections: MEDIA_SECTIONS,
    manifest_invalid: false,
    error_code: null,
    last_success_at: "2026-11-22T10:00:00Z",
    ...overrides,
  };
}

const REGISTERED_TOOLS: Json[] = [
  {
    tool_name: "search_media",
    capability_id: "search-media",
    capability_version: "1.0.0",
    title: "搜索媒体",
    description: "按关键词搜索媒体条目。",
    input_schema: {
      type: "object",
      properties: { query: { type: "string" } },
      required: ["query"],
    },
    read_only_hint: true,
  },
  {
    tool_name: "get_media",
    capability_id: "get-media",
    capability_version: "1.0.0",
    title: "媒体详情",
    description: "读取指定媒体条目的详细信息。",
    input_schema: {
      type: "object",
      properties: { media_id: { type: "string" } },
      required: ["media_id"],
    },
    read_only_hint: true,
  },
];

function registeredServer(overrides: Json = {}): Json {
  return {
    server_id: "mcp-demo",
    display_name: "我的搜索 MCP",
    origin: "user_registered",
    endpoint: "https://example.com/mcp",
    transport: "streamable_http",
    auth_type: "none",
    auth_status: "configured",
    auth_configured: true,
    enabled: true,
    status: "available",
    tool_count: REGISTERED_TOOLS.length,
    tools: REGISTERED_TOOLS,
    last_error_code: null,
    last_checked_at: "2026-11-20T00:00:00Z",
    last_success_at: "2026-11-20T00:00:00Z",
    config_revision: 1,
    discovery_revision: 1,
    created_at: "2026-11-20T00:00:00Z",
    updated_at: "2026-11-20T00:00:00Z",
    ...overrides,
  };
}

function probePayload(): Json {
  return {
    server: {
      display_name: "我的搜索 MCP",
      origin: "user_registered",
      endpoint: "https://example.com/mcp",
      transport: "streamable_http",
      auth_type: "none",
      auth_status: "configured",
      auth_configured: true,
      enabled: true,
      status: "available",
      server_name: "demo-search",
      server_version: "1.0.0",
      protocol_version: "2025-06-18",
    },
    tools: REGISTERED_TOOLS,
    tool_count: REGISTERED_TOOLS.length,
  };
}

function directoryPayload(
  servers: Json[],
  core: Json = {},
  registeredServers: Json[] = [],
): Json {
  return {
    core: {
      available: true,
      business_mcp_configured: true,
      server_id: (servers[0]?.server_id as string | undefined) ?? null,
      ...core,
    },
    servers,
    providers: [BANGUMI_PROVIDER],
    registered_servers: registeredServers,
    dynamic_registration: { available: true },
  };
}

interface McpMockOptions {
  /** 目录响应；传函数可在同一测试内模拟「刷新后目录变化」。 */
  directory?: Json | (() => Json);
  /** 目录接口固定返回该错误码，用于错误 + 重试场景。 */
  directoryFailureStatus?: number;
  /** resource URI → 后端资源目录响应体。 */
  resources?: Record<string, Json>;
  /** resource 接口固定返回该稳定错误码，用于错误文案场景。 */
  resourceFailureCode?: string;
}

/** 拦截 MCP 目录与 Bangumi 账号绑定接口；后注册的 mock 覆盖先注册的。 */
async function mockMcpApi(page: Page, options: McpMockOptions = {}) {
  const resources: Record<string, Json> = options.resources ?? {
    "otakuneko://media/providers": MEDIA_PROVIDERS_RESOURCE,
  };
  const resolveDirectory = (): Json =>
    typeof options.directory === "function"
      ? options.directory()
      : (options.directory ?? directoryPayload([mediaServer()]));
  await page.route("**/api/v2/mcp/servers**", async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname.endsWith("/resources")) {
      const uri = url.searchParams.get("uri") ?? "";
      const resource = resources[uri];
      if (!resource) {
        await route.fulfill({
          status: 404,
          contentType: "application/json",
          body: JSON.stringify({
            error: { code: options.resourceFailureCode ?? "resource_not_declared" },
          }),
        });
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ server_id: "otakuneko-media", uri, resource }),
      });
      return;
    }
    if (options.directoryFailureStatus) {
      await route.fulfill({
        status: options.directoryFailureStatus,
        contentType: "application/json",
        body: JSON.stringify({ error: { code: "internal_error" } }),
      });
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(resolveDirectory()),
    });
  });
  await page.route("**/api/v2/account-bindings**", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify([]),
    }),
  );
}

/** 设置页特性门禁所需的合成已登录态与 data_sources 特性。 */
async function mockConsoleSession(page: Page) {
  const transparentPng = Buffer.from(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=",
    "base64",
  );
  await page.route("https://cdn.jsdelivr.net/**", (route) =>
    route.fulfill({
      status: 200,
      contentType: "image/png",
      body: transparentPng,
    }),
  );
  await page.route("**/api/v2/me", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        user_id: "owner-1",
        tenant_id: "local",
        display_name: "Owner",
        status: "active",
      }),
    }),
  );
  await page.route("**/api/v2/features", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        features: [{ id: "data_sources", version: 1, access: "available" }],
      }),
    }),
  );
  await page.route("**/api/v2/agent/events/snapshot", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        schema_version: "1.0",
        cursor: 0,
        earliest_cursor: 0,
        sessions: [],
        active_runs: [],
      }),
    }),
  );
  await page.route("**/api/v2/library/items**", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ items: [], next_cursor: null, total: 0 }),
    }),
  );
  await page.route(/\/api\/v2\/agent\/events\?after=/, (route) =>
    route.fulfill({
      status: 200,
      contentType: "text/event-stream",
      body: ": idle\n\n",
    }),
  );
}

test("个性化列表：内置风格、空状态、唯一新建入口与工作空间导航", async ({ page }, testInfo) => {
  await openConsole(page, "/console/personalization");

  await expect(page.getByRole("heading", { name: "个性化与回复风格" })).toBeVisible();
  await expect(page.getByText("选择或创建你喜欢的 AI 交流方式")).toBeVisible();
  await expect(page.getByText("预设配置").first()).toBeVisible();

  for (const [id, label] of [
    ["default", "系统默认"],
    ["natural", "自然友好"],
    ["professional", "专业理性"],
    ["direct", "直接高效"],
  ] as const) {
    const card = page.getByTestId(`style-card-${id}`);
    await expect(card).toBeVisible();
    await expect(card).toContainText(label);
  }

  await expect(page.getByTestId("style-new-button")).toBeVisible();
  await expect(page.getByTestId("style-new-button")).toContainText("新建风格");
  await expect(page.getByRole("heading", { name: "我的风格" })).toBeVisible();
  await expect(page.getByTestId("style-count")).toContainText("0 个自定义配置");
  await expect(page.getByTestId("style-empty")).toContainText("暂无自定义风格");

  // 列表页不内联编辑表单，也没有第二处创建入口。
  await expect(page.locator("textarea")).toHaveCount(0);
  await expect(page.getByTestId("style-name-input")).toHaveCount(0);
  await expect(page.getByTestId("style-new-button")).toHaveCount(1);

  // 默认激活内置「系统默认」，内置互斥。
  await expect(page.getByTestId("style-use-default")).toContainText(/已保存/);
  await expect(page.getByTestId("style-use-natural")).toContainText(/使\s*用/);

  // 设置页左侧导航只出现一份（桌面侧栏 / 移动端标签行二选一可见）。
  await expect(page.locator('nav[aria-label="设置导航"]:visible')).toHaveCount(1);
  await expect(consoleNav(page, "styles")).toBeVisible();
  await expect(consoleNav(page, "integrations")).toBeVisible();

  await expectNoHorizontalOverflow(page);
  await shot(page, testInfo, "personalization-list");

  // 工作空间导航可切换模型管理与插件与 MCP。
  await consoleNav(page, "models").click();
  await expect(page.getByRole("heading", { name: "模型管理" })).toBeVisible();
  await expect(page.getByTestId("provider-catalog-openai")).toBeVisible();
  await expect(page.getByTestId("provider-catalog-openai")).toContainText("OpenAI");
  await expect(page.getByText("尚未添加模型服务商，请从下方选择。")).toBeVisible();
  await expect(page.locator("h1")).toHaveCount(1);
  await expectNoHorizontalOverflow(page);
  await shot(page, testInfo, "models-page");

  // 本地搜索过滤服务商目录，点击整卡进入独立配置页，可返回列表。
  const search = page.getByRole("textbox", { name: "搜索服务商" });
  await search.fill("deep");
  await expect(page.getByTestId("provider-catalog-deepseek")).toBeVisible();
  await expect(page.getByTestId("provider-catalog-openai")).toHaveCount(0);
  await page.getByTestId("provider-catalog-deepseek").click();
  await expect(page).toHaveURL(/\/console\/models\/deepseek$/);
  await expect(page.getByRole("heading", { name: "DeepSeek" })).toBeVisible();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(page.locator("h1")).toHaveCount(1);
  await expectNoHorizontalOverflow(page);
  await shot(page, testInfo, "provider-settings-page");
  await page.getByRole("link", { name: /返回模型管理/ }).click();
  await expect(page).toHaveURL(/\/console\/models$/);
  await expect(page.getByRole("heading", { name: "模型管理" })).toBeVisible();

  await consoleNav(page, "integrations").click();
  await expect(page.getByRole("heading", { name: "插件与 MCP" })).toBeVisible();
  await expectNoHorizontalOverflow(page);
});

test("新建风格：独立页面、简单/高级不丢数据、保存不自动激活、刷新持久化、使用互斥", async ({
  page,
}, testInfo) => {
  await openConsole(page, "/console/personalization");
  await expect(page.getByTestId("style-local-only-note")).toContainText("尚未应用于对话");
  await page.getByTestId("style-new-button").click();

  await expect(page).toHaveURL(/\/console\/personalization\/new$/);
  await expect(page.getByRole("heading", { name: "新建风格" })).toBeVisible();
  await expect(page.getByText("自定义 AI 的回复方式与交流习惯")).toBeVisible();
  // 独立页面，不是 Modal/Drawer。
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(page.locator('nav[aria-label="设置导航"]:visible')).toHaveCount(1);

  await page.getByTestId("style-name-input").fill("测试风格A");
  await page.getByTestId("style-desc-input").fill("用于端到端验收的测试风格");

  // 高级模式写入自定义指令 + 完全自定义开关。
  await page.getByTestId("style-tab-advanced").click();
  await page.getByTestId("style-advanced-input").fill("回答时先给出结论，再补充必要说明。");
  await page.getByTestId("style-raw-only").click();
  await expectSwitch(page.getByTestId("style-raw-only"), true);

  // 切回简单模式再切回高级，输入不得丢失。
  await page.getByTestId("style-tab-simple").click();
  await expect(page.getByTestId("style-tone-select")).toBeVisible();
  await expect(page.getByTestId("style-depth-segmented")).toContainText("简洁");
  await page.getByTestId("style-depth-segmented").getByText("深入", { exact: true }).click();
  await page.getByTestId("style-tone-select").click();
  await pickAntdOption(page, "轻松活泼");
  await expectNoHorizontalOverflow(page);
  await shot(page, testInfo, "personalization-editor-simple");

  await page.getByTestId("style-tab-advanced").click();
  await expect(page.getByTestId("style-advanced-input")).toHaveValue(
    "回答时先给出结论，再补充必要说明。",
  );
  await expectNoHorizontalOverflow(page);
  await shot(page, testInfo, "personalization-editor-advanced");

  await page.getByTestId("style-save-button").click();
  await expect(page).toHaveURL(/\/console\/personalization$/);
  await expect(page.getByText("测试风格A")).toBeVisible();
  await expect(page.getByTestId("style-count")).toContainText("1 个自定义配置");
  await expect(page.getByTestId("style-empty")).toHaveCount(0);

  // 保存不等于激活：自定义风格仍是「使用」，系统默认仍是「已保存」。
  await expect(page.getByTestId("style-use-default")).toContainText("已保存");
  const newCard = customCard(page, "测试风格A");
  await expect(newCard).toContainText("用于端到端验收的测试风格");
  await expect(newCard.getByRole("button", { name: /使\s*用/ })).toBeVisible();

  // 刷新后自定义风格与激活状态保持。
  await page.reload();
  await expect(page.getByTestId("style-count")).toContainText("1 个自定义配置");
  await expect(customCard(page, "测试风格A")).toBeVisible();
  await expect(page.getByTestId("style-use-default")).toContainText("已保存");

  // 点击「使用」后选中自定义；再点回系统默认，二者互斥。
  await customCard(page, "测试风格A").getByRole("button", { name: /使\s*用/ }).click();
  await expect(customCard(page, "测试风格A").getByRole("button", { name: "已保存" })).toBeVisible();
  await expect(page.getByTestId("style-use-default")).toContainText(/使\s*用/);
  await expectNoHorizontalOverflow(page);
  await shot(page, testInfo, "personalization-created");

  await page.getByTestId("style-use-default").click();
  await expect(page.getByTestId("style-use-default")).toContainText("已保存");
  await expect(customCard(page, "测试风格A").getByRole("button", { name: /使\s*用/ })).toBeVisible();
});

test("编辑与删除：回填、更新不重复、删除激活项恢复系统默认", async ({ page }, testInfo) => {
  const now = new Date().toISOString();
  await seedStorage(page, {
    [STYLE_STORAGE_KEY]: {
      schemaVersion: 1,
      activeProfileId: "seed-1",
      customProfiles: [
        {
          id: "seed-1",
          name: "种子风格",
          description: "种子描述",
          tone: "professional",
          depth: "deep",
          customInstructions: "种子自定义指令",
          rawOnly: false,
          createdAt: now,
          updatedAt: now,
        },
      ],
    },
  });

  await openConsole(page, "/console/personalization");
  await expect(page.getByTestId("style-count")).toContainText("1 个自定义配置");
  await expect(page.getByTestId("style-card-seed-1")).toBeVisible();
  await expect(page.getByTestId("style-card-seed-1")).toContainText("已保存");

  await page.getByTestId("style-edit-seed-1").click();
  await expect(page).toHaveURL(/\/console\/personalization\/seed-1\/edit$/);
  await expect(page.getByTestId("style-name-input")).toHaveValue("种子风格");
  await expect(page.getByTestId("style-desc-input")).toHaveValue("种子描述");
  await page.getByTestId("style-tab-advanced").click();
  await expect(page.getByTestId("style-advanced-input")).toHaveValue("种子自定义指令");
  await expectNoHorizontalOverflow(page);
  await shot(page, testInfo, "personalization-edit");

  await page.getByTestId("style-name-input").fill("种子风格改");
  await page.getByTestId("style-save-button").click();
  await expect(page).toHaveURL(/\/console\/personalization$/);
  await expect(page.getByText("种子风格改")).toBeVisible();
  await expect(page.getByTestId("style-count")).toContainText("1 个自定义配置");
  await expect(page.getByText("种子风格", { exact: true })).toHaveCount(0);

  // 删除当前激活的自定义风格后回退到系统默认。
  await page.getByTestId("style-edit-seed-1").click();
  await page.getByTestId("style-delete-button").click();
  const dialog = await expectDialog(page);
  await clickDialogPrimary(dialog);
  await expect(page).toHaveURL(/\/console\/personalization$/);
  await expect(page.getByTestId("style-count")).toContainText("0 个自定义配置");
  await expect(page.getByTestId("style-empty")).toContainText("暂无自定义风格");
  await expect(page.getByTestId("style-use-default")).toContainText("已保存");
});

test("取消与未保存保护：新建不落库、取消编辑不覆盖", async ({ page }) => {
  await openConsole(page, "/console/personalization/new");
  await page.getByTestId("style-name-input").fill("不保存的风格");
  await page.getByTestId("style-cancel-button").click();
  const dialog = await expectDialog(page);
  await expect(dialog).toContainText(/未保存|放弃|离开/);
  await clickDialogCancel(dialog);
  await expect(page).toHaveURL(/\/console\/personalization\/new$/);

  await page.getByTestId("style-cancel-button").click();
  const discardDialog = await expectDialog(page);
  await clickDialogPrimary(discardDialog);
  await expect(page).toHaveURL(/\/console\/personalization$/);
  await expect(page.getByTestId("style-count")).toContainText("0 个自定义配置");
  await expect(page.getByTestId("style-empty")).toContainText("暂无自定义风格");
});

test("插件与 MCP 列表：目录驱动内置卡片、第三方空状态与诊断区", async ({ page }, testInfo) => {
  await mockMcpApi(page, {
    directory: directoryPayload([
      mediaServer(),
      {
        server_id: "otakuneko-archive",
        origin: "third_party",
        status: "error",
        name: null,
        description: "归档服务",
        version: null,
        icon: null,
        tools: null,
        tool_count: null,
        sections: null,
        manifest_invalid: false,
        error_code: "handshake_failed",
        last_success_at: null,
      },
    ]),
  });
  await openConsole(page, "/console/integrations");
  await expect(page.getByRole("heading", { name: "插件与 MCP" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "插件与 MCP" })).toHaveCount(1);
  await expect(page.getByText("管理 Agent 的外部能力与工具权限")).toBeVisible();
  await expect(page.getByTestId("integrations-add-button")).toContainText("添加 MCP");

  const media = page.getByTestId("mcp-media-card");
  await expect(media).toContainText("Media MCP");
  await expect(media).toContainText("媒体检索、个人收藏、观看进度");
  await expect(media).toContainText("内置服务");
  await expect(media).toContainText("10 个工具");
  await expect(page.getByTestId("mcp-server-status-otakuneko-media")).toContainText("已连接");
  await expect(page.getByTestId("registered-servers-empty")).toContainText(
    "还没有添加 MCP 服务。",
  );

  // 非 connected 的服务不进入可用卡片区，而是保留在同一页面的诊断区。
  await expect(page.getByTestId("mcp-server-card-otakuneko-archive")).toHaveCount(0);
  const diagnostic = page.getByTestId("mcp-server-diagnostic-otakuneko-archive");
  await expect(diagnostic).toContainText("otakuneko-archive");
  await expect(diagnostic).toContainText("第三方服务");
  await expect(diagnostic).toContainText("连接异常");
  await expect(diagnostic).toContainText("handshake_failed");
  await expect(
    page.getByTestId("diagnostic-otakuneko-archive-status"),
  ).toContainText("连接异常");

  await expectNoHorizontalOverflow(page);
  await shot(page, testInfo, "integrations-list");

  await media.getByTestId("mcp-media-manage-button").click();
  await expect(page).toHaveURL(/\/console\/integrations\/mcp\/media$/);
  await expect(page.getByRole("heading", { name: "Media MCP" })).toBeVisible();
  await expect(page.getByTestId("media-tab-sources")).toBeVisible();
  await expect(page.getByTestId("media-tab-tools")).toBeVisible();
  await expect(page.getByTestId("media-tab-settings")).toBeVisible();
});

test("Media MCP 详情：Manifest 数据源、真实工具与连接设置", async ({ page }, testInfo) => {
  await mockMcpApi(page);
  await openConsole(page, "/console/integrations/mcp/media");

  await expect(page.getByRole("heading", { name: "Media MCP" })).toBeVisible();
  await expect(page.getByTestId("mcp-detail-status")).toContainText("已连接");
  await expect(page.getByTestId("mcp-detail-version")).toContainText("0.3.0");

  // 默认页签顺序由 Manifest 决定：数据源 → 工具 → 设置。
  await expect(page.getByTestId("media-tab-sources")).toHaveAttribute(
    "aria-selected",
    "true",
  );
  const bangumi = page.getByTestId("resource-item-bangumi");
  await expect(bangumi).toContainText("Bangumi");
  await expect(bangumi).toContainText("动画资料与个人收藏");
  await expect(bangumi).toContainText("在线 API");
  await expect(page.getByTestId("resource-status-bangumi")).toContainText(
    "个人账号未连接",
  );
  await expect(bangumi).toHaveAttribute(
    "href",
    "/console/integrations/mcp/media/providers/bangumi",
  );
  await expectNoHorizontalOverflow(page);
  await shot(page, testInfo, "mcp-detail-sources");

  // 工具页签来自 MCP 真实工具发现结果（10 个只读工具）。
  await page.getByTestId("media-tab-tools").click();
  await expect(page.getByTestId("mcp-tools-count")).toContainText("10 个工具");
  await expect(page.locator('[data-testid^="tool-row-"]')).toHaveCount(10);
  await expect(page.getByTestId("tool-row-media_search")).toContainText("搜索媒体");
  await expect(
    page.getByTestId("tool-read-only-media_search"),
  ).toContainText("只读");
  await expect(page.getByTestId("tool-search-input")).toHaveCount(0);
  await expectNoHorizontalOverflow(page);
  await shot(page, testInfo, "mcp-detail-tools");

  await page.getByTestId("media-tab-settings").click();
  await expect(page.getByTestId("setting-row-server-id")).toContainText(
    "otakuneko-media",
  );
  await expect(page.getByTestId("setting-row-origin")).toContainText("内置服务");
  await expect(page.getByTestId("setting-row-status")).toContainText("已连接");
  await expect(page.getByTestId("setting-row-transport")).toContainText(
    "streamable-http",
  );
  await expect(page.getByTestId("setting-row-auth")).toContainText(
    "internal_harness",
  );
  await expect(page.getByTestId("setting-row-error-code")).toContainText("—");
  await expectNoHorizontalOverflow(page);
  await shot(page, testInfo, "mcp-detail-settings");
});

async function mockBangumiAccountProvider(page: Page) {
  await page.route("**/api/v2/catalog/providers/bangumi.account", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        id: "bangumi.account",
        source_id: "bangumi.account",
        provider_name: "bangumi",
        name: "Bangumi 账户 API",
        kind: "online_api",
        builtin: true,
        registered: true,
        enabled: false,
        configured: false,
        summary: "个人收藏、观看进度及账户授权访问",
        capabilities: [],
        available_actions: [],
        actions: ["authorize", "authenticate", "disconnect", "test_connection"],
        resource: null,
        job: null,
        configuration_schema: [],
        configuration: {},
        detail_path: "/console/settings/data-sources/bangumi.account",
        revision: 3,
        auth: {
          required: true,
          status: "disconnected",
          methods: ["oauth", "access_token"],
          oauth_available: false,
          oauth_hint: "尚未配置 OAuth 应用",
          binding_id: null,
          identity: null,
          method: null,
          credential_status: "missing",
          credential_expires_at: null,
          last_checked_at: null,
          capabilities: [
            { id: "collection.read", label: "读取个人收藏", state: "pending_authorization", note: null },
            { id: "collection.write", label: "写入个人收藏", state: "not_implemented", note: "尚未实现" },
          ],
        },
      }),
    });
  });
}

test("Bangumi 数据源：兼容入口跳转当前数据源详情并保留独立授权状态", async ({
  page,
}, testInfo) => {
  await mockMcpApi(page);
  await mockBangumiAccountProvider(page);
  await openConsole(page, "/console/integrations/mcp/media/providers/bangumi");

  await expect(page).toHaveURL(/\/console\/settings\/data-sources\/bangumi\.account$/);
  await expect(page.getByRole("heading", { name: "Bangumi 账户 API" })).toBeVisible();
  await expect(page.getByTestId("data-source-account-enabled")).toBeVisible();
  await expect(page.getByText("已停用远程账户读取")).toBeVisible();
  await expect(page.getByTestId("data-source-account-method")).toContainText("OAuth 授权");
  await expect(page.getByTestId("data-source-account-method")).toContainText("Access Token");
  await expect(page.getByTestId("data-source-account-token-input")).toBeVisible();
  await expect(page.getByTestId("data-source-account-disconnected")).toContainText("未连接账户");
  await expect(page.getByTestId("data-source-account-capability-collection.read")).toContainText("待授权");
  await expectNoHorizontalOverflow(page);
  await shot(page, testInfo, "bangumi-disconnected");

  await page.getByTestId("data-source-back-link").click();
  await expect(page).toHaveURL(/\/console\/settings\/data-sources$/);
  await expect(page.getByRole("heading", { name: "数据源" })).toBeVisible();
});

test("Bangumi 数据源：功能快照延迟返回时仍保留 URL 与独立授权状态", async ({
  page,
}) => {
  let releaseFeatures: (() => void) | undefined;
  const featuresPending = new Promise<void>((resolve) => {
    releaseFeatures = resolve;
  });
  await page.route("**/api/v2/features", async (route) => {
    await featuresPending;
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        features: [{ id: "data_sources", version: 1, access: "available" }],
      }),
    });
  });
  await mockMcpApi(page);
  await mockBangumiAccountProvider(page);

  await page.goto("/console/integrations/mcp/media/providers/bangumi");
  await expect(page).toHaveURL(/\/console\/settings\/data-sources\/bangumi\.account$/);
  await expect(page.getByTestId("settings-feature-loading")).toBeVisible();
  releaseFeatures?.();

  await expect(page).toHaveURL(/\/console\/settings\/data-sources\/bangumi\.account$/);
  await expect(page.getByRole("heading", { name: "Bangumi 账户 API" })).toBeVisible();
  await expect(page.getByTestId("data-source-account-enabled")).toBeVisible();
  await expect(page.getByText("已停用远程账户读取")).toBeVisible();
  await expect(page.getByTestId("data-source-account-method")).toContainText("OAuth 授权");
  await expect(page.getByTestId("data-source-account-method")).toContainText("Access Token");
  await expect(page.getByTestId("data-source-account-token-input")).toBeVisible();
  await expect(page.getByTestId("data-source-account-disconnected")).toContainText("未连接账户");
  await expect(
    page.getByTestId("data-source-account-capability-collection.read"),
  ).toContainText("待授权");
  await expectNoHorizontalOverflow(page);
});

test("工具数未知：tools=null 不显示 0，tools=[] 显示 0 个工具", async ({
  page,
}) => {
  await mockMcpApi(page, {
    directory: directoryPayload([
      mediaServer({ tools: null, tool_count: null, status: "connected" }),
    ]),
  });
  await openConsole(page, "/console/integrations");
  const card = page.getByTestId("mcp-media-card");
  await expect(card).toContainText("工具数未知");
  await expect(card).not.toContainText("0 个工具");
  await card.getByTestId("mcp-media-manage-button").click();
  await page.getByTestId("media-tab-tools").click();
  await expect(page.getByTestId("mcp-tools-unknown")).toContainText(
    "工具列表未知",
  );
  await expect(page.getByTestId("mcp-tools-count")).toHaveCount(0);
  await expect(page.getByTestId("mcp-tools-empty")).toHaveCount(0);

  // 真实空工具列表（0）与未知（null）必须区分展示。
  await mockMcpApi(page, {
    directory: directoryPayload([mediaServer({ tools: [], tool_count: 0 })]),
  });
  await openConsole(page, "/console/integrations");
  const emptyCard = page.getByTestId("mcp-media-card");
  await expect(emptyCard).toContainText("0 个工具");
  await expect(emptyCard).not.toContainText("工具数未知");
  await emptyCard.getByTestId("mcp-media-manage-button").click();
  await page.getByTestId("media-tab-tools").click();
  await expect(page.getByTestId("mcp-tools-empty")).toContainText("0 个工具");
});

test("Manifest 无效：回退默认页签且工具仍正常显示", async ({ page }) => {
  await mockMcpApi(page, {
    directory: directoryPayload([
      mediaServer({
        manifest_invalid: true,
        sections: [{ id: "broken", title: "坏页面", type: "unknown_type" }],
      }),
    ]),
  });
  await openConsole(page, "/console/integrations/mcp/media");

  await expect(page.getByTestId("mcp-manifest-invalid-notice")).toContainText(
    "页面扩展无效，已回退通用页面",
  );
  await expect(page.getByTestId("media-tab-sources")).toHaveCount(0);
  await expect(page.getByTestId("media-tab-tools")).toBeVisible();
  await expect(page.getByTestId("media-tab-settings")).toBeVisible();
  await page.getByTestId("media-tab-tools").click();
  await expect(page.getByTestId("mcp-tools-count")).toContainText("10 个工具");
  await expect(page.getByTestId("tool-row-media_search")).toBeVisible();
});

test("无 Manifest：默认「工具 + 设置」页签", async ({ page }) => {
  await mockMcpApi(page, {
    directory: directoryPayload([mediaServer({ sections: null })]),
  });
  await openConsole(page, "/console/integrations/mcp/media");

  await expect(page.getByTestId("media-tab-sources")).toHaveCount(0);
  await expect(page.getByTestId("media-tab-tools")).toBeVisible();
  await expect(page.getByTestId("media-tab-settings")).toBeVisible();
  await expect(page.getByTestId("mcp-tools-count")).toContainText("10 个工具");
});

test("目录接口失败：错误提示、重试后恢复且不渲染虚假卡片", async ({ page }) => {
  await mockMcpApi(page, { directoryFailureStatus: 500 });
  await openConsole(page, "/console/integrations");

  await expect(page.getByTestId("mcp-directory-error")).toBeVisible();
  await expect(page.getByTestId("mcp-media-card")).toHaveCount(0);
  await expect(page.getByTestId("mcp-no-servers")).toHaveCount(0);
  await expect(page.getByTestId("mcp-server-diagnostic-otakuneko-media")).toHaveCount(0);

  // 恢复后重试：重新拉取目录并渲染真实卡片。
  await mockMcpApi(page);
  await page.getByTestId("mcp-directory-retry").click();
  await expect(page.getByTestId("mcp-directory-error")).toHaveCount(0);
  await expect(page.getByTestId("mcp-media-card")).toContainText("Media MCP");
});

test("Core 未配置或目录为空：明确说明且不出现任何 Media MCP 卡片", async ({
  page,
}) => {
  await mockMcpApi(page, {
    directory: directoryPayload([], {
      available: false,
      business_mcp_configured: false,
      server_id: null,
    }),
  });
  await openConsole(page, "/console/integrations");
  await expect(page.getByTestId("mcp-core-unavailable")).toContainText(
    "后端未安装内置 MCP",
  );
  await expect(page.getByTestId("mcp-media-card")).toHaveCount(0);
  await expect(page.getByTestId("mcp-no-servers")).toHaveCount(0);

  // 已注册但目录为空：不渲染任何默认卡片。
  await mockMcpApi(page, { directory: directoryPayload([]) });
  await openConsole(page, "/console/integrations");
  await expect(page.getByTestId("mcp-media-card")).toHaveCount(0);
  await expect(page.getByTestId("mcp-no-servers")).toContainText(
    "尚未注册可用的服务",
  );
});

test("第三方 MCP：目录驱动卡片并生成通用详情页", async ({ page }) => {
  const thirdParty = {
    server_id: "team-catalog",
    origin: "third_party",
    status: "connected",
    name: "Team Catalog",
    description: "团队目录 MCP",
    version: "1.2.0",
    icon: null,
    tools: [MCP_DIRECTORY_TOOLS[0]],
    tool_count: 1,
    sections: null,
    manifest_invalid: false,
    error_code: null,
    last_success_at: "2026-11-22T10:00:00Z",
  };
  await mockMcpApi(page, {
    directory: directoryPayload([thirdParty], {
      business_mcp_configured: false,
      server_id: null,
    }),
  });
  await openConsole(page, "/console/integrations");

  const card = page.getByTestId("mcp-server-card-team-catalog");
  await expect(card).toContainText("Team Catalog");
  await expect(page.getByTestId("mcp-core-unavailable")).toContainText(
    "后端尚未配置内置 Media MCP",
  );

  await card.click();
  await expect(page).toHaveURL(
    /\/console\/integrations\/mcp\/server\/team-catalog$/,
  );
  await expect(page.getByTestId("mcp-detail-version")).toContainText("1.2.0");
  await expect(page.getByTestId("media-tab-tools")).toBeVisible();
  await expect(page.getByTestId("mcp-tools-count")).toContainText("1 个工具");
});

test("资源目录错误：按后端错误码显示可行动文案", async ({ page }) => {
  await mockMcpApi(page, { resources: {} });
  await openConsole(page, "/console/integrations/mcp/media");
  await expect(page.getByTestId("mcp-resource-error")).toContainText(
    "该服务未声明这个数据源。",
  );
  await expect(page.getByTestId("mcp-resource-retry")).toBeVisible();

  // 上游不可用：给出可重试的通用提示，而不是「未声明」。
  await mockMcpApi(page, {
    resources: {},
    resourceFailureCode: "upstream_unavailable",
  });
  await openConsole(page, "/console/integrations/mcp/media");
  await expect(page.getByTestId("mcp-resource-error")).toContainText(
    "服务暂时不可用，请稍后重试。",
  );
});

test("回到页面时刷新详情：工具变化同步、断线后不再展示历史工具", async ({
  page,
}) => {
  let toolCount = 10;
  let disconnected = false;
  await mockMcpApi(page, {
    directory: () =>
      directoryPayload([
        disconnected
          ? mediaServer({
              status: "disconnected",
              tools: null,
              tool_count: null,
              error_code: "upstream_unavailable",
            })
          : mediaServer({
              tools: MCP_DIRECTORY_TOOLS.slice(0, toolCount),
              tool_count: toolCount,
            }),
      ]),
  });
  await openConsole(page, "/console/integrations/mcp/media");
  await page.getByTestId("media-tab-tools").click();
  await expect(page.getByTestId("mcp-tools-count")).toContainText("10 个工具");
  await expect(page.getByTestId("tool-row-media_search")).toBeVisible();

  // 目录变化：回到页面（focus）时静默刷新并同步工具列表。
  toolCount = 8;
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect(page.getByTestId("mcp-tools-count")).toContainText("8 个工具");
  await expect(page.getByTestId("tool-row-media_search")).toBeVisible();
  await expect(page.getByTestId("tool-row-progress_get")).toHaveCount(0);

  // 运行中断线：刷新后状态更新，历史工具不再标注为可用。
  disconnected = true;
  await page.waitForTimeout(2200);
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect(page.getByTestId("mcp-detail-status")).toContainText("未连接");
  await expect(page.getByTestId("mcp-tools-unknown")).toBeVisible();
  await expect(page.getByTestId("mcp-tools-count")).toHaveCount(0);
});

test("列表页手动刷新：目录变化同步到卡片", async ({ page }) => {
  let toolCount = 10;
  await mockMcpApi(page, {
    directory: () =>
      directoryPayload([
        mediaServer({
          tools: MCP_DIRECTORY_TOOLS.slice(0, toolCount),
          tool_count: toolCount,
        }),
      ]),
  });
  await openConsole(page, "/console/integrations");
  await expect(page.getByTestId("mcp-media-card")).toContainText("10 个工具");

  toolCount = 8;
  await page.getByTestId("mcp-directory-refresh").click();
  await expect(page.getByTestId("mcp-media-card")).toContainText("8 个工具");
});

test("第三方 MCP：测试连接、注册、编辑与删除", async ({ page }, testInfo) => {
  let registeredServers: Json[] = [];
  await mockMcpApi(page, {
    directory: () => directoryPayload([mediaServer()], {}, registeredServers),
  });

  // 后注册的 mock 覆盖 mockMcpApi 的目录路由（Playwright 后注册的优先）。
  await page.route("**/api/v2/mcp/servers/probe", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(probePayload()),
    }),
  );
  await page.route("**/api/v2/mcp/servers/mcp-demo", async (route) => {
    const method = route.request().method();
    if (method === "PATCH") {
      const patch = JSON.parse(
        route.request().postData() ?? "{}",
      ) as { display_name?: string };
      const updated = registeredServer({
        display_name: patch.display_name ?? "我的搜索 MCP",
        config_revision: 2,
      });
      registeredServers = [updated];
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(updated),
      });
      return;
    }
    if (method === "DELETE") {
      registeredServers = [];
      await route.fulfill({ status: 204, body: "" });
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(registeredServers[0] ?? registeredServer()),
    });
  });
  await page.route("**/api/v2/mcp/servers", async (route) => {
    if (route.request().method() !== "POST") {
      await route.fallback();
      return;
    }
    const created = registeredServer();
    registeredServers = [created];
    await route.fulfill({
      status: 201,
      contentType: "application/json",
      body: JSON.stringify(created),
    });
  });

  await openConsole(page, "/console/integrations");
  await expect(page.getByTestId("integrations-add-button")).toBeEnabled();
  await expect(page.getByTestId("registered-servers-empty")).toContainText(
    "还没有添加 MCP 服务。",
  );

  await page.getByTestId("integrations-add-button").click();
  await expect(page).toHaveURL(/\/console\/integrations\/add$/);
  await expect(
    page.getByRole("heading", { name: "添加 MCP Server" }),
  ).toBeVisible();

  // 前端校验失败时不发请求，停在添加页并显示字段错误。
  await page.getByTestId("add-mcp-url-input").fill("not a url");
  await page.getByTestId("add-mcp-probe-button").click();
  await expect(page.getByTestId("add-mcp-url-error")).toContainText(
    "请输入有效的服务器地址",
  );
  await expect(page).toHaveURL(/\/console\/integrations\/add$/);

  await page.getByTestId("add-mcp-name-input").fill("我的搜索 MCP");
  await page.getByTestId("add-mcp-url-input").fill("https://example.com/mcp");
  await page.getByTestId("add-mcp-probe-button").click();

  const probe = page.getByTestId("add-mcp-probe-result");
  await expect(probe).toBeVisible();
  await expect(probe).toContainText("尚未保存，确认后才会添加");
  await expect(probe).toContainText("连接成功");
  await expect(probe).toContainText("2 个工具");
  await expect(probe).toContainText("部分工具");
  await expectNoHorizontalOverflow(page);
  await shot(page, testInfo, "integrations-add-probe");

  await page.getByTestId("add-mcp-confirm-button").click();
  await expect(page).toHaveURL(/\/console\/integrations$/);

  const card = page.getByTestId("registered-server-card-mcp-demo");
  await expect(card).toContainText("我的搜索 MCP");
  await expect(card).toContainText("用户添加");
  await expect(card).toContainText("https://example.com/mcp");
  await expect(
    page.getByTestId("registered-server-status-mcp-demo"),
  ).toContainText("可用");
  await expect(page.getByTestId("registered-servers-empty")).toHaveCount(0);
  await expectNoHorizontalOverflow(page);
  await shot(page, testInfo, "integrations-registered");

  // 卡片「编辑」带 ?edit=1 打开详情表单；保存后留在详情页，返回列表可见新名称。
  await card.getByTestId("registered-server-edit-mcp-demo").click();
  await expect(page).toHaveURL(
    /\/console\/integrations\/mcp\/mcp-demo\?edit=1$/,
  );
  await expect(page.getByTestId("external-name-input")).toHaveValue(
    "我的搜索 MCP",
  );
  await page.getByTestId("external-name-input").fill("我的搜索 MCP v2");
  await page.getByTestId("external-save-button").click();
  await expect(page.getByTestId("external-name-input")).toHaveCount(0);
  await page.getByTestId("external-back-link").click();
  await expect(page).toHaveURL(/\/console\/integrations$/);
  await expect(card).toContainText("我的搜索 MCP v2");

  // 删除走确认弹窗，删除后回到空状态。
  await card.getByTestId("registered-server-delete-mcp-demo").click();
  const dialog = await expectDialog(page);
  await expect(dialog).toContainText("删除「我的搜索 MCP v2」？");
  await clickDialogPrimary(dialog);
  await expect(page.getByTestId("registered-server-card-mcp-demo")).toHaveCount(0);
  await expect(page.getByTestId("registered-servers-empty")).toContainText(
    "还没有添加 MCP 服务。",
  );
  await expectNoHorizontalOverflow(page);
  await shot(page, testInfo, "integrations-registered-empty");
});

test("自定义设置：默认外观页、分组导航、未实现项禁用与返回对话", async ({ page }, testInfo) => {
  await page.goto("/console");
  await expect(page).toHaveURL(/\/console\/appearance$/);
  await expect(page.getByTestId("settings-back-to-chat")).toBeVisible();
  await expect(page.getByText("自定义设置")).toBeVisible();

  // 默认进入外观设置，沿用现有显示模式与主题色配置。
  await expect(page.getByRole("heading", { name: "外观" })).toBeVisible();
  await expect(page.getByText("调整 OtakuNeko 的显示方式和主题颜色。")).toBeVisible();
  await expect(page.getByRole("radio", { name: "跟随系统" })).toBeVisible();
  await expect(page.getByRole("radio", { name: "浅色" })).toBeVisible();
  await expect(page.getByRole("radio", { name: "深色" })).toBeVisible();

  // 固定分组与顺序。
  const visibleNav = page.locator('nav[aria-label="设置导航"]:visible');
  await expect(visibleNav.getByText("通用设置")).toBeVisible();
  await expect(visibleNav.getByText("AI 与个性化")).toBeVisible();

  // 未实现项可见但不可交互。
  const skills = page
    .locator(
      '[data-testid="settings-nav-skills"]:visible, [data-testid="settings-nav-mobile-skills"]:visible',
    )
    .first();
  await expect(skills).toHaveAttribute("aria-disabled", "true");
  await expect(skills).toHaveAttribute("title", "暂未开放");
  await expect(skills).not.toHaveAttribute("href", /.*/);

  await expectNoHorizontalOverflow(page);
  await shot(page, testInfo, "settings-appearance");

  // 已实现页面可正常切换。
  await consoleNav(page, "memory").click();
  await expect(page).toHaveURL(/\/console\/memory$/);
  await expect(page.getByRole("heading", { name: "记忆与个性化" })).toBeVisible();

  await consoleNav(page, "data-sources").click();
  await expect(page).toHaveURL(/\/console\/settings\/data-sources$/);
  await expect(page.getByRole("heading", { name: "数据源" })).toBeVisible();

  await page.getByTestId("settings-back-to-chat").click();
  await expect(page).toHaveURL(/\/$/);
  await expect(page.getByTestId("composer-input")).toBeVisible();
});
