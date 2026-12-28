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

  await expect(page.getByRole("heading", { name: "语气与风格" })).toBeVisible();
  await expect(page.getByText("选择或创建你喜欢的 AI 交流方式")).toBeVisible();
  await expect(page.getByText("内置语气风格").first()).toBeVisible();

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
  await expect(page.getByTestId("empty-providers-state")).toContainText("尚未添加个人模型服务商");
  await expect(page.locator("h1")).toHaveCount(1);
  await expectNoHorizontalOverflow(page);
  await shot(page, testInfo, "models-page");

  // 点击「添加服务商」打开两步弹窗：Step 1 搜索并选中服务商后直接在同弹窗内进入 Step 2 配置并保存，不跳转页面。
  await page.getByTestId("add-provider-button").click();
  await expect(page.getByTestId("provider-catalog-openai")).toBeVisible();
  await expect(page.getByTestId("provider-catalog-openai")).toContainText("OpenAI");
  const search = page.getByRole("textbox", { name: "搜索服务商" });
  await search.fill("deep");
  await expect(page.getByTestId("provider-catalog-deepseek")).toBeVisible();
  await expect(page.getByTestId("provider-catalog-openai")).toHaveCount(0);
  await page.getByTestId("provider-catalog-deepseek").click();
  await expect(page).toHaveURL(/\/console\/models$/);
  await expect(page.getByTestId("add-provider-modal-config")).toBeVisible();
  await expect(page.getByTestId("provider-modal-back")).toBeVisible();
  await expect(page.getByTestId("provider-settings-form-deepseek")).toBeVisible();
  await page.getByPlaceholder("输入 API Key").fill("your-api-key");
  await page.getByTestId("provider-save-draft").click();
  await expect(page.getByTestId("add-provider-modal-config")).toHaveCount(0);
  await expect(page.getByTestId("provider-row-deepseek")).toBeVisible();

  // 点击已添加服务商的「管理配置」仍进入独立配置页（无叠窗）。
  await page.getByTestId("provider-row-deepseek").getByRole("button", { name: "管理配置" }).click();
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
  await expect(page.getByTestId("settings-shell-title")).toHaveText("设置");

  // 默认进入外观设置，沿用现有显示模式与主题色配置。
  await expect(page.getByRole("heading", { name: "外观" })).toBeVisible();
  await expect(page.getByText("调整 NekoMeow 的显示方式和主题颜色。")).toBeVisible();
  await expect(page.getByRole("radio", { name: "跟随系统" })).toBeVisible();
  await expect(page.getByRole("radio", { name: "浅色" })).toBeVisible();
  await expect(page.getByRole("radio", { name: "深色" })).toBeVisible();

  // 固定分组与顺序：桌面保留宽侧栏与未实现占位；手机压缩为单行可横滑目的地栏，
  // 隐藏不可用占位和非必要分组标题，避免占据大量可视高度。
  const visibleNav = page.locator('nav[aria-label="设置导航"]:visible');
  const mobileViewport = (page.viewportSize()?.width ?? 0) < 768;
  if (mobileViewport) {
    await expect(visibleNav.getByText("通用设置")).toHaveCount(0);
    await expect(visibleNav.getByText("AI 与个性化")).toHaveCount(0);
    await expect(visibleNav.locator('[aria-disabled="true"]')).toHaveCount(0);
    await expect(visibleNav.locator('[data-testid^="settings-nav-mobile-"]')).toHaveCount(10);
    await expect(visibleNav.getByTestId("settings-nav-mobile-appearance")).toHaveAttribute("aria-current", "page");
    await expectCompactMobileSettingsNav(page, 10);
  } else {
    await expect(visibleNav.getByText("通用设置")).toBeVisible();
    await expect(visibleNav.getByText("AI 与个性化")).toBeVisible();
    await expect(visibleNav.getByText("扩展")).toBeVisible();
    await expect(visibleNav.getByText("数据与服务")).toBeVisible();
    await expect(visibleNav.getByText("账号与隐私")).toBeVisible();

    // 未实现项在桌面同样隐藏，不渲染占位入口。
    await expect(visibleNav.getByTestId("settings-nav-skills")).toHaveCount(0);
    await expect(visibleNav.getByTestId("settings-nav-storage")).toHaveCount(0);
  }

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

/* ---------- Cloud 个人凭据：真实浏览器交互与截图 ---------- */

function builtinPersonalServer(
  serverId: string,
  name: string,
  description: string,
  icon: string,
  sourceId: string,
  sourceName: string,
): Json {
  return mediaServer({
    server_id: serverId,
    name,
    description,
    icon,
    version: "1.0.0",
    agent_enabled: true,
    tools: [],
    tool_count: 0,
    sections: [{ id: "tools", title: "工具", type: "mcp_tools" }],
    source_dependencies: {
      provider_id: sourceId.split(".")[0],
      provider_name: sourceName,
      sources: [
        {
          source_id: sourceId,
          name: sourceName,
          registered: true,
          enabled: true,
          available: true,
          status: "available",
          reason: null,
          capabilities: [],
          detail_path: `/console/settings/data-sources/${sourceId}`,
          version: null,
          freshness_seconds: null,
        },
      ],
      tools: [],
    },
    ...(serverId === "otakuneko-bangumi"
      ? {
          source_dependencies: {
            provider_id: "bangumi",
            provider_name: "Bangumi",
            sources: ["bangumi.public", "bangumi.archive"].map((sourceId) => ({
              source_id: sourceId,
              name: sourceId === "bangumi.public" ? "公开 API" : "Archive",
              registered: true,
              enabled: true,
              available: true,
              status: "available",
              reason: null,
              capabilities: [],
              detail_path: `/console/settings/data-sources/${sourceId}`,
              version: null,
              freshness_seconds: null,
            })),
            tools: [],
          },
        }
      : {}),
  });
}

test("cloud personal TMDB and Bangumi credentials follow full account lifecycle", async ({ page }, testInfo) => {
  const tmdbRejectedToken = "eyJ.synthetic-browser-tmdb-rejected-not-real";
  const tmdbToken1 = "eyJ.synthetic-browser-tmdb-token-one-not-real";
  const tmdbToken2 = "eyJ.synthetic-browser-tmdb-token-two-not-real";
  const tmdbToken3 = "eyJ.synthetic-browser-tmdb-token-three-not-real";
  const bangumiRejectedToken = "synthetic-browser-bangumi-rejected-not-real";
  const bangumiToken1 = "synthetic-browser-bangumi-token-one-not-real";
  const bangumiToken2 = "synthetic-browser-bangumi-token-two-not-real";
  const bangumiToken3 = "synthetic-browser-bangumi-token-three-not-real";
  const syntheticPassword = "SyntheticBrowserOnly1!";
  const checkedAt = "2026-12-24T06:00:00Z";
  const tmdbSecrets = [tmdbRejectedToken, tmdbToken1, tmdbToken2, tmdbToken3];
  const bangumiSecrets = [bangumiRejectedToken, bangumiToken1, bangumiToken2, bangumiToken3];
  const allSecrets = [...tmdbSecrets, ...bangumiSecrets];
  const userA = { user_id: "user-a", tenant_id: "tenant-1", display_name: "Alice A", status: "active" };
  const userB = { user_id: "user-b", tenant_id: "tenant-1", display_name: "Bob B", status: "active" };

  let activeAccount: "a" | "b" | "logged_out" = "a";
  const tmdbState: Record<"a" | "b", { configured: boolean }> = { a: { configured: false }, b: { configured: false } };
  type BangumiState = { connected: boolean; boundToken: string | null; lastTest: Json | null };
  const bangumiState: Record<"a" | "b", BangumiState> = {
    a: { connected: false, boundToken: null, lastTest: null },
    b: { connected: false, boundToken: null, lastTest: null },
  };
  const currentKey = (): "a" | "b" => (activeAccount === "b" ? "b" : "a");
  const recordedTmdbWrites: string[] = [];
  const recordedBangumiHeaders: string[] = [];
  const consoleMessages: string[] = [];
  const apiRequests: Array<{ url: string; path: string; method: string; headers: Record<string, string>; postData: string | null }> = [];

  page.on("console", (message) => consoleMessages.push(message.text()));
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (!url.pathname.startsWith("/api/v2/")) return;
    apiRequests.push({
      url: request.url(),
      path: url.pathname,
      method: request.method(),
      headers: request.headers(),
      postData: request.postData(),
    });
  });

  async function expectNoBrowserSecretPersistence() {
    const persisted = await page.evaluate(() => {
      const dump = (storage: Storage) =>
        Array.from({ length: storage.length }, (_, index) => {
          const key = storage.key(index) ?? "";
          return key + "=" + (storage.getItem(key) ?? "");
        }).join("\n");
      return dump(window.localStorage) + "\n" + dump(window.sessionStorage);
    });
    expect(allSecrets.some((secret) => persisted.includes(secret))).toBe(false);
    expect(allSecrets.some((secret) => consoleMessages.some((message) => message.includes(secret)))).toBe(false);
    expect(allSecrets.some((secret) => page.url().includes(secret))).toBe(false);
    const visibleText = await page.locator("body").innerText();
    expect(allSecrets.some((secret) => visibleText.includes(secret))).toBe(false);
  }

  await page.route("**/api/v2/auth/bootstrap", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        mode: "server_multi_user",
        registration_open: false,
        auth_methods: ["password"],
        password_policy: { min_length: 8, max_bytes: 128 },
        recovery_code_supported: true,
        legal: {
          required: true,
          terms_version: "2026-12-25.v1",
          privacy_version: "2026-12-25.v1",
        },
      }),
    });
  });
  await page.route("**/api/v2/auth/legal", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        mode: "server_multi_user",
        required: true,
        terms_version: "2026-12-25.v1",
        privacy_version: "2026-12-25.v1",
        operator_name: "NekoMeow Test",
        contact_email: null,
        conversation_retention: { status: "disabled", days: 0 },
      }),
    });
  });
  await page.route("**/api/v2/me", async (route) => {
    if (activeAccount === "logged_out") {
      await route.fulfill({ status: 401, contentType: "application/json", body: JSON.stringify({ error: { code: "authentication_required" } }) });
      return;
    }
    await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(activeAccount === "a" ? userA : userB) });
  });
  await page.route("**/api/v2/auth/session", async (route) => {
    if (route.request().method() === "DELETE") {
      activeAccount = "logged_out";
      await route.fulfill({ status: 204, body: "" });
      return;
    }
    await route.fulfill({ status: 404, contentType: "application/json", body: JSON.stringify({ error: { code: "not_found" } }) });
  });
  await page.route("**/api/v2/auth/login", async (route) => {
    const data = JSON.parse(route.request().postData() ?? "{}") as {
      username?: string;
      password?: string;
      legal_accepted?: boolean;
      terms_version?: string;
      privacy_version?: string;
    };
    if (
      data.legal_accepted !== true ||
      data.terms_version !== "2026-12-25.v1" ||
      data.privacy_version !== "2026-12-25.v1"
    ) {
      await route.fulfill({ status: 400, contentType: "application/json", body: JSON.stringify({ error: { code: "legal_consent_required" } }) });
      return;
    }
    if (data.password !== syntheticPassword || (data.username !== "alice" && data.username !== "bob")) {
      await route.fulfill({ status: 401, contentType: "application/json", body: JSON.stringify({ error: { code: "invalid_credentials" } }) });
      return;
    }
    activeAccount = data.username === "alice" ? "a" : "b";
    await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ authenticated: true, user: activeAccount === "a" ? userA : userB }) });
  });
  await page.route("**/api/v2/library/stats", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ total: 0, by_media_type: { anime: 0, book: 0, game: 0, manga: 0, movie: 0, music: 0, other: 0, tv: 0 } }),
    }),
  );
  await page.route("**/api/v2/features", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        features: [{ id: "data_sources", version: 1, access: "forbidden" }],
        deployment_mode: "server_multi_user",
        personal_tmdb: true,
        personal_bangumi: true,
        trial_model: { available: false, paused: false },
        bangumi_sync: { available: true },
        personal_background_learning: { available: false },
        mcp_dynamic_registration: { available: false },
        web_retrieval: { available: false, billing_mode: "user_self_billed" },
        conversation_retention_days: 14,
      }),
    });
  });
  const bangumiServer = builtinPersonalServer(
    "otakuneko-bangumi",
    "Bangumi MCP",
    "Bangumi 平台只读查询、个人收藏同步",
    "/icons/bangumi-mcp.svg",
    "bangumi.public",
    "Bangumi",
  );
  const tmdbServer = builtinPersonalServer(
    "otakuneko-tmdb",
    "TMDB MCP",
    "TMDB 影视检索与作品信息",
    "/icons/tmdb-mcp.svg",
    "tmdb.api",
    "TMDB",
  );
  await page.route("**/api/v2/mcp/servers**", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(
        directoryPayload([mediaServer(), bangumiServer, tmdbServer], {
          tmdb_mcp_configured: true,
          tmdb_server_id: "otakuneko-tmdb",
        }),
      ),
    });
  });
  await page.route("**/api/v2/tmdb/credential", async (route) => {
    if (activeAccount === "logged_out") {
      await route.fulfill({ status: 401, contentType: "application/json", body: JSON.stringify({ error: { code: "authentication_required" } }) });
      return;
    }
    const method = route.request().method();
    const key = currentKey();
    if (method === "PUT") {
      const data = JSON.parse(route.request().postData() ?? "{}") as { token?: unknown };
      const token = typeof data.token === "string" ? data.token : "";
      expect(Object.keys(data).length).toBe(1);
      recordedTmdbWrites.push(token);
      if (token === tmdbRejectedToken) {
        await route.fulfill({ status: 400, contentType: "application/json", body: JSON.stringify({ error: { code: "invalid_arguments" } }) });
        return;
      }
      if (token === tmdbToken1 || token === tmdbToken2 || token === tmdbToken3) {
        tmdbState[key].configured = true;
      }
    } else if (method === "DELETE") {
      tmdbState[key].configured = false;
    }
    await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ configured: tmdbState[key].configured }) });
  });
  const accountView = (state: BangumiState) => {
    const connected = state.connected;
    const renamed = state.boundToken === bangumiToken2;
    const lastTest = state.lastTest ?? { state: "untested", ok: null, error_code: null, message: null, checked_at: null };
    return {
      provider: "bangumi",
      source_id: "bangumi.account",
      source_enabled: true,
      oauth_available: false,
      oauth_hint: "尚未配置 OAuth 应用",
      auth: {
        required: true,
        status: connected ? "connected" : "disconnected",
        methods: ["oauth", "access_token"],
        oauth_available: false,
        oauth_hint: "尚未配置 OAuth 应用",
        binding_id: connected ? "binding-synthetic-browser" : null,
        identity: connected
          ? {
              display_name: renamed ? "Synthetic Alice Renamed" : "Synthetic Alice",
              username: "synthetic_alice",
              avatar_url: null,
              external_account_id: "12345",
            }
          : null,
        method: connected ? "access_token" : null,
        credential_status: connected ? "valid" : "missing",
        credential_expires_at: null,
        // Same projection as provider_management._account_auth_view: always
        // sourced from last_test.checked_at rather than a separate stale field.
        last_checked_at: lastTest.checked_at,
        capabilities: [
          { id: "account.identity.read", label: "读取账户身份", state: connected ? "available" : "pending_authorization", note: null },
          { id: "collection.write", label: "修改收藏及评分", state: "not_implemented", note: "只读同步，不回写远端" },
        ],
      },
      last_test: lastTest,
    };
  };
  await page.route("**/api/v2/bangumi/account**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (activeAccount === "logged_out") {
      await route.fulfill({ status: 401, contentType: "application/json", body: JSON.stringify({ error: { code: "authentication_required" } }) });
      return;
    }
    const state = bangumiState[currentKey()];
    if (request.method() === "POST") {
      if (path.endsWith("/connect")) {
        const header = request.headers()["x-provider-credential"] ?? null;
        recordedBangumiHeaders.push(header ?? "");
        if (header === bangumiRejectedToken) {
          await route.fulfill({ status: 401, contentType: "application/json", body: JSON.stringify({ error: { code: "invalid_credential" } }) });
          return;
        }
        if (header === bangumiToken1 || header === bangumiToken2 || header === bangumiToken3) {
          state.connected = true;
          state.boundToken = header;
          state.lastTest = null;
        }
      } else if (path.endsWith("/test")) {
        state.lastTest = state.connected
          ? { state: "success", ok: true, error_code: null, message: "连接正常", checked_at: checkedAt }
          : { state: "failed", ok: false, error_code: "invalid_credential", message: "尚未绑定 Bangumi 账户", checked_at: checkedAt };
      } else if (path.endsWith("/disconnect")) {
        state.connected = false;
        state.boundToken = null;
        state.lastTest = null;
      }
    }
    await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(accountView(state)) });
  });

  // Start from the real plugin list and verify sidebar exposes 数据与服务 → 数据源 in cloud mode.
  await page.goto("/console/integrations");
  await expect(consoleNav(page, "data-sources")).toBeVisible();
  await expect(page.getByTestId("tmdb-personal-credential")).toHaveCount(0);
  const tmdbCardOnList = page.getByTestId("mcp-server-card-otakuneko-tmdb");
  await expect(tmdbCardOnList).toBeVisible();
  await expect(page.getByTestId("mcp-server-card-otakuneko-bangumi")).toBeVisible();
  await expectNoHorizontalOverflow(page);
  await tmdbCardOnList.getByText("管理", { exact: true }).click();
  await expect.poll(() => new URL(page.url()).pathname).toBe("/console/integrations/mcp/server/otakuneko-tmdb");

  // MCP detail page must contain NO inline credential form — only read-only status and a link to data sources.
  await expect(page.getByTestId("tmdb-personal-credential")).toHaveCount(0);
  await expect(page.getByTestId("mcp-personal-source-state")).toHaveText("未配置");
  await expect(page.getByTestId("mcp-tmdb-attribution")).toHaveText("This product uses the TMDB API but is not endorsed or certified by TMDB.");
  await expect(page.getByTestId("mcp-tmdb-personal-credential-note")).toContainText("按账号加密隔离");
  await expect(page.getByTestId("mcp-source-manage-tmdb.api")).toHaveCount(0);
  await expect(page.getByTestId("mcp-tmdb-token-hint")).toHaveCount(0);
  await expect(page.getByTestId("mcp-agent-toggle-otakuneko-tmdb")).toBeVisible();

  await page.getByTestId("mcp-goto-data-source-config").click();
  await expect.poll(() => new URL(page.url()).pathname).toBe("/console/settings/data-sources/tmdb.personal");
  await expect(page.getByTestId("data-source-back-link")).toContainText("返回 TMDB MCP");

  const tmdbCard = page.getByTestId("tmdb-personal-credential");
  await expect(tmdbCard).toBeVisible();
  await expect(page.getByTestId("tmdb-credential-state")).toHaveText("未配置");
  const tmdbInput = tmdbCard.getByRole("textbox");
  await tmdbInput.fill(tmdbRejectedToken);
  await tmdbCard.getByRole("button", { name: /保.存/ }).click();
  await expect(tmdbCard.getByText("Token 格式无效，请粘贴完整的 API Read Access Token。")).toBeVisible();
  expect((await tmdbInput.inputValue()) === tmdbRejectedToken).toBe(true);
  await expect(page.getByTestId("tmdb-credential-state")).toHaveText("未配置");

  await tmdbInput.fill(tmdbToken1);
  await tmdbCard.getByRole("button", { name: /保.存/ }).click();
  await expect(page.getByTestId("tmdb-credential-state")).toHaveText("已配置");
  await expect(tmdbCard.getByText("凭据已保存，仅当前账号使用。")).toBeVisible();
  expect(await tmdbInput.inputValue()).toBe("");
  await expectNoBrowserSecretPersistence();
  await expectNoHorizontalOverflow(page);
  await resetConsoleScroll(page);
  await shot(page, testInfo, "cloud-tmdb-personal-credential");

  await tmdbInput.fill(tmdbToken2);
  await tmdbCard.getByRole("button", { name: /保.存/ }).click();
  await expect(page.getByTestId("tmdb-credential-state")).toHaveText("已配置");
  expect(await tmdbInput.inputValue()).toBe("");
  expect(recordedTmdbWrites.length === 3).toBe(true);

  // Reload only exposes configuration state, never the saved credential.
  await page.reload();
  await expect(page.getByTestId("data-source-back-link")).toBeVisible();
  await expect(page.getByTestId("tmdb-credential-state")).toHaveText("已配置");
  await expect(tmdbCard.getByRole("textbox")).toHaveValue("");
  await expectNoBrowserSecretPersistence();

  // Return to TMDB MCP detail page, verify read-only status reflects 已配置, then re-enter data source to remove and save again.
  await page.getByTestId("data-source-back-link").click();
  await expect.poll(() => new URL(page.url()).pathname).toBe("/console/integrations/mcp/server/otakuneko-tmdb");
  await expect(page.getByTestId("mcp-personal-source-state")).toHaveText("已配置");
  await expect(page.getByTestId("tmdb-personal-credential")).toHaveCount(0);
  await page.getByTestId("mcp-goto-data-source-config").click();
  await expect.poll(() => new URL(page.url()).pathname).toBe("/console/settings/data-sources/tmdb.personal");
  await expect(page.getByTestId("tmdb-credential-state")).toHaveText("已配置");
  await tmdbCard.getByRole("button", { name: /移.除/ }).click();
  await expect(page.getByTestId("tmdb-credential-state")).toHaveText("未配置");
  await expect(tmdbCard.getByText("凭据已移除。")).toBeVisible();
  await expect(tmdbCard.getByRole("button", { name: /移.除/ })).toHaveCount(0);
  await tmdbCard.getByRole("textbox").fill(tmdbToken3);
  await tmdbCard.getByRole("button", { name: /保.存/ }).click();
  await expect(page.getByTestId("tmdb-credential-state")).toHaveText("已配置");

  // Navigate to data sources list via sidebar and verify cloud mode lists ONLY personal sources.
  await consoleNav(page, "data-sources").click();
  await expect.poll(() => new URL(page.url()).pathname).toBe("/console/settings/data-sources");
  await expect(page.getByTestId("data-source-group-personal")).toBeVisible();
  await expect(page.getByTestId("data-source-status-bangumi.account")).toHaveText("未配置");
  await expect(page.getByTestId("data-source-status-tmdb.personal")).toHaveText("已配置");
  await expect(page.getByTestId("data-source-name-bangumi.public")).toHaveCount(0);
  await expect(page.getByTestId("data-source-name-tmdb.api")).toHaveCount(0);
  await expect(page.getByTestId("data-source-name-bangumi.archive")).toHaveCount(0);

  // Navigate to Bangumi through the plugin list's real “管理” entry, then jump to data sources.
  await consoleNav(page, "integrations").click();
  await expect.poll(() => new URL(page.url()).pathname).toBe("/console/integrations");
  await page.getByTestId("mcp-server-card-otakuneko-bangumi").getByText("管理", { exact: true }).click();
  await expect.poll(() => new URL(page.url()).pathname).toBe("/console/integrations/mcp/server/otakuneko-bangumi");
  await expect(page.getByTestId("personal-bangumi-account")).toHaveCount(0);
  await expect(page.getByTestId("mcp-personal-source-state")).toHaveText("未配置");
  await expect(page.getByTestId("mcp-source-dependency-bangumi.public")).toHaveCount(0);
  await expect(page.getByTestId("mcp-source-manage-bangumi.public")).toHaveCount(0);
  await expect(page.getByTestId("mcp-source-manage-bangumi.archive")).toHaveCount(0);
  await expect(page.getByTestId("mcp-agent-toggle-otakuneko-bangumi")).toBeVisible();

  await page.getByTestId("mcp-goto-data-source-config").click();
  await expect.poll(() => new URL(page.url()).pathname).toBe("/console/settings/data-sources/bangumi.account");
  await expect(page.getByTestId("data-source-back-link")).toContainText("返回 Bangumi MCP");
  const bangumiPanel = page.getByTestId("personal-bangumi-account");
  await expect(bangumiPanel).toBeVisible();
  await expect(page.getByTestId("data-source-account-disconnected")).toHaveText("未连接账户");
  const methodPicker = page.getByTestId("data-source-account-method");
  await methodPicker.getByText("OAuth 授权", { exact: true }).click();
  await expect(page.getByTestId("data-source-account-oauth-start")).toBeDisabled();
  await expect(page.getByTestId("data-source-account-oauth-hint")).toContainText("尚未配置");
  await methodPicker.getByText("Access Token", { exact: true }).click();
  const bangumiInput = page.getByLabel("Bangumi Access Token");
  await bangumiInput.fill(bangumiRejectedToken);
  await page.getByTestId("data-source-account-token-submit").click();
  await expect(page.getByTestId("data-source-account-token-error")).toContainText("Token 无效或已过期");
  expect((await bangumiInput.inputValue()) === bangumiRejectedToken).toBe(true);
  await expect(page.getByTestId("data-source-account-identity")).toHaveCount(0);

  await bangumiInput.fill(bangumiToken1);
  await page.getByTestId("data-source-account-token-submit").click();
  await expect(page.getByTestId("data-source-account-identity")).toContainText("Synthetic Alice");
  await expect(page.getByTestId("data-source-account-identity")).toContainText("@synthetic_alice");
  await expect(page.locator('[data-testid="data-source-account-token-input"]')).toHaveCount(0);
  await expect(page.getByTestId("data-source-account-oauth-start")).toHaveCount(0);
  await page.getByTestId("data-source-account-reauth").click();
  await expect(page.getByTestId("data-source-account-token-input")).toBeVisible();
  expect(await page.getByLabel("Bangumi Access Token").inputValue()).toBe("");
  await page.getByTestId("data-source-account-reauth").click();
  await expect(page.locator('[data-testid="data-source-account-token-input"]')).toHaveCount(0);
  await expect(page.getByRole("button", { name: "个人收藏同步" })).toBeVisible();
  let panelText = await bangumiPanel.innerText();
  expect(panelText.includes("尚未进行连接测试")).toBe(true);

  await page.getByTestId("data-source-account-check").click();
  await expect(page.getByTestId("data-source-account-check-status")).toContainText("连接正常");
  const expectedChecked = await page.evaluate((iso) => new Date(iso).toLocaleString("zh-CN", { hour12: false }), checkedAt);
  await expect(page.getByTestId("data-source-account-check-status")).toContainText(expectedChecked);
  panelText = await bangumiPanel.innerText();
  expect(panelText.includes("尚未进行连接测试")).toBe(false);
  expect(panelText.includes(expectedChecked)).toBe(true);
  await expect(page.getByTestId("data-source-account-check-status")).toContainText("连接正常");
  await expectNoBrowserSecretPersistence();
  await expectNoHorizontalOverflow(page);

  // Reload keeps the backend projection coherent: checked time and status agree.
  await page.reload();
  await expect(page.getByTestId("personal-bangumi-account")).toBeVisible();
  await expect(page.getByTestId("data-source-account-identity")).toContainText("Synthetic Alice");
  await expect(page.getByTestId("data-source-account-check-status")).toContainText("连接正常");
  await expect(page.getByTestId("data-source-account-check-status")).toContainText(expectedChecked);
  panelText = await page.getByTestId("personal-bangumi-account").innerText();
  expect(panelText.includes("尚未进行连接测试")).toBe(false);
  expect(panelText.includes(expectedChecked)).toBe(true);
  await expectNoBrowserSecretPersistence();
  await expectCompactMobileSettingsNav(page, 10);
  await resetConsoleScroll(page);
  await expectPointerReachable(page, page.getByTestId("data-source-account-identity"));
  await shot(page, testInfo, "cloud-bangumi-personal-account");

  // Replace credential through the real re-authorization flow.
  await page.getByTestId("data-source-account-reauth").click();
  const replaceInput = page.getByLabel("Bangumi Access Token");
  await expect(replaceInput).toBeVisible();
  expect(await replaceInput.inputValue()).toBe("");
  await replaceInput.fill(bangumiToken2);
  await page.getByTestId("data-source-account-token-submit").click();
  await expect(page.getByTestId("data-source-account-identity")).toContainText("Synthetic Alice Renamed");
  await expect(page.locator('[data-testid="data-source-account-token-input"]')).toHaveCount(0);
  await page.getByTestId("data-source-account-check").click();
  await expect(page.getByTestId("data-source-account-check-status")).toContainText("连接正常");
  await expect(page.getByTestId("data-source-account-check-status")).toContainText(expectedChecked);
  await expectNoBrowserSecretPersistence();

  // Disconnect: confirmation dialog, disconnected state, then reconnect again for A/B isolation.
  await page.getByTestId("data-source-account-disconnect").click();
  await clickDialogPrimary(await expectDialog(page));
  await expect(page.getByTestId("data-source-account-disconnected")).toHaveText("未连接账户");
  await expect(page.getByTestId("data-source-account-identity")).toHaveCount(0);
  await expect(page.getByTestId("data-source-account-check-status")).toHaveCount(0);
  await expect(page.getByTestId("data-source-account-token-input")).toBeVisible();
  expect(await page.getByLabel("Bangumi Access Token").inputValue()).toBe("");
  await page.getByLabel("Bangumi Access Token").fill(bangumiToken3);
  await page.getByTestId("data-source-account-token-submit").click();
  await expect(page.getByTestId("data-source-account-identity")).toContainText("Synthetic Alice");
  await page.getByTestId("data-source-account-check").click();
  await expect(page.getByTestId("data-source-account-check-status")).toContainText("连接正常");
  await expect(page.getByTestId("data-source-account-check-status")).toContainText(expectedChecked);
  await expectNoBrowserSecretPersistence();

  // Account A logs out while it owns configured credentials.
  const logoutCurrent = async (displayName: string) => {
    await page.getByRole("button", { name: new RegExp(displayName + ".*账户与设置") }).click();
    await page.getByRole("button", { name: /退出登录/ }).click();
    await expect(page.getByRole("button", { name: /^登录$/ })).toBeVisible();
  };
  const loginAs = async (displayName: string, username: string) => {
    await page.getByRole("button", { name: /^登录$/ }).click();
    const dialog = await expectDialog(page);
    await dialog.getByPlaceholder("输入用户名").fill(username);
    await dialog.getByLabel("密码").fill(syntheticPassword);
    await dialog.getByRole("checkbox", { name: /我已阅读并同意/ }).check();
    await dialog.getByRole("button", { name: /登.录/ }).click();
    await expect(page.getByRole("button", { name: new RegExp(displayName + ".*账户与设置") })).toBeVisible();
  };
  await logoutCurrent("Alice A");
  await expect(page.getByTestId("data-source-account-identity")).toHaveCount(0);
  await expectNoBrowserSecretPersistence();
  await loginAs("Bob B", "bob");
  // Re-login remounts the panel; B must not inherit A's connected identity/test.
  await expect(page.getByTestId("data-source-account-disconnected")).toHaveText("未连接账户");
  await expect(page.getByTestId("data-source-account-identity")).toHaveCount(0);
  await expect(page.getByTestId("data-source-account-check-status")).toHaveCount(0);
  await expect(page.getByTestId("personal-bangumi-account")).not.toContainText("Synthetic Alice");
  await expectNoBrowserSecretPersistence();

  await consoleNav(page, "data-sources").click();
  await expect.poll(() => new URL(page.url()).pathname).toBe("/console/settings/data-sources");
  await page.getByTestId("data-source-manage-tmdb.personal").click();
  await expect.poll(() => new URL(page.url()).pathname).toBe("/console/settings/data-sources/tmdb.personal");
  await expect(page.getByTestId("tmdb-credential-state")).toHaveText("未配置");
  await expect(page.getByTestId("tmdb-personal-credential").getByRole("textbox")).toHaveValue("");
  await expectNoBrowserSecretPersistence();

  // Switch back to A: server-side per-account state returns, never leaked through browser storage.
  await logoutCurrent("Bob B");
  await loginAs("Alice A", "alice");
  await expect(page.getByTestId("tmdb-credential-state")).toHaveText("已配置");
  await expect(page.getByTestId("tmdb-personal-credential").getByRole("textbox")).toHaveValue("");
  await expectNoBrowserSecretPersistence();
  await consoleNav(page, "data-sources").click();
  await page.getByTestId("data-source-manage-bangumi.account").click();
  await expect.poll(() => new URL(page.url()).pathname).toBe("/console/settings/data-sources/bangumi.account");
  await expect(page.getByTestId("data-source-account-identity")).toContainText("Synthetic Alice");
  await expect(page.getByTestId("data-source-account-check-status")).toContainText("连接正常");
  await expectNoBrowserSecretPersistence();

  // Network-level credential placement checks across the whole browser session.
  for (const request of apiRequests) {
    const headerValues = Object.entries(request.headers).map(([name, value]) => name + ":" + value);
    const headerText = headerValues.join("\n");
    const posted = request.postData ?? "";
    const isTmdbWrite = request.method === "PUT" && request.path === "/api/v2/tmdb/credential";
    const isBangumiConnect = request.method === "POST" && request.path === "/api/v2/bangumi/account/connect";
    for (const secret of tmdbSecrets) {
      expect(request.url.includes(secret)).toBe(false);
      expect(headerText.includes(secret)).toBe(false);
      if (!isTmdbWrite) expect(posted.includes(secret)).toBe(false);
    }
    for (const secret of bangumiSecrets) {
      expect(request.url.includes(secret)).toBe(false);
      expect(posted.includes(secret)).toBe(false);
      expect(headerText.includes(secret)).toBe(isBangumiConnect && request.headers["x-provider-credential"] === secret);
    }
  }
  const tmdbWrites = apiRequests.filter((request) => request.method === "PUT" && request.path === "/api/v2/tmdb/credential");
  expect(tmdbWrites.length).toBe(4);
  tmdbWrites.forEach((request, index) => {
    const data = JSON.parse(request.postData ?? "{}") as { token?: string };
    expect(data.token === tmdbSecrets[index] && Object.keys(data).length === 1).toBe(true);
  });
  const bangumiConnectRequests = apiRequests.filter((request) => request.headers["x-provider-credential"] !== undefined);
  expect(bangumiConnectRequests.length).toBe(4);
  expect(bangumiConnectRequests.every((request) => request.method === "POST" && request.path === "/api/v2/bangumi/account/connect")).toBe(true);
  expect(recordedTmdbWrites.length).toBe(4);
  expect(recordedTmdbWrites.every((token, index) => token === tmdbSecrets[index])).toBe(true);
  expect(recordedBangumiHeaders.length).toBe(4);
  expect(recordedBangumiHeaders.every((token, index) => token === bangumiSecrets[index])).toBe(true);
  expect(apiRequests.some((request) => request.method === "DELETE" && request.path === "/api/v2/tmdb/credential")).toBe(true);
  await expectNoBrowserSecretPersistence();
});

/* ---------- Compact mobile settings navigation layout guards ---------- */

async function resetConsoleScroll(page: Page) {
  await page.locator("main").last().evaluate((main) => {
    for (const element of [main, ...Array.from(main.querySelectorAll<HTMLElement>("*"))]) {
      if (element.scrollHeight > element.clientHeight + 1) element.scrollTop = 0;
    }
  });
  await page.waitForTimeout(80);
}

async function expectCompactMobileSettingsNav(page: Page, expectedItems: number) {
  if ((page.viewportSize()?.width ?? 0) >= 768) return;
  const nav = page.getByTestId("settings-mobile-nav");
  await expect(nav).toBeVisible();
  const layout = await page.evaluate(() => {
    const rail = document.querySelector<HTMLElement>('[data-testid="settings-mobile-nav"]');
    const mains = Array.from(document.querySelectorAll<HTMLElement>("main"));
    const main = mains[mains.length - 1];
    if (!rail || !main) return null;
    const items = Array.from(rail.querySelectorAll<HTMLElement>('[data-testid^="settings-nav-mobile-"]'));
    const railRect = rail.getBoundingClientRect();
    const mainRect = main.getBoundingClientRect();
    const active = rail.querySelector<HTMLElement>('[aria-current="page"]');
    const activeRect = active?.getBoundingClientRect();
    return {
      height: railRect.height,
      top: railRect.top,
      bottom: railRect.bottom,
      mainTop: mainRect.top,
      rows: new Set(items.map((item) => Math.round(item.getBoundingClientRect().top))).size,
      itemCount: items.length,
      disabledCount: items.filter((item) => item.getAttribute("aria-disabled") === "true").length,
      overflowX: getComputedStyle(rail).overflowX,
      position: getComputedStyle(rail).position,
      viewportHeight: window.innerHeight,
      scrollsHorizontally: rail.scrollWidth > rail.clientWidth,
      activeFullyVisible: Boolean(activeRect && activeRect.left >= railRect.left - 1 && activeRect.right <= railRect.right + 1),
    };
  });
  expect(layout).not.toBeNull();
  if (!layout) return;
  expect(layout.height).toBeLessThanOrEqual(54);
  expect(layout.height / layout.viewportHeight).toBeLessThan(0.08);
  expect(layout.rows).toBe(1);
  // Only reachable destinations are rendered: unavailable placeholders and
  // server-disabled optional features never consume mobile rail space.
  expect(layout.itemCount).toBe(expectedItems);
  expect(layout.disabledCount).toBe(0);
  expect(layout.overflowX).toMatch(/auto|scroll/);
  expect(["fixed", "sticky"]).not.toContain(layout.position);
  expect(layout.top + layout.height).toBeLessThanOrEqual(layout.mainTop + 1);
  expect(Math.abs(layout.mainTop - layout.bottom)).toBeLessThanOrEqual(1);
  expect(layout.activeFullyVisible).toBe(true);
}

async function expectPointerReachable(page: Page, locator: Locator) {
  await locator.scrollIntoViewIfNeeded();
  await expect(locator).toBeVisible();
  const probe = await locator.evaluate((element) => {
    const rect = element.getBoundingClientRect();
    const x = Math.min(Math.max(rect.left + rect.width / 2, 1), window.innerWidth - 1);
    const y = Math.min(Math.max(rect.top + Math.min(rect.height / 2, 24), 1), window.innerHeight - 1);
    const hit = document.elementFromPoint(x, y);
    const mains = Array.from(document.querySelectorAll("main"));
    const mainRect = mains[mains.length - 1]?.getBoundingClientRect();
    return {
      hitInside: hit === element || (hit !== null && element.contains(hit)),
      top: rect.top,
      bottom: rect.bottom,
      mainTop: mainRect?.top ?? 0,
      mainBottom: mainRect?.bottom ?? window.innerHeight,
      viewportHeight: window.innerHeight,
    };
  });
  expect(probe.hitInside).toBe(true);
  expect(probe.top).toBeGreaterThanOrEqual(probe.mainTop - 1);
  expect(probe.bottom).toBeLessThanOrEqual(Math.min(probe.mainBottom, probe.viewportHeight) + 1);
}

/* ---------- Second review: stable Bangumi operations and stats invalidation ---------- */

interface RemediationBangumiState {
  connected: boolean;
  token: string | null;
  mode: "normal" | "drop_before_server" | "drop_after_server";
  connectRequests: { key: string | null; credential: string | null }[];
  disconnectRequests: { key: string | null }[];
  getCount: number;
}

async function mockRemediationBangumi(
  page: Page,
  initial: Partial<RemediationBangumiState> = {},
): Promise<RemediationBangumiState> {
  const state: RemediationBangumiState = {
    connected: false,
    token: null,
    mode: "normal",
    connectRequests: [],
    disconnectRequests: [],
    getCount: 0,
    ...initial,
  };
  await page.route("**/api/v2/features", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        features: [{ id: "data_sources", version: 1, access: "forbidden" }],
        deployment_mode: "server_multi_user",
        personal_tmdb: false,
        personal_bangumi: true,
        trial_model: { available: false, paused: false },
        bangumi_sync: { available: true },
        personal_background_learning: { available: false },
        mcp_dynamic_registration: { available: false },
        web_retrieval: { available: false, billing_mode: "user_self_billed" },
        conversation_retention_days: 14,
      }),
    }),
  );
  await page.route("**/api/v2/mcp/servers**", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(
        directoryPayload([
          mediaServer(),
          builtinPersonalServer(
            "otakuneko-bangumi",
            "Bangumi MCP",
            "Bangumi personal collection",
            "/icons/bangumi-mcp.svg",
            "bangumi.public",
            "Bangumi",
          ),
        ]),
      ),
    }),
  );
  const view = () => {
    const connected = state.connected;
    const renamed = state.token === "synthetic-browser-token-two";
    return {
      provider: "bangumi",
      source_id: "bangumi.account",
      source_enabled: true,
      oauth_available: false,
      oauth_hint: "OAuth unavailable in synthetic test",
      auth: {
        required: true,
        status: connected ? "connected" : "disconnected",
        methods: ["oauth", "access_token"],
        oauth_available: false,
        oauth_hint: "OAuth unavailable in synthetic test",
        binding_id: connected ? "binding-synthetic-browser" : null,
        identity: connected
          ? {
              display_name: renamed ? "Synthetic Alice Renamed" : "Synthetic Alice",
              username: renamed ? "synthetic_alice_renamed" : "synthetic_alice",
              avatar_url: null,
              external_account_id: renamed ? "12346" : "12345",
            }
          : null,
        method: connected ? "access_token" : null,
        credential_status: connected ? "valid" : "missing",
        credential_expires_at: null,
        last_checked_at: null,
        capabilities: [],
      },
      last_test: { state: "untested", ok: null, error_code: null, message: null, checked_at: null },
    };
  };
  await page.route("**/api/v2/bangumi/account**", async (route) => {
    const request = route.request();
    const pathname = new URL(request.url()).pathname;
    const method = request.method();
    if (method === "GET") {
      state.getCount += 1;
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(view()),
      });
      return;
    }
    if (pathname.endsWith("/connect")) {
      const key = request.headers()["idempotency-key"] ?? null;
      const credential = request.headers()["x-provider-credential"] ?? null;
      state.connectRequests.push({ key, credential });
      if (state.mode === "drop_before_server") {
        await route.abort("failed");
        return;
      }
      state.connected = true;
      state.token = credential;
      if (state.mode === "drop_after_server") {
        await route.abort("failed");
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(view()),
      });
      return;
    }
    if (pathname.endsWith("/disconnect")) {
      state.disconnectRequests.push({ key: request.headers()["idempotency-key"] ?? null });
      if (state.mode === "drop_before_server") {
        await route.abort("failed");
        return;
      }
      state.connected = false;
      state.token = null;
      if (state.mode === "drop_after_server") {
        await route.abort("failed");
        return;
      }
    }
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(view()),
    });
  });
  return state;
}

test("R02B: lost binding response reconciles current state before any blind write", async ({
  page,
}) => {
  const state = await mockRemediationBangumi(page);
  const token = "synthetic-browser-token-one";
  await page.goto("/console/integrations/mcp/server/otakuneko-bangumi");
  await expect(page.getByTestId("personal-bangumi-account")).toHaveCount(0);
  await page.getByTestId("mcp-goto-data-source-config").click();
  await expect.poll(() => new URL(page.url()).pathname).toBe("/console/settings/data-sources/bangumi.account");
  await expect(page.getByTestId("personal-bangumi-account")).toBeVisible();
  await page.getByTestId("data-source-account-method").getByText("Access Token", { exact: true }).click();
  await page.getByLabel("Bangumi Access Token").fill(token);
  state.mode = "drop_after_server";
  await page.getByTestId("data-source-account-token-submit").click();
  await expect(page.getByTestId("data-source-account-token-error")).toBeVisible();
  expect(state.connectRequests).toHaveLength(1);
  expect(state.connectRequests[0].credential).toBe(token);
  expect(state.connectRequests[0].key).toBeTruthy();
  expect(state.connected).toBe(true);

  const getsAfterFailure = state.getCount;
  state.mode = "normal";
  await page.getByTestId("data-source-account-token-submit").click();
  await expect(page.getByTestId("data-source-account-identity")).toContainText("Synthetic Alice");
  // The authoritative GET showed the completed binding; no second write was sent.
  expect(state.connectRequests).toHaveLength(1);
  expect(state.getCount).toBeGreaterThan(getsAfterFailure);
  const persisted = await page.evaluate(() => ({
    local: JSON.stringify(window.localStorage),
    session: JSON.stringify(window.sessionStorage),
  }));
  expect(persisted.local.includes(token)).toBe(false);
  expect(persisted.session.includes(token)).toBe(false);
});

test("R02B: unresolved retry reuses the key and a new credential gets a new key", async ({
  page,
}) => {
  const state = await mockRemediationBangumi(page);
  const tokenOne = "synthetic-browser-token-one";
  const tokenTwo = "synthetic-browser-token-two";
  await page.goto("/console/integrations/mcp/server/otakuneko-bangumi");
  await expect(page.getByTestId("personal-bangumi-account")).toHaveCount(0);
  await page.getByTestId("mcp-goto-data-source-config").click();
  await expect.poll(() => new URL(page.url()).pathname).toBe("/console/settings/data-sources/bangumi.account");
  await expect(page.getByTestId("personal-bangumi-account")).toBeVisible();
  await page.getByTestId("data-source-account-method").getByText("Access Token", { exact: true }).click();
  await page.getByLabel("Bangumi Access Token").fill(tokenOne);

  // The first attempt never reached the server. Retrying the same intent sends
  // the identical Idempotency-Key after a GET confirms nothing was bound.
  state.mode = "drop_before_server";
  await page.getByTestId("data-source-account-token-submit").click();
  await expect(page.getByTestId("data-source-account-token-error")).toBeVisible();
  const getAfterFirstFailure = state.getCount;
  state.mode = "normal";
  await page.getByTestId("data-source-account-token-submit").click();
  await expect(page.getByTestId("data-source-account-identity")).toContainText("Synthetic Alice");
  expect(state.getCount).toBeGreaterThan(getAfterFirstFailure);
  expect(state.connectRequests).toHaveLength(2);
  const bindKey = state.connectRequests[0].key;
  expect(bindKey).toBeTruthy();
  expect(state.connectRequests[1].key).toBe(bindKey);

  // Reauthorization with a new credential is a new operation/key. Its first
  // attempt is lost before the server; retrying keeps that new stable key.
  await page.getByTestId("data-source-account-reauth").click();
  await page.getByLabel("Bangumi Access Token").fill(tokenTwo);
  state.mode = "drop_before_server";
  await page.getByTestId("data-source-account-token-submit").click();
  await expect(page.getByTestId("data-source-account-token-error")).toBeVisible();
  state.mode = "normal";
  await page.getByTestId("data-source-account-token-submit").click();
  await expect(page.getByTestId("data-source-account-identity")).toContainText(
    "Synthetic Alice Renamed",
  );
  expect(state.connectRequests).toHaveLength(4);
  const reauthKey = state.connectRequests[2].key;
  expect(reauthKey).toBeTruthy();
  expect(reauthKey).not.toBe(bindKey);
  expect(state.connectRequests[3].key).toBe(reauthKey);
});

test("R10: confirmed Bangumi import refresh raises avatar stats from 10 to 15", async ({
  page,
}) => {
  const state = await mockRemediationBangumi(page, {
    connected: true,
    token: "synthetic-browser-token-one",
  });
  const statsState = { total: 10, anime: 10 };
  const statsCalls: number[] = [];
  let applyRequests = 0;
  let resultRequests = 0;
  const plan = {
    preview_id: "preview-synthetic-1",
    snapshot_id: "snapshot-synthetic-1",
    plan_digest: "synthetic-plan-digest",
    strategy: "import_only",
    completeness: "complete",
    summary: {
      importable_items: 5,
      existing_items: 0,
      manual_items: 0,
      unchanged_fields: 0,
    },
  };
  const receipt = {
    operation_id: "operation-synthetic-1",
    preview_id: "preview-synthetic-1",
    status: "completed",
    imported_items: 5,
    skipped_items: 0,
    failed_items: 0,
    pending_items: 0,
    total_items: 5,
  };
  await page.route("**/api/v2/library/stats", (route) => {
    statsCalls.push(statsState.total);
    return route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        total: statsState.total,
        by_media_type: { anime: statsState.anime },
      }),
    });
  });
  await page.route("**/api/v2/account-bindings/*/collection-sync/plans", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(plan),
    }),
  );
  await page.route("**/api/v2/collection-sync/plans/**", async (route) => {
    const request = route.request();
    const pathname = new URL(request.url()).pathname;
    if (request.method() === "POST" && pathname.endsWith("/apply")) {
      applyRequests += 1;
      // The server committed the five items, then the response was interrupted.
      statsState.total = 15;
      statsState.anime = 15;
      await route.abort("failed");
      return;
    }
    if (request.method() === "GET" && pathname.endsWith("/result")) {
      resultRequests += 1;
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(receipt),
      });
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ ...plan, section: "importable", items: [], next_cursor: null }),
    });
  });

  expect(state.connected).toBe(true);
  await page.goto("/console/integrations/mcp/server/otakuneko-bangumi");
  await expect(page.getByTestId("personal-bangumi-account")).toHaveCount(0);
  await page.getByTestId("mcp-goto-data-source-config").click();
  await expect.poll(() => new URL(page.url()).pathname).toBe("/console/settings/data-sources/bangumi.account");
  await expect(page.getByTestId("personal-bangumi-account")).toBeVisible();
  const trigger = page.getByRole("button", { name: /Owner.*账户与设置/ });
  await trigger.click();
  await expect(page.getByText("10", { exact: true })).toBeVisible();
  expect(statsCalls).toEqual([10]);
  await trigger.click();
  await expect(page.getByText("10", { exact: true })).toBeHidden();

  await page.getByRole("button", { name: "个人收藏同步" }).click();
  await page.getByTestId("data-source-sync-plan-start").click();
  await expect(page.getByTestId("data-source-sync-plan-summary")).toBeVisible();
  const applyButton = page.getByTestId("data-source-sync-apply");
  await expect(applyButton).toBeEnabled();
  await applyButton.click();
  // The apply response is lost; the receipt lookup confirms five imports and
  // that is what invalidates the cached header aggregate.
  await expect(page.getByTestId("data-source-sync-result")).toContainText("已导入 5 条");
  await expect.poll(() => resultRequests).toBe(1);
  expect(applyRequests).toBe(1);
  expect(statsCalls).toEqual([10]);

  await trigger.click();
  await expect(page.getByText("15", { exact: true })).toBeVisible();
  expect(statsCalls).toEqual([10, 15]);
});
