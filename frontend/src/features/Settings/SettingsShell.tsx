"use client";

import { useEffect, useRef, type ReactNode } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { theme } from "antd";
import { ArrowLeft, Settings2 } from "lucide-react";
import { Header } from "@/components/header/Header";
import { ConsoleEmptyHint } from "@/features/AIConsole/ConsolePage";
import { useAuthStore } from "@/stores/useAuthStore";
import { useFeatureStore } from "@/stores/useFeatureStore";
import { FeatureLoginPrompt } from "./FeatureLoginPrompt";
import {
  activeSettingsSection,
  requiredFeatureForPath,
  SETTINGS_ROOT,
  settingsGroups,
  visibleSettingsGroups,
  type SettingsSection,
} from "./nav";

/**
 * 自定义设置壳层：共享顶部 Header + 二级导航 + 主内容区。
 *
 * 顶部复用全局 Header 组件（与「我的收藏」等页面一致），标题与图标取主题色；
 * 二级导航与内容区分别读 surface-sidebar / surface-main，深色模式由根节点
 * data-appearance 驱动同一批 token，页面内部不再自行铺大面积背景。
 *
 * 注意：导航项的 text-* / bg-* 颜色 utility 必须带 `!`（important）。antd
 * 注入的 `:where(.css-...) a { color: var(--ant-color-link) }` 及链接的
 * `background-color: transparent` 是未分层样式，而 Tailwind utilities 位于
 * @layer 内；未分层规则优先于分层规则，否则链接会变成主题色、选中底色不生效。
 */

function navItemClass(active: boolean) {
  return `transition-[color,background-color,box-shadow] duration-[var(--ds-motion-fast)] ease-[var(--ds-ease-standard)] focus-visible:outline-2 focus-visible:outline-offset-2 ${
    active
      ? "bg-(--surface-selected)! font-medium text-[var(--text-primary)]! shadow-[var(--shadow-selected)]"
      : "text-[var(--text-secondary)]! hover:bg-(--surface-hover)! hover:text-[var(--text-primary)]!"
  }`;
}

function DesktopNavItem({
  section,
  active,
}: {
  section: SettingsSection;
  active: boolean;
}) {
  const { token } = theme.useToken();
  const Icon = section.icon;
  const baseClass =
    "flex min-h-9 items-center gap-2.5 rounded-[10px] px-3 text-sm";

  if (section.availability === "unavailable" || !section.href) {
    return (
      <span
        aria-disabled="true"
        data-testid={`settings-nav-${section.id}`}
        title="暂未开放"
        className={`${baseClass} cursor-not-allowed`}
        style={{ color: token.colorTextQuaternary }}
      >
        <Icon size={16} aria-hidden="true" />
        <span className="min-w-0 truncate">{section.label}</span>
      </span>
    );
  }

  return (
    <Link
      href={section.href}
      aria-current={active ? "page" : undefined}
      data-testid={`settings-nav-${section.id}`}
      className={`${baseClass} ${navItemClass(active)}`}
    >
      <Icon size={16} aria-hidden="true" />
      <span className="min-w-0 truncate">{section.label}</span>
    </Link>
  );
}

function MobileNavItem({
  section,
  active,
}: {
  section: SettingsSection;
  active: boolean;
}) {
  const { token } = theme.useToken();
  const Icon = section.icon;
  const baseClass =
    "inline-flex min-h-9 flex-none items-center gap-1.5 whitespace-nowrap rounded-lg px-3 text-[13px]";

  if (section.availability === "unavailable" || !section.href) {
    return (
      <span
        aria-disabled="true"
        data-testid={`settings-nav-mobile-${section.id}`}
        title="暂未开放"
        className={`${baseClass} cursor-not-allowed`}
        style={{ color: token.colorTextQuaternary }}
      >
        <Icon size={14} aria-hidden="true" />
        <span>{section.label}</span>
      </span>
    );
  }

  return (
    <Link
      href={section.href}
      aria-current={active ? "page" : undefined}
      data-testid={`settings-nav-mobile-${section.id}`}
      className={`${baseClass} ${navItemClass(active)}`}
    >
      <Icon size={14} aria-hidden="true" />
      <span>{section.label}</span>
    </Link>
  );
}

export function SettingsShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const { token } = theme.useToken();
  const activeSection = activeSettingsSection(pathname);
  const mobileNavRef = useRef<HTMLElement | null>(null);

  const status = useFeatureStore((state) => state.status);
  const snapshot = useFeatureStore((state) => state.snapshot);
  const getFeatureAccess = useFeatureStore((state) => state.getFeatureAccess);
  const authStatus = useAuthStore((state) => state.status);

  const requiredFeature = requiredFeatureForPath(pathname);
  // Derive from the reactive snapshot instead of calling the store method:
  // its stable identity lets the compiler cache the initial null while the
  // feature snapshot is still loading, so a delayed snapshot would redirect a
  // protected route to the fallback settings page.
  const featureAccess = requiredFeature
    ? (snapshot?.byId.get(requiredFeature)?.access ?? null)
    : null;
  const webOff = snapshot?.capabilities?.web_retrieval.available === false;
  const navigationGroups = visibleSettingsGroups(settingsGroups, getFeatureAccess).map(group=>({
    ...group, sections: group.sections.map(section=>webOff && section.id==="web-retrieval" ? {...section, availability:"unavailable" as const} : section)
  }));
  const blocked = webOff && pathname === "/console/settings/web-retrieval";

  // Feature Guard：能力/身份确认前不挂载页面；确认不可发现或无权访问时安全回退。
  const isOptionalRoute = requiredFeature !== null;
  const confirmedSnapshot =
    authStatus === "authenticated" &&
    status === "ready" &&
    snapshot !== null &&
    !snapshot.stale;
  const confirmedAbsent =
    isOptionalRoute && confirmedSnapshot && featureAccess === null;
  const confirmedForbidden =
    isOptionalRoute && confirmedSnapshot && featureAccess === "forbidden";
  const shouldLeave = blocked || confirmedAbsent || confirmedForbidden;
  const snapshotStale = snapshot?.stale === true;

  useEffect(() => {
    if (shouldLeave) router.replace(SETTINGS_ROOT);
  }, [shouldLeave, router]);

  // Keep the active mobile destination visible in the single-row rail without
  // touching window scroll or desktop navigation.
  useEffect(() => {
    const active = mobileNavRef.current?.querySelector<HTMLElement>(
      '[aria-current="page"]',
    );
    if (active && typeof active.scrollIntoView === "function") {
      active.scrollIntoView({ block: "nearest", inline: "center" });
    }
  }, [activeSection, pathname]);

  let content = blocked ? null : children;
  if (isOptionalRoute) {
    if (featureAccess === "available") {
      // 能力快照可用仍不等于身份已确认：先等 Auth Store 完成本机会话确认，
      // 避免页面在身份未确认时提前发送受保护业务请求。
      content = snapshotStale ? (
        <ConsoleEmptyHint testId="settings-connection-stale">
          连接已中断，正在等待后端恢复…
        </ConsoleEmptyHint>
      ) : authStatus === "authenticated" ? (
        children
      ) : (
        <ConsoleEmptyHint testId="settings-feature-loading">
          {authStatus === "error"
            ? "暂时无法确认身份状态。"
            : "正在确认身份状态…"}
        </ConsoleEmptyHint>
      );
    } else if (featureAccess === "authentication_required") {
      content = <FeatureLoginPrompt />;
    } else if (shouldLeave) {
      content = (
        <ConsoleEmptyHint testId="settings-feature-loading">
          该功能当前不可用，正在返回设置首页…
        </ConsoleEmptyHint>
      );
    } else {
      content = (
        <ConsoleEmptyHint testId="settings-feature-loading">
          {status === "error"
            ? "暂时无法确认该功能是否可用。"
            : "正在确认功能可用性…"}
        </ConsoleEmptyHint>
      );
    }
  }

  return (
    <div className="flex h-full min-h-0 w-full flex-col">
      <Header
        leftArea={
          <div className="flex min-w-0 items-center gap-2.5">
            <Settings2
              size={20}
              aria-hidden="true"
              className="hidden shrink-0 md:block"
              style={{ color: token.colorPrimaryText }}
            />
            {/* 页面自身的标题由各设置页面渲染；工具栏标题不是标题层级。 */}
            <span
              className="truncate text-lg font-bold font-sans tracking-tight md:text-xl"
              style={{ color: token.colorPrimaryText }}
            >
              自定义设置
            </span>
          </div>
        }
        rightArea={
          <button
            type="button"
            data-testid="settings-back-to-chat"
            aria-label="返回对话"
            title="返回对话"
            onClick={() => router.push("/")}
            className="inline-flex min-h-9 shrink-0 items-center gap-1.5 rounded-lg px-2 text-sm transition-colors hover:bg-(--surface-hover) focus-visible:outline-2 focus-visible:outline-offset-2"
            style={{ color: "var(--text-secondary)" }}
          >
            <ArrowLeft size={16} aria-hidden="true" />
            <span className="hidden sm:inline">返回对话</span>
          </button>
        }
      />

      <div className="flex min-h-0 flex-1">
        <nav
          aria-label="设置导航"
          className="hidden w-52 shrink-0 flex-col gap-5 overflow-y-auto border-r p-3 md:flex"
          style={{
            borderColor: "var(--border-subtle)",
            background: "var(--surface-sidebar)",
          }}
        >
          {navigationGroups.map((group) => (
            <div key={group.id}>
              <p
                className="mb-1 px-3 text-xs"
                style={{ color: "var(--text-secondary)" }}
              >
                {group.label}
              </p>
              <div className="flex flex-col gap-0.5">
                {group.sections.map((section) => (
                  <DesktopNavItem
                    key={section.id}
                    section={section}
                    active={section.id === activeSection}
                  />
                ))}
              </div>
            </div>
          ))}
        </nav>

        <div className="flex min-h-0 min-w-0 flex-1 flex-col">
          <nav
            ref={mobileNavRef}
            aria-label="设置导航"
            data-testid="settings-mobile-nav"
            className="flex shrink-0 items-center gap-1 overflow-x-auto border-b px-3 py-1.5 md:hidden"
            style={{
              borderColor: "var(--border-subtle)",
              background: "var(--surface-sidebar)",
              scrollbarWidth: "none",
              maskImage:
                "linear-gradient(to right, transparent 0, black 18px, black calc(100% - 18px), transparent 100%)",
            }}
          >
            {/* Compact mobile rail: one scrollable row of reachable destinations.
                Unimplemented placeholders stay on the spacious desktop sidebar. */}
            {navigationGroups
              .flatMap((group) => group.sections)
              .filter((section) => section.availability === "available" && section.href)
              .map((section) => (
                <MobileNavItem
                  key={section.id}
                  section={section}
                  active={section.id === activeSection}
                />
              ))}
          </nav>

          <main
            className="min-h-0 flex-1"
            style={{ background: "var(--surface-main)" }}
          >
            {content}
          </main>
        </div>
      </div>
    </div>
  );
}
