"use client";

import type { ReactNode } from "react";
import { usePathname } from "next/navigation";
import { theme } from "antd";
import { History, Menu, Plus } from "lucide-react";
import User from "./User";
import { useMobileNavigation } from "@/features/MobileNavigation";

interface HeaderProps {
  leftArea?: ReactNode;
  centerArea?: ReactNode;
  /** 右侧区域，渲染在用户头像之前；用于页面级操作入口。传入后右侧区域按内容自适应宽度。 */
  rightArea?: ReactNode;
  className?: string;
  onOpenChatHistory?: (trigger: HTMLButtonElement) => void;
  onCreateNewChat?: () => void;
}

export const Header = ({
  leftArea,
  centerArea,
  rightArea,
  className = "",
  onOpenChatHistory,
  onCreateNewChat,
}: HeaderProps) => {
  const { token } = theme.useToken();
  const pathname = usePathname();
  const { openDrawer } = useMobileNavigation();
  const isChatRoute = pathname === "/" || pathname?.includes("/chat");

  return (
    <div
      className={`w-full shrink-0 border-b border-gray-100 bg-white/50 backdrop-blur-md dark:border-gray-800 ${className}`}
      style={{
        borderBottom: `1px solid ${token.colorSplit}`,
        background: `rgba(${parseInt(token.colorBgContainer.slice(1, 3), 16)}, ${parseInt(token.colorBgContainer.slice(3, 5), 16)}, ${parseInt(token.colorBgContainer.slice(5, 7), 16)}, 0.8)`,
        backdropFilter: "saturate(180%) blur(10px)",
        zIndex: 50,
      }}
    >
      <div className="flex min-h-16 flex-wrap items-center justify-between gap-x-3 px-3 md:h-16 md:flex-nowrap md:gap-3 md:px-4">
        <div className="order-1 flex min-w-0 flex-1 items-center gap-1 md:min-w-48 md:flex-none md:gap-3">
          <button
            type="button"
            aria-label="打开导航菜单"
            className="flex h-11 w-11 flex-none items-center justify-center rounded-lg md:hidden"
            title="打开导航菜单"
            onClick={(event) => openDrawer(event.currentTarget)}
          >
            <Menu size={20} aria-hidden="true" />
          </button>
          {isChatRoute && onOpenChatHistory && (
            <button
              type="button"
              aria-label="打开会话历史"
              title="打开会话历史"
              className="flex h-11 w-11 flex-none items-center justify-center rounded-lg md:hidden"
              onClick={(event) => onOpenChatHistory(event.currentTarget)}
            >
              <History size={20} aria-hidden="true" />
            </button>
          )}
          <div className="min-w-0">{leftArea}</div>
        </div>

        {centerArea && (
          <div className="order-3 min-w-0 basis-full overflow-x-auto pb-2 md:order-2 md:flex md:basis-auto md:flex-1 md:justify-center md:overflow-visible md:pb-0">
            {centerArea}
          </div>
        )}

        <div
          className={`order-2 flex flex-none items-center justify-end gap-1 md:order-3 md:gap-2 ${
            rightArea ? "md:w-auto" : "md:w-48"
          }`}
        >
          {isChatRoute && onCreateNewChat && (
            <button
              type="button"
              aria-label="新建聊天"
              title="新建聊天"
              className="flex h-11 w-11 items-center justify-center rounded-lg md:hidden"
              onClick={onCreateNewChat}
            >
              <Plus size={20} aria-hidden="true" />
            </button>
          )}
          {rightArea}
          <User />
        </div>
      </div>
    </div>
  );
};
