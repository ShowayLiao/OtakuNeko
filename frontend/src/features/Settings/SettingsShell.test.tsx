import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { useEffect, type ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const push = vi.fn();
const replace = vi.fn();
let pathname = "/console/appearance";

vi.mock("next/navigation", () => ({
  usePathname: () => pathname,
  useRouter: () => ({ push, replace }),
}));

vi.mock("next/link", () => ({
  default: ({
    children,
    ...rest
  }: { children?: ReactNode } & Record<string, unknown>) => (
    <a {...rest}>{children}</a>
  ),
}));

// 顶部复用全局 Header（含用户头像、移动端导航等），这里只验证壳层组装。
vi.mock("@/components/header/Header", () => ({
  Header: ({
    leftArea,
    rightArea,
  }: {
    leftArea?: ReactNode;
    rightArea?: ReactNode;
  }) => (
    <header>
      {leftArea}
      {rightArea}
    </header>
  ),
}));

vi.mock("@/components/Modal/LoginModal", () => ({
  default: () => null,
}));

import type { FeatureAccess } from "@/services/v2/features";
import { useAuthStore } from "@/stores/useAuthStore";
import { useFeatureStore } from "@/stores/useFeatureStore";
import { SettingsShell } from "./SettingsShell";
import {
  activeSettingsSection,
  hasCloudPersonalDataSources,
  isSettingsSectionVisible,
  requiredDeploymentScopesForPath,
  requiredFeatureForPath,
  settingsGroups,
  settingsSections,
  visibleSettingsGroups,
} from "./nav";

const DATA_SOURCES_PATH = "/console/settings/data-sources";

type SeedFeature = string | { id: string; access?: FeatureAccess };

function ProtectedProbe({
  onMount,
  onWrite,
}: {
  onMount: () => void;
  onWrite: () => void;
}) {
  useEffect(() => {
    onMount();
  }, [onMount]);
  return (
    <button type="button" onClick={onWrite}>
      受限写操作
    </button>
  );
}

function expectProtectedProbeBlocked(
  onMount: ReturnType<typeof vi.fn>,
  onWrite: ReturnType<typeof vi.fn>,
) {
  expect(onMount).not.toHaveBeenCalled();
  expect(onWrite).not.toHaveBeenCalled();
  expect(screen.queryByRole("button", { name: "受限写操作" })).toBeNull();
}

function seedFeatureSnapshot(
  features: SeedFeature[],
  identityMode: "local_single_user" | "server_multi_user" | null = "local_single_user",
) {
  const entries = features.map((feature) => {
    const { id, access = "available" } =
      typeof feature === "string" ? { id: feature } : feature;
    return { id, version: 1, access };
  });
  // 可选页面只有在身份确认后才渲染内容，测试默认以已登录身份进入。
  useAuthStore.setState({
    status: "authenticated",
    user: {
      user_id: "owner-1",
      tenant_id: "local",
      display_name: "Owner",
      status: "active",
    },
    identityMode,
    identityEpoch: 0,
    error: null,
  });
  useFeatureStore.setState({
    status: "ready",
    error: null,
    snapshot: {
      entries,
      byId: new Map(entries.map((entry) => [entry.id, entry])),
      capabilities: null,
      backendKey: "http://localhost:3000",
      instanceId: null,
      identityEpoch: 0,
      stale: false,
    },
  });
}

describe("settings navigation config", () => {
  it("keeps the agreed 5 groups, names and order", () => {
    expect(settingsGroups.map((group) => group.label)).toEqual([
      "通用设置",
      "AI 与个性化",
      "扩展",
      "数据与服务",
      "账号与隐私",
    ]);
    expect(settingsGroups[0].sections.map((section) => section.label)).toEqual([
      "外观",
      "外部链接",
      "GenUI 显示",
    ]);
    expect(settingsGroups[1].sections.map((section) => section.label)).toEqual([
      "模型管理",
      "语气与风格",
      "记忆与个性化",
      "网页检索",
    ]);
    expect(settingsGroups[2].sections.map((section) => section.label)).toEqual([
      "插件与 MCP",
      "技能管理",
    ]);
    expect(settingsGroups[3].sections.map((section) => section.label)).toEqual([
      "数据源",
      "存储管理",
    ]);
    expect(settingsGroups[4].sections.map((section) => section.label)).toEqual([
      "账号与安全",
      "协议与隐私说明",
    ]);
  });

  it("marks only unimplemented sections as unavailable", () => {
    const unavailable = settingsSections
      .filter((section) => section.availability === "unavailable")
      .map((section) => section.id);

    expect(unavailable).toEqual(["skills", "storage"]);
    for (const id of unavailable) {
      expect(settingsSections.find((section) => section.id === id)?.href).toBeUndefined();
    }
    expect(settingsSections.find((section) => section.id === "account-profile")?.href).toBe(
      "/console/settings/account",
    );
    const legal = settingsSections.find((section) => section.id === "account-legal");
    expect(legal?.href).toBe("/console/settings/legal");
    expect(legal?.deploymentScopes).toEqual(["server_multi_user"]);
  });

  it("keeps data sources as a first-level entry and moves integrations under extensions", () => {
    const dataSources = settingsSections.find((section) => section.id === "data-sources");
    const integrations = settingsSections.find((section) => section.id === "integrations");
    const skills = settingsSections.find((section) => section.id === "skills");

    expect(dataSources?.href).toBe(DATA_SOURCES_PATH);
    expect(dataSources?.group).toBe("data");
    expect(dataSources?.feature).toBe("data_sources");
    expect(integrations?.group).toBe("extensions");
    expect(skills?.group).toBe("extensions");
    // 数据源不再挂在 Media MCP 下。
    expect(dataSources?.href?.startsWith("/console/integrations")).toBe(false);
    // 账户与同步已并入 Bangumi API 数据源详情页，不再是独立导航入口。
    expect(settingsSections.find((section) => section.id === "accounts")).toBeUndefined();
  });

  it("resolves the active section by longest matching path prefix", () => {
    expect(activeSettingsSection("/console/appearance")).toBe("appearance");
    expect(activeSettingsSection("/console/models")).toBe("models");
    expect(activeSettingsSection("/console/models/openai")).toBe("models");
    expect(activeSettingsSection("/console/personalization")).toBe("styles");
    expect(activeSettingsSection("/console/memory")).toBe("memory");
    expect(activeSettingsSection("/console/settings/web-retrieval")).toBe(
      "web-retrieval",
    );
    expect(activeSettingsSection("/console/settings/genui")).toBe("genui");
    expect(activeSettingsSection("/console/settings/account")).toBe("account-profile");
    expect(activeSettingsSection("/console/settings/legal")).toBe("account-legal");
    expect(activeSettingsSection("/console/integrations")).toBe("integrations");
    expect(activeSettingsSection(DATA_SOURCES_PATH)).toBe("data-sources");
    expect(activeSettingsSection(`${DATA_SOURCES_PATH}/bangumi.archive`)).toBe(
      "data-sources",
    );
    expect(activeSettingsSection(`${DATA_SOURCES_PATH}/bangumi.api`)).toBe(
      "data-sources",
    );
    // 旧「账户与同步」路由只做兼容跳转，不再有独立导航项。
    expect(activeSettingsSection("/console/settings/accounts")).toBeNull();
    expect(activeSettingsSection("/collections")).toBeNull();
  });

  it("maps paths to the optional feature that owns them", () => {
    const hasAll = () => "available" as const;

    expect(requiredFeatureForPath(DATA_SOURCES_PATH)).toBe("data_sources");
    expect(requiredFeatureForPath(`${DATA_SOURCES_PATH}/bangumi.public`)).toBe(
      "data_sources",
    );
    expect(requiredFeatureForPath("/console/appearance")).toBeNull();
    expect(requiredFeatureForPath("/collections")).toBeNull();

    const dataSources = settingsSections.find((section) => section.id === "data-sources")!;
    const appearance = settingsSections.find((section) => section.id === "appearance")!;
    expect(isSettingsSectionVisible(dataSources, hasAll)).toBe(true);
    expect(isSettingsSectionVisible(dataSources, () => null)).toBe(false);
    expect(isSettingsSectionVisible(dataSources, () => "forbidden")).toBe(false);
    expect(
      isSettingsSectionVisible(dataSources, () => "authentication_required"),
    ).toBe(true);
    expect(isSettingsSectionVisible(appearance, () => null)).toBe(true);

    const skills = settingsSections.find((section) => section.id === "skills")!;
    const storage = settingsSections.find((section) => section.id === "storage")!;
    expect(isSettingsSectionVisible(skills, hasAll)).toBe(false);
    expect(isSettingsSectionVisible(storage, hasAll)).toBe(false);

    const hidden = visibleSettingsGroups(settingsGroups, () => null);
    expect(hidden.map((group) => group.id)).toEqual([
      "general",
      "ai",
      "extensions",
      "account",
    ]);
    expect(hidden[2].sections.map((section) => section.id)).toEqual(["integrations"]);
    expect(hidden[3].sections.map((section) => section.id)).toEqual(["account-profile"]);

    const cloudGroups = visibleSettingsGroups(
      settingsGroups,
      () => null,
      "server_multi_user",
    );
    expect(cloudGroups[3].sections.map((section) => section.id)).toEqual([
      "account-profile",
      "account-legal",
    ]);

    const cloudPersonalGroups = visibleSettingsGroups(
      settingsGroups,
      () => "forbidden",
      "server_multi_user",
      true,
    );
    expect(cloudPersonalGroups.map((group) => group.id)).toEqual([
      "general",
      "ai",
      "extensions",
      "data",
      "account",
    ]);
    expect(cloudPersonalGroups[3].sections.map((section) => section.id)).toEqual([
      "data-sources",
    ]);
    expect(
      isSettingsSectionVisible(dataSources, () => "forbidden", "local_single_user", true),
    ).toBe(false);
    expect(
      isSettingsSectionVisible(dataSources, () => "forbidden", "server_multi_user", false),
    ).toBe(false);
    expect(
      hasCloudPersonalDataSources({
        stale: false,
        capabilities: {
          deployment_mode: "server_multi_user",
          personal_tmdb: true,
          personal_bangumi: false,
          trial_model: { available: false, paused: false },
          bangumi_sync: { available: false },
          personal_background_learning: { available: false },
          mcp_dynamic_registration: { available: false },
          web_retrieval: { available: false, billing_mode: "user_self_billed" },
          conversation_retention_days: 14,
        },
      }),
    ).toBe(true);
    expect(
      hasCloudPersonalDataSources({
        stale: true,
        capabilities: {
          deployment_mode: "server_multi_user",
          personal_tmdb: true,
          personal_bangumi: true,
          trial_model: { available: false, paused: false },
          bangumi_sync: { available: false },
          personal_background_learning: { available: false },
          mcp_dynamic_registration: { available: false },
          web_retrieval: { available: false, billing_mode: "user_self_billed" },
          conversation_retention_days: 14,
        },
      }),
    ).toBe(false);
    expect(requiredDeploymentScopesForPath("/console/settings/legal")).toEqual([
      "server_multi_user",
    ]);
    expect(requiredDeploymentScopesForPath("/console/settings/account")).toBeNull();
  });
});

describe("SettingsShell capability gating", () => {
  beforeEach(() => {
    push.mockReset();
    replace.mockReset();
    pathname = "/console/appearance";
    seedFeatureSnapshot([]);
  });

  it("renders the page title, grouped navigation and content", () => {
    seedFeatureSnapshot(["data_sources"]);
    render(
      <SettingsShell>
        <p>外观设置内容</p>
      </SettingsShell>,
    );

    expect(screen.getByTestId("settings-shell-title").textContent).toBe("设置");
    expect(screen.getByText("外观设置内容")).toBeTruthy();
    const navs = screen.getAllByRole("navigation", { name: "设置导航" });
    expect(navs.length).toBe(2);
    const desktopNav = screen
      .getByTestId("settings-nav-appearance")
      .closest("nav")!;
    for (const label of ["通用设置", "AI 与个性化", "扩展", "数据与服务", "账号与隐私"]) {
      expect(within(desktopNav).getByText(label)).toBeTruthy();
    }
    // The mobile rail keeps destinations in one row and drops group headers.
    const mobileNav = screen.getByTestId("settings-mobile-nav");
    expect(mobileNav).toBe(navs.find((nav) => nav !== desktopNav));
    for (const label of ["通用设置", "AI 与个性化", "扩展", "数据与服务", "账号与隐私"]) {
      expect(within(mobileNav).queryByText(label)).toBeNull();
    }
    expect(within(mobileNav).getByText("插件与 MCP")).toBeTruthy();
    expect(
      screen.getByTestId("settings-nav-appearance").getAttribute("href"),
    ).toBe("/console/appearance");
    expect(
      screen.getByTestId("settings-nav-data-sources").getAttribute("href"),
    ).toBe(DATA_SOURCES_PATH);
    expect(screen.queryByTestId("settings-nav-accounts")).toBeNull();
    expect(screen.queryByText("账户与同步")).toBeNull();
  });

  it("renders a single idle 03-Paws cat on the active desktop item and animates once on hover/focus", () => {
    seedFeatureSnapshot(["data_sources"]);
    const { rerender } = render(<SettingsShell>content</SettingsShell>);

    const cats = screen.getAllByTestId("settings-active-paws");
    expect(cats).toHaveLength(1);
    const appearanceLink = screen.getByTestId("settings-nav-appearance");
    expect(within(appearanceLink).getByTestId("settings-active-paws")).toBeTruthy();
    expect(cats[0].getAttribute("data-playing")).toBe("false");
    expect(within(screen.getByTestId("settings-mobile-nav")).queryByTestId("settings-active-paws")).toBeNull();

    fireEvent.mouseEnter(appearanceLink);
    expect(within(appearanceLink).getByTestId("settings-active-paws").getAttribute("data-playing")).toBe("true");

    fireEvent.mouseLeave(appearanceLink);
    expect(within(appearanceLink).getByTestId("settings-active-paws").getAttribute("data-playing")).toBe("false");

    fireEvent.focus(appearanceLink);
    expect(within(appearanceLink).getByTestId("settings-active-paws").getAttribute("data-playing")).toBe("true");

    fireEvent.blur(appearanceLink);
    expect(within(appearanceLink).getByTestId("settings-active-paws").getAttribute("data-playing")).toBe("false");

    pathname = "/console/integrations";
    rerender(<SettingsShell>content</SettingsShell>);
    expect(screen.getAllByTestId("settings-active-paws")).toHaveLength(1);
    expect(
      within(screen.getByTestId("settings-nav-integrations")).getByTestId("settings-active-paws"),
    ).toBeTruthy();
    expect(within(screen.getByTestId("settings-nav-appearance")).queryByTestId("settings-active-paws")).toBeNull();
  });

  it("hides unavailable placeholder sections on both desktop and mobile", () => {
    seedFeatureSnapshot(["data_sources"]);
    render(<SettingsShell>content</SettingsShell>);

    for (const id of ["skills", "storage"]) {
      expect(screen.queryByTestId(`settings-nav-${id}`)).toBeNull();
      expect(screen.queryByTestId(`settings-nav-mobile-${id}`)).toBeNull();
    }
    expect(screen.queryByTestId("settings-nav-account-legal")).toBeNull();
    expect(screen.queryByTestId("settings-nav-mobile-account-legal")).toBeNull();
    expect(screen.getByTestId("settings-nav-account-profile").tagName).toBe("A");
    const mobile = screen.getByTestId("settings-mobile-nav");
    expect(mobile.className).toContain("overflow-x-auto");
    expect(mobile.className).toContain("items-center");
    expect(mobile.className).not.toContain("flex-col");
    expect(mobile.className).not.toContain("flex-wrap");
    for (const id of [
      "appearance",
      "genui",
      "models",
      "integrations",
      "data-sources",
      "account-profile",
    ]) {
      expect(screen.getByTestId(`settings-nav-mobile-${id}`).tagName).toBe("A");
    }
  });

  it("shows legal settings only in cloud mode and blocks local direct access", () => {
    seedFeatureSnapshot([], "local_single_user");
    pathname = "/console/settings/legal";
    const { unmount } = render(<SettingsShell>协议正文</SettingsShell>);

    expect(screen.queryByTestId("settings-nav-account-legal")).toBeNull();
    expect(screen.queryByText("协议正文")).toBeNull();
    expect(replace).toHaveBeenCalledWith("/console");
    unmount();

    replace.mockReset();
    seedFeatureSnapshot([], null);
    const { unmount: unmountUnknown } = render(<SettingsShell>协议正文</SettingsShell>);
    expect(screen.queryByText("协议正文")).toBeNull();
    expect(replace).not.toHaveBeenCalled();
    unmountUnknown();

    seedFeatureSnapshot([], "server_multi_user");
    render(<SettingsShell>协议正文</SettingsShell>);
    expect(screen.getByTestId("settings-nav-account-legal").tagName).toBe("A");
    expect(screen.getByTestId("settings-nav-mobile-account-legal").tagName).toBe("A");
    expect(screen.getByText("协议正文")).toBeTruthy();
  });

  it("highlights the current section and resets it on the back-to-chat action", () => {
    seedFeatureSnapshot(["data_sources"]);
    pathname = `${DATA_SOURCES_PATH}/bangumi.archive`;
    render(<SettingsShell>content</SettingsShell>);

    expect(
      screen.getByTestId("settings-nav-data-sources").getAttribute("aria-current"),
    ).toBe("page");
    expect(
      screen.getByTestId("settings-nav-integrations").getAttribute("aria-current"),
    ).toBeNull();

    fireEvent.click(screen.getByTestId("settings-back-to-chat"));
    expect(push).toHaveBeenCalledWith("/");
  });

  it("hides optional entries before the capability snapshot is known", () => {
    useFeatureStore.setState({ status: "loading", snapshot: null, error: null });
    render(<SettingsShell>content</SettingsShell>);

    expect(screen.queryByTestId("settings-nav-data-sources")).toBeNull();
    expect(screen.queryByTestId("settings-nav-mobile-data-sources")).toBeNull();
    expect(screen.getByTestId("settings-nav-appearance")).toBeTruthy();
  });

  it("hides optional entries the backend does not register", () => {
    seedFeatureSnapshot([]);
    render(<SettingsShell>content</SettingsShell>);

    expect(screen.queryByTestId("settings-nav-data-sources")).toBeNull();
    // 基础设置仍然完整可用。
    expect(screen.getByTestId("settings-nav-appearance")).toBeTruthy();
    expect(screen.getByText("content")).toBeTruthy();
  });

  it("shows optional entries the backend registers", () => {
    seedFeatureSnapshot(["data_sources"]);
    render(<SettingsShell>content</SettingsShell>);

    expect(screen.getByTestId("settings-nav-data-sources")).toBeTruthy();
  });

  it("waits instead of rendering an optional page before capabilities are confirmed", () => {
    useFeatureStore.setState({ status: "loading", snapshot: null, error: null });
    pathname = DATA_SOURCES_PATH;
    render(<SettingsShell>数据源页面内容</SettingsShell>);

    expect(screen.getByTestId("settings-feature-loading")).toBeTruthy();
    expect(screen.queryByText("数据源页面内容")).toBeNull();
  });

  it("renders a neutral hint when capabilities cannot be confirmed", () => {
    useFeatureStore.setState({ status: "error", snapshot: null, error: "network" });
    pathname = DATA_SOURCES_PATH;
    render(<SettingsShell>数据源页面内容</SettingsShell>);

    expect(screen.getByTestId("settings-feature-loading").textContent).toContain(
      "暂时无法确认",
    );
    expect(screen.queryByText("数据源页面内容")).toBeNull();
    expect(replace).not.toHaveBeenCalled();
  });

  it("redirects to the base settings page when an optional feature is confirmed missing", () => {
    seedFeatureSnapshot([]);
    pathname = DATA_SOURCES_PATH;
    render(<SettingsShell>数据源页面内容</SettingsShell>);

    expect(replace).toHaveBeenCalledWith("/console");
    expect(screen.queryByText("数据源页面内容")).toBeNull();
  });

  it("does not redirect on a missing feature while identity is still being confirmed", () => {
    seedFeatureSnapshot([]);
    useAuthStore.setState({ status: "checking" });
    pathname = DATA_SOURCES_PATH;
    render(<SettingsShell>数据源页面内容</SettingsShell>);

    expect(replace).not.toHaveBeenCalled();
    expect(screen.getByTestId("settings-feature-loading")).toBeTruthy();
    expect(screen.queryByText("数据源页面内容")).toBeNull();
  });

  it("does not redirect on a forbidden feature before identity confirmation", () => {
    seedFeatureSnapshot([{ id: "data_sources", access: "forbidden" }]);
    useAuthStore.setState({ status: "checking" });
    pathname = DATA_SOURCES_PATH;
    render(<SettingsShell>数据源页面内容</SettingsShell>);

    expect(replace).not.toHaveBeenCalled();
    expect(screen.getByTestId("settings-feature-loading")).toBeTruthy();
    expect(screen.queryByText("数据源页面内容")).toBeNull();
  });

  it("does not redirect on a missing feature while the snapshot is loading or stale", () => {
    seedFeatureSnapshot([]);
    useFeatureStore.setState({ status: "loading" });
    pathname = DATA_SOURCES_PATH;
    const { unmount } = render(<SettingsShell>数据源页面内容</SettingsShell>);
    expect(replace).not.toHaveBeenCalled();
    unmount();

    seedFeatureSnapshot([]);
    useFeatureStore.getState().markStale();
    render(<SettingsShell>数据源页面内容</SettingsShell>);
    expect(replace).not.toHaveBeenCalled();
    expect(screen.queryByText("数据源页面内容")).toBeNull();
  });

  it("does not mount restricted content while identity is checking", () => {
    seedFeatureSnapshot(["data_sources"]);
    useAuthStore.setState({ status: "checking" });
    pathname = DATA_SOURCES_PATH;
    const onMount = vi.fn();
    const onWrite = vi.fn();

    render(
      <SettingsShell>
        <ProtectedProbe onMount={onMount} onWrite={onWrite} />
      </SettingsShell>,
    );

    expectProtectedProbeBlocked(onMount, onWrite);
    expect(replace).not.toHaveBeenCalled();
    expect(screen.getByTestId("settings-feature-loading").textContent).toContain(
      "正在确认身份状态",
    );
  });

  it("does not mount restricted content while the trusted snapshot is stale", () => {
    seedFeatureSnapshot(["data_sources"]);
    useFeatureStore.getState().markStale();
    pathname = DATA_SOURCES_PATH;
    const onMount = vi.fn();
    const onWrite = vi.fn();

    render(
      <SettingsShell>
        <ProtectedProbe onMount={onMount} onWrite={onWrite} />
      </SettingsShell>,
    );

    expectProtectedProbeBlocked(onMount, onWrite);
    expect(replace).not.toHaveBeenCalled();
    expect(screen.getByTestId("settings-connection-stale").textContent).toContain(
      "连接已中断",
    );
  });

  it("blocks restricted content while loading a forbidden snapshot and after denial is confirmed", () => {
    seedFeatureSnapshot([{ id: "data_sources", access: "forbidden" }]);
    useFeatureStore.setState({ status: "loading" });
    pathname = DATA_SOURCES_PATH;
    const onMount = vi.fn();
    const onWrite = vi.fn();

    render(
      <SettingsShell>
        <ProtectedProbe onMount={onMount} onWrite={onWrite} />
      </SettingsShell>,
    );

    expectProtectedProbeBlocked(onMount, onWrite);
    expect(replace).not.toHaveBeenCalled();
    expect(screen.getByTestId("settings-feature-loading").textContent).toContain(
      "正在确认功能可用性",
    );

    act(() => {
      useFeatureStore.setState({ status: "ready" });
    });

    expect(replace).toHaveBeenCalledWith("/console");
    expectProtectedProbeBlocked(onMount, onWrite);
  });

  it("keeps restricted content blocked through checking-to-forbidden confirmation", () => {
    seedFeatureSnapshot([{ id: "data_sources", access: "forbidden" }]);
    useAuthStore.setState({ status: "checking" });
    pathname = DATA_SOURCES_PATH;
    const onMount = vi.fn();
    const onWrite = vi.fn();

    render(
      <SettingsShell>
        <ProtectedProbe onMount={onMount} onWrite={onWrite} />
      </SettingsShell>,
    );

    expectProtectedProbeBlocked(onMount, onWrite);
    expect(replace).not.toHaveBeenCalled();

    act(() => {
      useAuthStore.setState({ status: "authenticated" });
    });

    expect(replace).toHaveBeenCalledWith("/console");
    expectProtectedProbeBlocked(onMount, onWrite);
  });

  it("keeps a trusted available snapshot mounted while refreshing capabilities", () => {
    seedFeatureSnapshot(["data_sources"]);
    useFeatureStore.setState({ status: "loading" });
    pathname = DATA_SOURCES_PATH;
    const onMount = vi.fn();
    const onWrite = vi.fn();

    render(
      <SettingsShell>
        <ProtectedProbe onMount={onMount} onWrite={onWrite} />
      </SettingsShell>,
    );

    expect(onMount).toHaveBeenCalledTimes(1);
    expect(replace).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "受限写操作" }));
    expect(onWrite).toHaveBeenCalledTimes(1);
  });

  it("keeps the trusted snapshot entry during a transient capability error", () => {
    seedFeatureSnapshot(["data_sources"]);
    useFeatureStore.setState({ status: "error", error: "network" });
    pathname = DATA_SOURCES_PATH;
    render(<SettingsShell>数据源页面内容</SettingsShell>);

    expect(screen.getByTestId("settings-nav-data-sources")).toBeTruthy();
    expect(screen.getByText("数据源页面内容")).toBeTruthy();
    expect(replace).not.toHaveBeenCalled();
  });

  it("waits for identity confirmation before mounting an available optional page", () => {
    seedFeatureSnapshot(["data_sources"]);
    useAuthStore.setState({ status: "checking" });
    pathname = DATA_SOURCES_PATH;
    render(<SettingsShell>数据源页面内容</SettingsShell>);

    expect(screen.getByTestId("settings-feature-loading").textContent).toContain(
      "正在确认身份状态",
    );
    expect(screen.queryByText("数据源页面内容")).toBeNull();
    expect(replace).not.toHaveBeenCalled();
  });

  it("ignores feature ids the frontend has no page for", () => {
    seedFeatureSnapshot(["future_module"]);
    render(<SettingsShell>content</SettingsShell>);

    expect(screen.queryByTestId("settings-nav-future_module")).toBeNull();
    expect(screen.queryByTestId("settings-nav-data-sources")).toBeNull();
    expect(screen.getAllByTestId(/^settings-nav-/).length).toBeGreaterThan(0);
  });

  it("shows the login guide instead of the protected page when authentication is required", () => {
    seedFeatureSnapshot([
      { id: "data_sources", access: "authentication_required" },
    ]);
    pathname = DATA_SOURCES_PATH;
    render(<SettingsShell>数据源页面内容</SettingsShell>);

    // 模块确实存在，因此菜单入口可见；内容区是登录引导而不是模块缺失提示。
    expect(screen.getByTestId("settings-nav-data-sources")).toBeTruthy();
    expect(screen.getByTestId("feature-login-prompt")).toBeTruthy();
    expect(screen.getByTestId("feature-login-button").textContent?.replace(/\s/g, "")).toBe(
      "登录",
    );
    expect(screen.queryByText("数据源页面内容")).toBeNull();
    expect(replace).not.toHaveBeenCalled();
  });

  it("hides a forbidden optional entry and safely leaves its page", () => {
    seedFeatureSnapshot([{ id: "data_sources", access: "forbidden" }]);
    pathname = DATA_SOURCES_PATH;
    render(<SettingsShell>数据源页面内容</SettingsShell>);

    expect(screen.queryByTestId("settings-nav-data-sources")).toBeNull();
    expect(replace).toHaveBeenCalledWith("/console");
    expect(screen.queryByText("数据源页面内容")).toBeNull();
    expect(screen.queryByTestId("feature-login-prompt")).toBeNull();
  });

  it("keeps the menu but shows a connection hint while a trusted snapshot is stale", () => {
    seedFeatureSnapshot(["data_sources"]);
    useFeatureStore.getState().markStale();
    pathname = DATA_SOURCES_PATH;
    render(<SettingsShell>数据源页面内容</SettingsShell>);

    expect(screen.getByTestId("settings-nav-data-sources")).toBeTruthy();
    expect(screen.getByTestId("settings-connection-stale").textContent).toContain(
      "连接已中断",
    );
    expect(screen.queryByText("数据源页面内容")).toBeNull();
    expect(replace).not.toHaveBeenCalled();
  });

  it("shows and allows data-sources in cloud mode only when personal capabilities are fresh and enabled", () => {
    seedFeatureSnapshot([{ id: "data_sources", access: "forbidden" }], "server_multi_user");
    const baseCaps = {
      deployment_mode: "server_multi_user" as const,
      trial_model: { available: false, paused: false },
      bangumi_sync: { available: true },
      personal_background_learning: { available: false },
      mcp_dynamic_registration: { available: false },
      web_retrieval: { available: false, billing_mode: "user_self_billed" as const },
      conversation_retention_days: 14,
    };
    useFeatureStore.setState({
      status: "ready",
      snapshot: {
        ...useFeatureStore.getState().snapshot!,
        capabilities: { ...baseCaps, personal_tmdb: true, personal_bangumi: false },
      },
    });
    pathname = DATA_SOURCES_PATH;
    const { rerender, unmount } = render(<SettingsShell>云端个人数据源</SettingsShell>);
    expect(screen.getByTestId("settings-nav-data-sources")).toBeTruthy();
    expect(screen.getByTestId("settings-nav-mobile-data-sources")).toBeTruthy();
    expect(screen.getByText("云端个人数据源")).toBeTruthy();
    expect(replace).not.toHaveBeenCalled();

    // When stale, hide nav entry and block content without premature redirect.
    act(() => {
      useFeatureStore.getState().markStale();
    });
    rerender(<SettingsShell>云端个人数据源</SettingsShell>);
    expect(screen.queryByTestId("settings-nav-data-sources")).toBeNull();
    expect(screen.getByTestId("settings-connection-stale")).toBeTruthy();
    expect(screen.queryByText("云端个人数据源")).toBeNull();
    expect(replace).not.toHaveBeenCalled();
    unmount();

    // When both personal capabilities are false, hide entry and redirect away.
    useFeatureStore.setState({
      status: "ready",
      snapshot: {
        ...useFeatureStore.getState().snapshot!,
        stale: false,
        capabilities: { ...baseCaps, personal_tmdb: false, personal_bangumi: false },
      },
    });
    render(<SettingsShell>云端个人数据源</SettingsShell>);
    expect(screen.queryByTestId("settings-nav-data-sources")).toBeNull();
    expect(screen.queryByText("云端个人数据源")).toBeNull();
    expect(replace).toHaveBeenCalledWith("/console");
  });
});
