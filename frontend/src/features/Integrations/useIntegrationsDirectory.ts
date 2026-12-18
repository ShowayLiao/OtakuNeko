"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { App } from "antd";

import {
  mcpService,
  type McpRegisteredServerView,
  type McpServersView,
} from "@/services/v2/mcp";

import {
  DIRECTORY_ERROR_MESSAGE,
} from "./integrationsServers";
import {
  MCP_REGISTERED_STATUS_LABELS,
  mcpErrorMessage,
} from "./data";
import { useVisiblePolling } from "./useWindowRefresh";

export interface IntegrationsDirectoryState {
  directory: McpServersView | null;
  directoryLoading: boolean;
  directoryError: string | null;
  refreshingIds: string[];
  servers: McpServersView["servers"];
  availableServers: McpServersView["servers"];
  unavailableServers: McpServersView["servers"];
  registeredServers: McpRegisteredServerView[];
  dynamicAvailable: boolean;
  addDisabled: boolean;
  coreUnavailable: boolean;
  coreNote: string;
  loadDirectory: () => void;
  retryDirectory: () => void;
  handleRefreshServer: (serverId: string) => void;
  handleDeleteServer: (server: McpRegisteredServerView) => void;
  updateAgentEnabled: (serverId: string, enabled: boolean) => void;
}

/**
 * 读取后端 MCP 目录并派生页面分组；页面可见时每 15 秒只读轮询一次，
 * 手动刷新与轮询失败都保留现有内容，仅首次加载失败展示错误。
 */
export function useIntegrationsDirectory(): IntegrationsDirectoryState {
  const { message, modal } = App.useApp();
  const [directory, setDirectory] = useState<McpServersView | null>(null);
  const [directoryLoading, setDirectoryLoading] = useState(true);
  const [directoryError, setDirectoryError] = useState<string | null>(null);
  const [refreshingIds, setRefreshingIds] = useState<string[]>([]);
  const [reloadKey, setReloadKey] = useState(0);
  const requestIdRef = useRef(0);

  /** 静默刷新：不切换 loading，失败时保留现有内容。 */
  const loadDirectory = useCallback(() => {
    const requestId = ++requestIdRef.current;
    mcpService
      .directory()
      .then((value) => {
        if (requestIdRef.current !== requestId) return;
        setDirectory(value);
        setDirectoryError(null);
        setDirectoryLoading(false);
      })
      .catch(() => {
        // 手动刷新/轮询失败保持现有内容，避免页面闪断。
      });
  }, []);

  /** 首次加载失败时不渲染任何默认/虚假卡片。 */
  useEffect(() => {
    const requestId = ++requestIdRef.current;
    mcpService
      .directory()
      .then((value) => {
        if (requestIdRef.current !== requestId) return;
        setDirectory(value);
        setDirectoryError(null);
        setDirectoryLoading(false);
      })
      .catch(() => {
        if (requestIdRef.current !== requestId) return;
        setDirectory(null);
        setDirectoryError(DIRECTORY_ERROR_MESSAGE);
        setDirectoryLoading(false);
      });
    return () => {
      requestIdRef.current += 1;
    };
  }, [reloadKey]);

  /** 只读轮询后端状态；不会触发上游探测。 */
  useVisiblePolling(loadDirectory, 15000);

  const retryDirectory = useCallback(() => {
    setDirectoryError(null);
    setDirectoryLoading(true);
    setReloadKey((key) => key + 1);
  }, []);

  const handleRefreshServer = useCallback(
    (serverId: string) => {
      setRefreshingIds((ids) => [...ids, serverId]);
      mcpService
        .refreshServer(serverId)
        .then((updated) => {
          setDirectory((current) =>
            current === null
              ? current
              : {
                  ...current,
                  registered_servers: (current.registered_servers ?? []).map(
                    (item) =>
                      item.server_id === updated.server_id ? updated : item,
                  ),
                },
          );
          message.info(
            `刷新完成：${MCP_REGISTERED_STATUS_LABELS[updated.status]}`,
          );
        })
        .catch((error: unknown) => {
          message.error(mcpErrorMessage(error));
        })
        .finally(() => {
          setRefreshingIds((ids) => ids.filter((id) => id !== serverId));
        });
    },
    [message],
  );

  const handleDeleteServer = useCallback(
    (server: McpRegisteredServerView) => {
      modal.confirm({
        title: `删除「${server.display_name}」？`,
        content: "删除后该 MCP 服务及其凭据将从后端移除，无法恢复。",
        okText: "删除",
        okButtonProps: { danger: true },
        cancelText: "取消",
        onOk: () =>
          mcpService
            .deleteServer(server.server_id)
            .then(() => {
              setDirectory((current) =>
                current === null
                  ? current
                  : {
                      ...current,
                      registered_servers: (
                        current.registered_servers ?? []
                      ).filter((item) => item.server_id !== server.server_id),
                    },
              );
              message.success("已删除 MCP 服务。");
            })
            .catch((error: unknown) => {
              message.error(mcpErrorMessage(error));
            }),
      });
    },
    [message, modal],
  );

  const updateAgentEnabled = useCallback(
    (serverId: string, enabled: boolean) => {
      setDirectory((current) =>
        current === null
          ? current
          : {
              ...current,
              servers: current.servers.map((server) =>
                server.server_id === serverId
                  ? { ...server, agent_enabled: enabled }
                  : server,
              ),
            },
      );
    },
    [],
  );

  const servers = directory?.servers ?? [];
  const availableServers = servers.filter(
    (server) => server.status === "connected",
  );
  const unavailableServers = servers.filter(
    (server) => server.status !== "connected",
  );
  const dynamicAvailable = directory?.dynamic_registration?.available ?? false;
  const coreUnavailable =
    directory !== null &&
    (!directory.core.available || !directory.core.business_mcp_configured);
  const coreNote = directory?.core.available
    ? "后端尚未配置内置 Media MCP（缺少内部地址或密钥）。"
    : "后端未安装内置 MCP（Core 不可用）。";

  return {
    directory,
    directoryLoading,
    directoryError,
    refreshingIds,
    servers,
    availableServers,
    unavailableServers,
    registeredServers: directory?.registered_servers ?? [],
    dynamicAvailable,
    addDisabled: directory !== null && !dynamicAvailable,
    coreUnavailable,
    coreNote,
    loadDirectory,
    retryDirectory,
    handleRefreshServer,
    handleDeleteServer,
    updateAgentEnabled,
  };
}
