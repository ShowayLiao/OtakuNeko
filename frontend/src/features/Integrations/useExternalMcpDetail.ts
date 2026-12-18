"use client";

import { useSearchParams, useRouter } from "next/navigation";
import { App } from "antd";
import { useCallback, useEffect, useRef, useState } from "react";

import { INTEGRATIONS_PATH } from "@/features/AIConsole/nav";
import {
  mcpService,
  type McpAuthType,
  type McpRegisteredServerView,
} from "@/services/v2/mcp";

import {
  MCP_PROBE_AUTH_TYPE_OPTIONS,
  MCP_REGISTERED_STATUS_LABELS,
  mcpAuthorizationErrorMessage,
  mcpErrorMessage,
} from "./data";
import {
  EMPTY_MCP_SERVER_FORM_ERRORS,
  buildMcpServerPatch,
  createMcpServerForm,
  formFromRegisteredServer,
  hasMcpServerFormErrors,
  validateMcpServerForm,
  type McpHeaderRow,
  type McpServerFormErrors,
  type McpServerFormState,
} from "./mcpServerForm";
import { useVisiblePolling } from "./useWindowRefresh";

/**
 * State and I/O for the user-added MCP server detail page: initial load,
 * visible-only read polling, edit form, OAuth callback handling and the
 * refresh/authorize/revoke/delete actions.
 *
 * The page shell and section cards below are pure projections of this object,
 * so race guards and credentials handling stay in one owner.
 */
export function useExternalMcpDetail(serverId: string) {
  const { message, modal } = App.useApp();
  const router = useRouter();
  const searchParams = useSearchParams();
  // Next 客户端导航时 window.location 可能尚未提交，因此以路由的 searchParams
  // 为准；否则卡片「编辑」跳转过来的 ?edit=1 会被漏掉。
  const editRequested = searchParams.get("edit") === "1";
  const [server, setServer] = useState<McpRegisteredServerView | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [form, setForm] = useState<McpServerFormState>(() =>
    createMcpServerForm(),
  );
  const [formErrors, setFormErrors] = useState<McpServerFormErrors>(
    EMPTY_MCP_SERVER_FORM_ERRORS,
  );
  const [enabled, setEnabled] = useState(true);
  const [saving, setSaving] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [oauthBusy, setOauthBusy] = useState(false);
  const [expandedTools, setExpandedTools] = useState<string[]>([]);
  const [errorExpanded, setErrorExpanded] = useState(false);
  const requestIdRef = useRef(0);
  const editInitializedRef = useRef(false);
  const authorizationHandledRef = useRef(false);

  const startEditing = useCallback((view: McpRegisteredServerView) => {
    setForm(formFromRegisteredServer(view));
    setFormErrors(EMPTY_MCP_SERVER_FORM_ERRORS);
    setEnabled(view.enabled);
    setEditing(true);
  }, []);

  const applyServer = useCallback(
    (value: McpRegisteredServerView) => {
      setServer(value);
      setLoading(false);
      setLoadError(null);
      if (editRequested && !editInitializedRef.current) {
        editInitializedRef.current = true;
        setForm(formFromRegisteredServer(value));
        setFormErrors(EMPTY_MCP_SERVER_FORM_ERRORS);
        setEnabled(value.enabled);
        setEditing(true);
      }
    },
    [editRequested],
  );

  const loadServer = useCallback(
    (showLoading: boolean) => {
      const requestId = ++requestIdRef.current;
      if (showLoading) {
        setLoading(true);
        setLoadError(null);
      }
      mcpService
        .getServer(serverId)
        .then((value) => {
          if (requestIdRef.current !== requestId) return;
          applyServer(value);
        })
        .catch((error: unknown) => {
          if (requestIdRef.current !== requestId) return;
          if (showLoading) {
            setServer(null);
            setLoadError(mcpErrorMessage(error));
            setLoading(false);
          }
          // 轮询失败保持现有内容，避免详情页闪断。
        });
    },
    [applyServer, serverId],
  );

  useEffect(() => {
    const requestId = ++requestIdRef.current;
    mcpService
      .getServer(serverId)
      .then((value) => {
        if (requestIdRef.current !== requestId) return;
        applyServer(value);
      })
      .catch((error: unknown) => {
        if (requestIdRef.current !== requestId) return;
        setServer(null);
        setLoadError(mcpErrorMessage(error));
        setLoading(false);
      });
    return () => {
      requestIdRef.current += 1;
    };
  }, [applyServer, serverId]);

  /** 只读轮询：同步后端状态与工具列表，不触发上游探测。 */
  useVisiblePolling(() => loadServer(false), 15000);

  /**
   * 处理后端 OAuth 回调：提示结果、立即重新读取 ServerView，并清理 URL 上的
   * 回调参数（只保留页面地址，不展示授权码/state 等原始内容）。
   */
  useEffect(() => {
    if (typeof window === "undefined") return;
    if (authorizationHandledRef.current) return;
    const params = new URLSearchParams(window.location.search);
    const outcome = params.get("mcp_authorization");
    if (outcome === null) return;
    authorizationHandledRef.current = true;
    const errorCode = params.get("error_code");
    window.history.replaceState(
      null,
      "",
      `${window.location.pathname}${window.location.hash}`,
    );
    if (outcome === "success") {
      message.success("授权成功，正在刷新服务状态。");
      const requestId = ++requestIdRef.current;
      mcpService
        .getServer(serverId)
        .then((value) => {
          if (requestIdRef.current !== requestId) return;
          applyServer(value);
        })
        .catch(() => {
          // 刷新失败时保留现有内容，后续轮询会继续同步状态。
        });
    } else {
      message.error(mcpAuthorizationErrorMessage(errorCode));
    }
  }, [applyServer, message, serverId]);

  const cancelEditing = () => {
    if (!server) return;
    setForm(formFromRegisteredServer(server));
    setFormErrors(EMPTY_MCP_SERVER_FORM_ERRORS);
    setEnabled(server.enabled);
    setEditing(false);
  };

  const credentialRequired =
    server !== null &&
    (form.authType !== server.auth_type || !server.auth_configured);

  const updateForm = (patch: Partial<McpServerFormState>) => {
    setForm((current) => ({ ...current, ...patch }));
  };

  const updateHeader = (index: number, patch: Partial<McpHeaderRow>) => {
    setForm((current) => ({
      ...current,
      headers: current.headers.map((row, rowIndex) =>
        rowIndex === index ? { ...row, ...patch } : row,
      ),
    }));
  };

  const addHeaderRow = () => {
    setForm((current) => ({
      ...current,
      headers: [...current.headers, { name: "", value: "" }],
    }));
  };

  const removeHeaderRow = (index: number) => {
    setForm((current) => ({
      ...current,
      headers:
        current.headers.length > 1
          ? current.headers.filter((_, rowIndex) => rowIndex !== index)
          : [{ name: "", value: "" }],
    }));
  };

  const handleSave = () => {
    if (!server) return;
    const nextErrors = validateMcpServerForm(form, {
      credentialRequired,
      displayNameRequired: true,
    });
    setFormErrors(nextErrors);
    if (hasMcpServerFormErrors(nextErrors)) return;

    setSaving(true);
    mcpService
      .updateServer(server.server_id, buildMcpServerPatch(form, server, enabled))
      .then((updated) => {
        setServer(updated);
        setEditing(false);
        message.success("已保存 MCP 服务配置。");
      })
      .catch((error: unknown) => {
        message.error(mcpErrorMessage(error));
        // 409：配置已被其它页面修改，重新读取最新数据而不是覆盖它。
        if (
          typeof error === "object" &&
          error !== null &&
          "code" in error &&
          (error as { code?: unknown }).code === "stale_config_revision"
        ) {
          setEditing(false);
          loadServer(false);
        }
      })
      .finally(() => {
        setSaving(false);
      });
  };

  const handleRefresh = () => {
    if (!server) return;
    setRefreshing(true);
    mcpService
      .refreshServer(server.server_id)
      .then((updated) => {
        setServer(updated);
        message.info(
          `刷新完成：${MCP_REGISTERED_STATUS_LABELS[updated.status]}`,
        );
      })
      .catch((error: unknown) => {
        message.error(mcpErrorMessage(error));
      })
      .finally(() => {
        setRefreshing(false);
      });
  };

  const handleAuthorize = () => {
    if (!server) return;
    setOauthBusy(true);
    mcpService
      .authorizeServer(server.server_id)
      .then((start) => {
        // 授权 URL 只交给浏览器打开，不在页面中展示或记录。
        window.open(start.authorization_url, "_blank", "noopener,noreferrer");
      })
      .catch((error: unknown) => {
        message.error(mcpErrorMessage(error));
      })
      .finally(() => {
        setOauthBusy(false);
      });
  };

  const handleRevoke = () => {
    if (!server) return;
    modal.confirm({
      title: `取消「${server.display_name}」的授权？`,
      content: "取消后需要重新授权才能继续访问该服务的工具。",
      okText: "取消授权",
      cancelText: "保留授权",
      onOk: () => {
        setOauthBusy(true);
        return mcpService
          .revokeServer(server.server_id)
          .then((updated) => {
            setServer(updated);
            message.success("已取消授权。");
          })
          .catch((error: unknown) => {
            message.error(mcpErrorMessage(error));
          })
          .finally(() => {
            setOauthBusy(false);
          });
      },
    });
  };

  const handleDelete = () => {
    if (!server) return;
    modal.confirm({
      title: `删除「${server.display_name}」？`,
      content: "删除后该 MCP 服务及其凭据将从后端移除，无法恢复。",
      okText: "删除",
      okButtonProps: { danger: true },
      cancelText: "取消",
      onOk: () => {
        setDeleting(true);
        return mcpService
          .deleteServer(server.server_id)
          .then(() => {
            message.success("已删除 MCP 服务。");
            router.push(INTEGRATIONS_PATH);
          })
          .catch((error: unknown) => {
            message.error(mcpErrorMessage(error));
          })
          .finally(() => {
            setDeleting(false);
          });
      },
    });
  };

  const isOAuth = server?.auth_type === "oauth";
  const oauthAuthorized = isOAuth && server?.auth_status === "authorized";
  const authOptions = MCP_PROBE_AUTH_TYPE_OPTIONS.map((option) =>
    option.value === "oauth" && !isOAuth
      ? {
          ...option,
          label: `${option.label}（需重新添加）`,
          disabled: true,
        }
      : option,
  );

  return {
    server,
    loading,
    loadError,
    editing,
    form,
    formErrors,
    enabled,
    saving,
    refreshing,
    deleting,
    oauthBusy,
    expandedTools,
    errorExpanded,
    credentialRequired,
    isOAuth,
    oauthAuthorized,
    authOptions,
    setEnabled,
    setErrorExpanded,
    setExpandedTools,
    startEditing,
    cancelEditing,
    updateForm,
    updateHeader,
    addHeaderRow,
    removeHeaderRow,
    handleSave,
    handleRefresh,
    handleAuthorize,
    handleRevoke,
    handleDelete,
    reload: loadServer,
  };
}

export type ExternalMcpDetailState = ReturnType<typeof useExternalMcpDetail>;
export type { McpAuthType };
