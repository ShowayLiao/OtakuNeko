"use client";

import { Clapperboard, Server } from "lucide-react";

/**
 * F1 — MCP 服务图标：后端给出同源路径或 https URL 时使用，否则按来源回退到
 * 内置（Clapperboard）/第三方（Server）图标。
 *
 * 只接收结构化的 icon/origin 字段，不导入领域类型，避免表现层依赖业务模块。
 */
export interface ServerIconServer {
  icon?: string | null;
  origin?: string;
}

export interface ServerIconProps {
  server: ServerIconServer;
  /** 图标边长（px），默认 22（列表卡片）。 */
  size?: number;
}

export function ServerIcon({ server, size = 22 }: ServerIconProps) {
  if (server.icon) {
    return (
      <img
        src={server.icon}
        alt=""
        width={size}
        height={size}
        style={{ width: size, height: size, display: "block", flexShrink: 0, objectFit: "contain" }}
      />
    );
  }
  return server.origin === "builtin" ? (
    <Clapperboard size={size} aria-hidden="true" />
  ) : (
    <Server size={size} aria-hidden="true" />
  );
}
