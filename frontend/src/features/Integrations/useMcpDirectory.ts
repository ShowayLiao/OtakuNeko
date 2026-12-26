"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import {
  mcpService,
  type McpCatalogServerView,
  type McpDirectoryView,
  type McpPageSectionView,
} from "@/services/v2/mcp";

import { readSafeMcpSectionFromWindow } from "./dataSourceReturnNav";
import { resolveSections } from "./mcpDetailText";
import { useWindowRefresh } from "./useWindowRefresh";

export interface McpDirectoryState {
  directory: McpDirectoryView | null;
  loading: boolean;
  error: string | null;
  server: McpCatalogServerView | null;
  sections: McpPageSectionView[];
  activeSection: McpPageSectionView | null;
  activeSectionId: string | null;
  /** 目录刷新时递增，驱动已打开的资源页签重新读取。 */
  refreshToken: number;
  setActiveSectionId: (id: string) => void;
  refreshDirectory: () => void;
  retryDirectory: () => void;
  updateAgentEnabled: (enabled: boolean) => void;
}

/**
 * 读取后端 MCP 目录并按 serverId 选服务；页面可见时静默刷新目录，
 * 已打开的资源页签通过 refreshToken 重新读取。请求用递增 ID 丢弃过期响应。
 */
export function useMcpDirectory(serverId: string): McpDirectoryState {
  const [directory, setDirectory] = useState<McpDirectoryView | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [activeSectionId, setActiveSectionId] = useState<string | null>(() =>
    readSafeMcpSectionFromWindow(),
  );
  const [reloadKey, setReloadKey] = useState(0);
  const [refreshToken, setRefreshToken] = useState(0);
  const requestIdRef = useRef(0);

  const fetchDirectory = useCallback((requestId: number) => {
    mcpService
      .directory()
      .then((value) => {
        if (requestIdRef.current !== requestId) return;
        setDirectory(value);
        setError(null);
        setLoading(false);
      })
      .catch(() => {
        if (requestIdRef.current !== requestId) return;
        setDirectory(null);
        setError("无法读取后端 MCP 目录，请确认本地服务已登录并运行。");
        setLoading(false);
      });
  }, []);

  useEffect(() => {
    const requestId = ++requestIdRef.current;
    fetchDirectory(requestId);
    return () => {
      requestIdRef.current += 1;
    };
  }, [reloadKey, fetchDirectory]);

  /** 静默刷新目录，并让已打开的资源页签重新读取；失败会显式展示错误。 */
  const refreshDirectory = useCallback(() => {
    fetchDirectory(++requestIdRef.current);
    setRefreshToken((value) => value + 1);
  }, [fetchDirectory]);

  useWindowRefresh(refreshDirectory);

  const retryDirectory = useCallback(() => {
    setLoading(true);
    setError(null);
    setReloadKey((key) => key + 1);
  }, []);

  const updateAgentEnabled = useCallback(
    (enabled: boolean) => {
      setDirectory((current) =>
        current === null
          ? current
          : {
              ...current,
              servers: current.servers.map((item) =>
                item.server_id === serverId
                  ? { ...item, agent_enabled: enabled }
                  : item,
              ),
            },
      );
    },
    [serverId],
  );

  const server =
    directory?.servers.find((item) => item.server_id === serverId) ?? null;
  const sections = server ? resolveSections(server) : [];
  const activeSection =
    sections.find((section) => section.id === activeSectionId) ??
    sections[0] ??
    null;

  return {
    directory,
    loading,
    error,
    server,
    sections,
    activeSection,
    activeSectionId,
    refreshToken,
    setActiveSectionId,
    refreshDirectory,
    retryDirectory,
    updateAgentEnabled,
  };
}
