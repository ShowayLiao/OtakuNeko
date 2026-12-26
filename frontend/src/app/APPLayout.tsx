"use client";

import { ReactNode, useEffect, useSyncExternalStore } from "react";
import { usePathname } from "next/navigation";
import { DesktopSidebar } from "@/features/Sidebar";
import { OnboardingChecklist } from "@/features/Onboarding/OnboardingChecklist";
import { MediaDetailHost } from "@/components/media/MediaDetailHost";
import { OfflineBanner } from "@/components/ui/OfflineBanner";
import { ChatNavigationProvider } from "@/features/ChatNavigation";
import { GlobalEventsProvider } from "@/features/GlobalEvents";
import { MobileNavigationProvider } from "@/features/MobileNavigation";
import { UNAUTHORIZED_EVENT } from "@/services/v2/http";
import { resetSettingsRequestCache } from "@/services/v2/settings";
import { dashboardService } from "@/services/dashboard";
import { useAuthStore } from "@/stores/useAuthStore";
import { useConnectionStore } from "@/stores/useConnectionStore";
import { useFeatureStore } from "@/stores/useFeatureStore";
import { useTrialStore } from "@/stores/useTrialStore";
import { theme } from "antd";
import { ToastHost } from "@lobehub/ui";

const subscribeVisualViewport = (onChange: () => void) => {
  window.visualViewport?.addEventListener("resize", onChange);
  window.visualViewport?.addEventListener("scroll", onChange);
  return () => {
    window.visualViewport?.removeEventListener("resize", onChange);
    window.visualViewport?.removeEventListener("scroll", onChange);
  };
};
const getVisualViewport = () => {
  const viewport = window.visualViewport;
  // Browser zoom should retain the layout viewport and allow normal panning.
  return viewport && viewport.scale === 1
    ? `${viewport.height}:${viewport.offsetTop}`
    : "";
};
const getServerViewport = () => "";
export interface APPLayoutProps {
  children: ReactNode;
  className?: string;
  maxWidth?: "sm" | "md" | "lg" | "xl" | "2xl" | "full";
  padding?: "none" | "sm" | "md" | "lg";
}

export const APPLayout = ({
  children,
  className,
  maxWidth = "xl",
  padding = "md",
}: APPLayoutProps) => {
  const pathname = usePathname();
  const identityMode = useAuthStore((state) => state.identityMode);
  const user = useAuthStore((state) => state.user);
  const hideCloudGuestNav = identityMode === "server_multi_user" && !user;
  const visualViewport = useSyncExternalStore(
    subscribeVisualViewport,
    getVisualViewport,
    getServerViewport,
  );
  const chatPage = pathname === "/" || pathname?.includes("/chat");
  const [visibleHeight, visibleTop] = visualViewport.split(":").map(Number);
  const followVisualViewport = chatPage && visibleHeight > 0;
  const { token } = theme.useToken();

  // 统一生命周期编排：连接 → 身份 → 能力快照。基础 UI 不被这些步骤阻塞。
  useEffect(() => {
    const connection = useConnectionStore.getState();
    connection.start();
    let disposed = false;
    // Identity mode comes from `/auth/bootstrap` inside ensureLoaded before
    // `/me` or any capability snapshot endpoint is requested.
    const initialize = async () => {
      try {
        await useAuthStore.getState().ensureLoaded();
      } catch {
        // Auth store publishes its own error state; only a confirmed mode proceeds.
      }
      // Never call capability endpoints before `/auth/bootstrap` confirmed the mode.
      if (!disposed && useAuthStore.getState().identityMode !== null) {
        await useFeatureStore.getState().load();
        void useTrialStore.getState().load();
      }
    };
    void initialize();

    const refreshAfterReconnect = async () => {
      try {
        await useAuthStore.getState().refresh();
      } catch {
        // Auth store publishes its own error state; only a confirmed mode refreshes capabilities.
      }
      if (!disposed && useAuthStore.getState().identityMode !== null) {
        await useFeatureStore.getState().refresh();
        void useTrialStore.getState().refresh();
      }
    };

    const unsubscribeConnection = useConnectionStore.subscribe((state, previous) => {
      if (state.eventSeq === previous.eventSeq) return;
      switch (state.event) {
        case "disconnected":
          // 断连时保留可信菜单快照，但标记为待确认。
          useFeatureStore.getState().markStale();
          break;
        case "connected":
          // 实例变化/地址切换由快照键自动隔离，refresh 不会继承旧后端结果。
          void useFeatureStore.getState().refresh();
          // 首次连接时挂载已调用 ensureLoaded()；仅在空闲或失败态补发 /me，避免冷启动重复请求。
          {
            const auth = useAuthStore.getState();
            if (!auth.status || auth.status === "idle" || auth.status === "error") {
              void auth.refresh();
            }
          }
          break;
        case "reconnected":
        case "backend_changed":
        case "backend_restarted":
          // 实例变化/地址切换由快照键自动隔离，refresh 不会继承旧后端结果。
          // 连接恢复后重新确认身份：后端短暂不可用时 /me 失败留下的 error 状态
          // 不能一直卡住功能页（refresh 会复用进行中的请求，不会重复发）。
          // Identity is re-confirmed before refreshing capability snapshots.
          void refreshAfterReconnect();
          break;
        default:
          break;
      }
    });

    const unsubscribeAuth = useAuthStore.subscribe((state, previous) => {
      if (state.identityEpoch === previous.identityEpoch) return;
      resetSettingsRequestCache();
      dashboardService.invalidateStats();
      useFeatureStore.getState().reset();
      useTrialStore.getState().reset();
      void useFeatureStore
        .getState()
        .load()
        .then(() => useTrialStore.getState().load());
    });

    // 应用级 401：确认会话失效后统一失效身份与能力快照；旧身份的迟到 401
    // 由 Auth Store 的重新确认逻辑忽略。
    const handleUnauthorized = () => {
      void useAuthStore.getState().handleUnauthorized();
    };
    window.addEventListener(UNAUTHORIZED_EVENT, handleUnauthorized);

    return () => {
      disposed = true;
      window.removeEventListener(UNAUTHORIZED_EVENT, handleUnauthorized);
      unsubscribeAuth();
      unsubscribeConnection();
      useConnectionStore.getState().stop();
    };
  }, []);

  const isFullScreenPage =
    pathname === "/" ||
    pathname?.includes("/chat") ||
    pathname === "/collections" ||
    pathname === "/Timetable" ||
    pathname === "/settings" ||
    pathname?.startsWith("/console");

  const paddingMap: Record<string, string> = {
    none: "0",
    sm: "16px",
    md: "24px",
    lg: "32px",
  };

  const maxWidthMap: Record<string, string> = {
    sm: "384px",
    md: "448px",
    lg: "512px",
    xl: "576px",
    "2xl": "672px",
    full: "100%",
  };

  const contentStyle = {
    width: "100%",
    maxWidth: maxWidthMap[maxWidth] || "576px",
    padding: paddingMap[padding] || "24px",
    margin: "0 auto",
  };

  return (
    <ChatNavigationProvider>
      <GlobalEventsProvider>
        <MobileNavigationProvider>
        <div
          style={{
            position: "fixed",
            top: followVisualViewport ? visibleTop : 0,
            left: 0,
            width: "100vw",
            height: followVisualViewport ? visibleHeight : "100dvh",
            display: "flex",
            flexDirection: "row",
            overflow: "hidden",
            background: "var(--surface-main)",
            color: token.colorTextBase,
          }}
        >
          {!hideCloudGuestNav && (
            <div className="hidden h-full shrink-0 md:block">
              <DesktopSidebar />
            </div>
          )}

          <div
            style={{
              flex: 1,
              display: "flex",
              flexDirection: "column",
              height: "100%",
              position: "relative",
              minWidth: 0,
            }}
          >
            <main
              style={{
                flex: 1,
                display: "flex",
                flexDirection: "column",
                position: "relative",
                overflow: "hidden",
                minHeight: 0,
              }}
            >
              {pathname !== "/" && <OfflineBanner />}
              {isFullScreenPage ? (
                <div
                  style={{
                    flex: 1,
                    display: "flex",
                    flexDirection: "column",
                    height: "100%",
                  }}
                >
                  {children}
                </div>
              ) : (
                <div style={{ flex: 1, overflowY: "auto" }}>
                  <div style={contentStyle} className={className}>
                    {children}
                  </div>
                </div>
              )}
            </main>
          </div>
          <ToastHost />
          <MediaDetailHost />
          <OnboardingChecklist />
        </div>
        </MobileNavigationProvider>
      </GlobalEventsProvider>
    </ChatNavigationProvider>
  );
};

export default APPLayout;
