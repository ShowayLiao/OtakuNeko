"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { theme } from "antd";
import { ArrowLeft } from "lucide-react";
import { NekoWordmark } from "@/components/brand";
import { Header } from "@/components/header/Header";
import { ConsoleEmptyHint } from "@/features/AIConsole/ConsolePage";
import { useAuthStore } from "@/stores/useAuthStore";
import { useFeatureStore } from "@/stores/useFeatureStore";
import { SettingsPawsCat } from "./components/SettingsPawsCat";
import { FeatureLoginPrompt } from "./FeatureLoginPrompt";
import {
  activeSettingsSection,
  hasCloudPersonalDataSources,
  requiredDeploymentScopesForPath,
  requiredFeatureForPath,
  SETTINGS_ROOT,
  settingsGroups,
  visibleSettingsGroups,
  type SettingsSection,
} from "./nav";
import styles from "./SettingsShell.module.css";

/** 03-Paws.svg 单轮动画时长（秒），用于播放结束后回归静止态。 */
const PAWS_CYCLE_MS = 4500;

/**
 * 自定义设置壳层：共享顶部 Header + 5 分组侧栏导航（约 220px）+ 主内容区。
 *
 * - 顶栏：左侧 NekoMeow 动态字标 + 细分隔线 + 「设置」；右侧「返回对话」与账号入口。
 * - 桌面侧栏选中态：浅主题色圆角底 + 加深文字与线性图标 + `03-Paws.svg` 趴趴猫
 *   （前爪跨选中栏底边约 4px；默认静止，悬停/键盘聚焦播放最多一轮，尊重减少动态效果）。
 * - 移动端保持单行可横滑 `settings-mobile-nav`，不渲染分组标题、不可用占位或小猫装饰，
 *   兼容既有 R01 紧凑布局守卫。
 *
 * 注意：导航项的 text-* / bg-* 颜色 utility 及 CSS Module 需保留 `!important`
 * 覆盖 antd 未分层的 `:where(.css-...) a { color: ... }` 规则。
 */

function usePrefersReducedMotion(): boolean {
  const [reduced, setReduced] = useState(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
      return false;
    }
    return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  });

  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
      return;
    }
    const query = window.matchMedia("(prefers-reduced-motion: reduce)");
    const sync = () => setReduced(query.matches);
    sync();
    query.addEventListener?.("change", sync);
    return () => query.removeEventListener?.("change", sync);
  }, []);

  return reduced;
}

function mobileNavItemClass(active: boolean) {
  return `transition-[color,background-color] duration-[var(--ds-motion-fast)] ease-[var(--ds-ease-standard)] focus-visible:outline-2 focus-visible:outline-offset-2 ${
    active
      ? styles.mobileNavItemActive
      : "text-[var(--text-secondary)]! hover:bg-(--surface-hover)! hover:text-[var(--text-primary)]!"
  }`;
}

function DesktopNavItem({
  section,
  active,
  reducedMotion,
}: {
  section: SettingsSection;
  active: boolean;
  reducedMotion: boolean;
}) {
  const { token } = theme.useToken();
  const [hovered, setHovered] = useState(false);
  const [focused, setFocused] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [playKey, setPlayKey] = useState(0);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const Icon = section.icon;
  // 预留右侧小猫宽度（right 15px + width 30px），切换栏目时文字不抖动、不挤压。
  const baseClass = `flex items-center gap-2.5 pl-3 pr-[50px] ${styles.navItem}`;

  const clearTimer = () => {
    if (timerRef.current !== null) {
      clearTimeout(timerRef.current);
      timerRef.current = null;
    }
  };

  useEffect(() => {
    return () => clearTimer();
  }, []);

  useEffect(() => {
    if (!active || reducedMotion) {
      clearTimer();
    }
  }, [active, reducedMotion]);

  const isPlaying = active && !reducedMotion && playing;

  const startOnce = () => {
    if (!active || reducedMotion) return;
    clearTimer();
    setPlayKey((value) => value + 1);
    setPlaying(true);
    timerRef.current = setTimeout(() => {
      setPlaying(false);
      timerRef.current = null;
    }, PAWS_CYCLE_MS);
  };

  const stopIfIdle = (nextHovered: boolean, nextFocused: boolean) => {
    if (!nextHovered && !nextFocused) {
      clearTimer();
      setPlaying(false);
    }
  };

  if (section.availability === "unavailable" || !section.href) {
    return (
      <span
        aria-disabled="true"
        data-testid={`settings-nav-${section.id}`}
        title="暂未开放"
        className={`${baseClass} cursor-not-allowed ${styles.navItemDisabled}`}
        style={{ color: token.colorTextQuaternary }}
      >
        <Icon size={16} aria-hidden="true" className="shrink-0" />
        <span className="min-w-0 truncate">{section.label}</span>
      </span>
    );
  }

  return (
    <Link
      href={section.href}
      aria-current={active ? "page" : undefined}
      data-testid={`settings-nav-${section.id}`}
      className={`${baseClass} transition-[color,background-color] duration-[var(--ds-motion-fast)] ease-[var(--ds-ease-standard)] focus-visible:outline-2 focus-visible:outline-offset-2 ${
        active ? styles.navItemActive : styles.navItemIdle
      }`}
      onMouseEnter={() => {
        setHovered(true);
        startOnce();
      }}
      onMouseLeave={() => {
        setHovered(false);
        stopIfIdle(false, focused);
      }}
      onFocus={() => {
        setFocused(true);
        startOnce();
      }}
      onBlur={() => {
        setFocused(false);
        stopIfIdle(hovered, false);
      }}
    >
      <Icon size={16} aria-hidden="true" className="shrink-0" />
      <span className="min-w-0 truncate">{section.label}</span>
      {active && (
        <SettingsPawsCat
          playing={isPlaying}
          playKey={playKey}
          reducedMotion={reducedMotion}
          className={styles.pawsCat}
        />
      )}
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
      className={`${baseClass} ${mobileNavItemClass(active)}`}
    >
      <Icon size={14} aria-hidden="true" />
      <span>{section.label}</span>
    </Link>
  );
}

export function SettingsShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const activeSection = activeSettingsSection(pathname);
  const mobileNavRef = useRef<HTMLElement | null>(null);
  const reducedMotion = usePrefersReducedMotion();

  const status = useFeatureStore((state) => state.status);
  const snapshot = useFeatureStore((state) => state.snapshot);
  const authStatus = useAuthStore((state) => state.status);
  const authIdentityMode = useAuthStore((state) => state.identityMode);

  const requiredFeature = requiredFeatureForPath(pathname);
  const requiredDeploymentScopes = requiredDeploymentScopesForPath(pathname);
  const deploymentMode =
    (snapshot && !snapshot.stale ? snapshot.capabilities?.deployment_mode : null) ??
    authIdentityMode ??
    null;
  const cloudPersonalSources = hasCloudPersonalDataSources(snapshot);
  // Derive from the reactive snapshot instead of calling the store method:
  // its stable identity lets the compiler cache the initial null while the
  // feature snapshot is still loading, so a delayed snapshot would redirect a
  // protected route to the fallback settings page.
  const featureAccess = requiredFeature
    ? (snapshot?.byId.get(requiredFeature)?.access ?? null)
    : null;
  const webOff = snapshot?.capabilities?.web_retrieval.available === false;
  const navigationGroups = visibleSettingsGroups(
    settingsGroups,
    (id) => snapshot?.byId.get(id)?.access ?? null,
    deploymentMode,
    cloudPersonalSources,
  ).map((group) => ({
    ...group,
    sections: group.sections.map((section) =>
      webOff && section.id === "web-retrieval"
        ? { ...section, availability: "unavailable" as const }
        : section,
    ),
  }));
  const blocked = webOff && pathname === "/console/settings/web-retrieval";
  const scopeUnknown =
    requiredDeploymentScopes !== null && deploymentMode === null;
  const scopeForbidden =
    requiredDeploymentScopes !== null &&
    deploymentMode !== null &&
    !requiredDeploymentScopes.includes(deploymentMode);

  // Feature Guard：能力/身份确认前不挂载页面；确认不可发现或无权访问时安全回退。
  const isOptionalRoute = requiredFeature !== null;
  const cloudPersonalDataSourcesRoute =
    requiredFeature === "data_sources" && cloudPersonalSources;
  const confirmedSnapshot =
    authStatus === "authenticated" &&
    status === "ready" &&
    snapshot !== null &&
    !snapshot.stale;
  const confirmedAbsent =
    isOptionalRoute &&
    !cloudPersonalDataSourcesRoute &&
    confirmedSnapshot &&
    featureAccess === null;
  const confirmedForbidden =
    isOptionalRoute &&
    !cloudPersonalDataSourcesRoute &&
    confirmedSnapshot &&
    featureAccess === "forbidden";
  const shouldLeave =
    blocked || scopeForbidden || confirmedAbsent || confirmedForbidden;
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
  if (scopeForbidden) {
    content = (
      <ConsoleEmptyHint testId="settings-feature-loading">
        该页面仅在云端多用户模式下提供，正在返回设置首页…
      </ConsoleEmptyHint>
    );
  } else if (scopeUnknown) {
    content = (
      <ConsoleEmptyHint testId="settings-feature-loading">
        {status === "error"
          ? "暂时无法确认当前部署模式。"
          : "正在确认部署模式…"}
      </ConsoleEmptyHint>
    );
  } else if (isOptionalRoute) {
    if (cloudPersonalDataSourcesRoute || featureAccess === "available") {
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
    } else if (
      snapshotStale &&
      requiredFeature === "data_sources" &&
      snapshot?.capabilities?.deployment_mode === "server_multi_user" &&
      (snapshot.capabilities.personal_tmdb === true ||
        snapshot.capabilities.personal_bangumi === true)
    ) {
      content = (
        <ConsoleEmptyHint testId="settings-connection-stale">
          连接已中断，正在等待后端恢复…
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
    <div className={`flex h-full min-h-0 w-full flex-col ${styles.shell}`}>
      <Header
        leftArea={
          <div className="flex min-w-0 items-center gap-2.5">
            <NekoWordmark
              height={20}
              play={reducedMotion ? "still" : "loop"}
              decorative
              className="hidden shrink-0 sm:inline-flex"
            />
            <span
              aria-hidden="true"
              className="hidden h-4 w-px shrink-0 sm:block"
              style={{ background: "var(--ds-border-subtle)" }}
            />
            {/* 页面自身的标题由各设置页面渲染；工具栏标题不是标题层级。 */}
            <span
              data-testid="settings-shell-title"
              className="truncate text-[16px] font-semibold tracking-tight md:text-[17px]"
              style={{ color: "var(--ds-text-primary)" }}
            >
              设置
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
          className={`hidden shrink-0 flex-col gap-5 overflow-y-auto border-r p-3 md:flex ${styles.sidebar}`}
        >
          {navigationGroups.map((group) => (
            <div key={group.id}>
              <p
                className="mb-1 px-3 text-[12px] font-medium"
                style={{ color: "var(--text-secondary)" }}
              >
                {group.label}
              </p>
              <div className="flex flex-col gap-1">
                {group.sections.map((section) => (
                  <DesktopNavItem
                    key={section.id}
                    section={section}
                    active={section.id === activeSection}
                    reducedMotion={reducedMotion}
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
            className={`flex shrink-0 items-center gap-1 overflow-x-auto border-b px-3 py-1.5 md:hidden ${styles.mobileNav}`}
          >
            {/* Compact mobile rail: one scrollable row of reachable destinations.
                Disabled items stay out of the compact mobile rail. */}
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
