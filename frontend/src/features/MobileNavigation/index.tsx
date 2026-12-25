"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { usePathname, useRouter } from "next/navigation";
import { Drawer, theme } from "antd";
import {
  CalendarDays,
  Grid,
  MessageSquare,
  PanelLeftClose,
  Settings,
} from "lucide-react";
import { SETTINGS_APPEARANCE_PATH } from "@/features/Settings/nav";
import { useMobileLayout } from "@/hooks/useMobileLayout";

type MobileNavigationContextValue = {
  openDrawer: (trigger?: HTMLButtonElement) => void;
  closeDrawer: () => void;
};

const MobileNavigationContext = createContext<MobileNavigationContextValue>({
  openDrawer: () => {},
  closeDrawer: () => {},
});

const routes = [
  { href: "/", label: "AI 对话", icon: MessageSquare },
  { href: "/collections", label: "我的收藏", icon: Grid },
  {
    href: "/Timetable",
    label: "周计划",
    icon: CalendarDays,
  },
  { href: SETTINGS_APPEARANCE_PATH, label: "设置", icon: Settings },
];

export function useMobileNavigation() {
  return useContext(MobileNavigationContext);
}

export function MobileNavigationProvider({
  children,
}: {
  children: ReactNode;
}) {
  const [isOpen, setIsOpen] = useState(false);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const pathname = usePathname();
  const router = useRouter();
  const isMobile = useMobileLayout();
  const { token } = theme.useToken();

  const openDrawer = useCallback((trigger?: HTMLButtonElement) => {
    triggerRef.current = trigger ?? null;
    setIsOpen(true);
  }, []);

  const closeDrawer = useCallback(() => {
    setIsOpen(false);
    requestAnimationFrame(() => {
      if (triggerRef.current?.isConnected)
        triggerRef.current.focus({ preventScroll: true });
    });
  }, []);

  const contextValue = useMemo(
    () => ({ openDrawer, closeDrawer }),
    [closeDrawer, openDrawer],
  );

  useEffect(() => {
    const frame = requestAnimationFrame(closeDrawer);
    return () => cancelAnimationFrame(frame);
  }, [pathname, isMobile, closeDrawer]);

  const prefetchedRoutes = useRef(new Set<string>());
  const prefetchRoute = useCallback(
    (href: string) => {
      if (pathname === href || prefetchedRoutes.current.has(href)) return;
      prefetchedRoutes.current.add(href);
      router.prefetch(href);
    },
    [pathname, router],
  );

  // Mobile browsers have no hover intent: prefetch the four small navigation
  // shells only after the user opens the drawer, never on initial page load.
  useEffect(() => {
    if (!isOpen || !isMobile) return;
    for (const route of routes) prefetchRoute(route.href);
  }, [isMobile, isOpen, prefetchRoute]);

  const handleNavigate = (href: string) => {
    closeDrawer();
    router.push(href);
  };

  const restoreTriggerFocus = (open: boolean) => {
    if (open) return;
    if (triggerRef.current?.isConnected) {
      requestAnimationFrame(() => {
        if (triggerRef.current?.isConnected) triggerRef.current.focus();
      });
    }
  };

  return (
    <MobileNavigationContext.Provider value={contextValue}>
      {children}
      <Drawer
        aria-label="导航菜单"
        placement="left"
        open={isOpen && isMobile}
        onClose={closeDrawer}
        afterOpenChange={restoreTriggerFocus}
        focusable={{ focusTriggerAfterClose: false }}
        keyboard
        mask={{ closable: true }}
        closable={false}
        size={76}
        destroyOnHidden
        styles={{
          body: {
            display: "flex",
            flex: "1 1 auto",
            flexDirection: "column",
            minHeight: 0,
            padding: 0,
            overflow: "hidden",
          },
        }}
      >
        <div className="flex h-14 flex-none items-center justify-center">
          <button
            type="button"
            aria-label="关闭导航菜单"
            title="关闭导航菜单"
            className="flex h-11 w-11 items-center justify-center rounded-lg transition-colors hover:bg-[var(--lobe-color-fill-tertiary)] focus-visible:outline-2 focus-visible:outline-offset-2"
            style={{ color: token.colorTextSecondary }}
            onClick={closeDrawer}
          >
            <PanelLeftClose size={20} aria-hidden="true" />
          </button>
        </div>
        <nav
          aria-label="主导航"
          className="flex min-h-0 flex-1 flex-col gap-1 overflow-y-auto overscroll-contain p-2"
        >
          {routes.map(({ href, label, icon: Icon }) => {
            const isSettings = href === SETTINGS_APPEARANCE_PATH;
            const active = isSettings
              ? Boolean(
                  pathname?.startsWith("/console") ||
                    pathname?.startsWith("/settings"),
                )
              : pathname === href;
            return (
              <button
                key={href}
                type="button"
                aria-current={active ? "page" : undefined}
                aria-label={label}
                title={label}
                onPointerEnter={() => prefetchRoute(href)}
                onFocus={() => prefetchRoute(href)}
                className="flex min-h-14 w-full min-w-0 flex-col items-center justify-center rounded-lg px-0.5 text-xs focus-visible:outline-2 focus-visible:outline-offset-2"
                style={{
                  marginTop: isSettings ? "auto" : undefined,
                  color: active ? token.colorPrimary : token.colorText,
                  background: active ? token.colorPrimaryBg : "transparent",
                }}
                onClick={() => handleNavigate(href)}
              >
                <Icon size={20} aria-hidden="true" />
              </button>
            );
          })}
        </nav>
      </Drawer>
    </MobileNavigationContext.Provider>
  );
}
