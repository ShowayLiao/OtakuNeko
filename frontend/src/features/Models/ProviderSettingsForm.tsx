"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Alert,
  Button,
  Input,
  InputNumber,
  Popconfirm,
  Switch,
  theme,
} from "antd";
import { CheckCircle2, ChevronDown, Lock, ShieldCheck } from "lucide-react";

import { IDENTITY_CHANGED_EVENT } from "@/services/agent/identity";
import { checkModelConnection } from "@/services/agent/modelCheck";
import {
  useApiStore,
  type ProviderConfig,
  type ProviderKey,
} from "@/store/useApiStore";
import { useChatModelStore } from "@/store/useChatModelStore";
import {
  canCheckProviderConnection,
  connectionCheckFieldTarget,
  connectionCheckMessage,
  resolveCheckModel,
  type ConnectionErrorTarget,
} from "./providerConnection";
import { isProviderConfigured, PROVIDERS } from "./providers";

export interface ProviderCheckResult {
  type: "success" | "error";
  message: string;
  target?: ConnectionErrorTarget;
  modelName?: string;
}

interface ProviderDraft {
  enabled: boolean;
  endpoint: string;
  proxyUrl: string;
  deploymentName: string;
  apiVersion: string;
  contextWindow: number | undefined;
  maxOutputLimit: number | undefined;
}

function toDraft(config: ProviderConfig): ProviderDraft {
  return {
    enabled: config.enabled,
    endpoint: config.endpoint ?? "",
    proxyUrl: config.proxyUrl ?? "",
    deploymentName: config.deploymentName ?? "",
    apiVersion: config.apiVersion ?? "",
    contextWindow: config.contextWindow,
    maxOutputLimit: config.maxOutputTokens,
  };
}

function isSameDraft(a: ProviderDraft, b: ProviderDraft): boolean {
  return (
    a.enabled === b.enabled &&
    a.endpoint === b.endpoint &&
    a.proxyUrl === b.proxyUrl &&
    a.deploymentName === b.deploymentName &&
    a.apiVersion === b.apiVersion &&
    a.contextWindow === b.contextWindow &&
    a.maxOutputLimit === b.maxOutputLimit
  );
}

function validateHttpUrl(value: string, label: string): string | null {
  const trimmed = value.trim();
  if (!trimmed) return null;
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
      return `${label} 仅支持 http:// 或 https:// 地址。`;
    }
    if (parsed.username || parsed.password) {
      return `${label} 不得包含内嵌账号或密码凭据。`;
    }
    return null;
  } catch {
    return `${label} 格式不正确，请输入完整的 HTTP(S) 地址。`;
  }
}

export interface ProviderSettingsFormProps {
  providerKey: ProviderKey;
  /** 紧凑模式（用于嵌入对话卡片，精简边距与外层标题）。 */
  compact?: boolean;
  /** 只读模式（历史回放）。 */
  readOnly?: boolean;
  /** 保存后是否自动触发一次最小连接测试（默认 true，遵循 RFC-67 §8）。 */
  autoCheckOnSave?: boolean;
  /** 是否在表单内部渲染「启用服务商」开关（页面页头已放开关时可隐藏避免重复）。 */
  showEnableToggle?: boolean;
  /** 外部可控：让页面页头同步读取/切换草稿中的 enabled 状态。 */
  onDraftEnabledChange?: (enabled: boolean) => void;
  /** 草稿脏状态变化通知（供页面拦截未保存离开）。 */
  onDirtyChange?: (dirty: boolean) => void;
  /** 实时连接检查状态通知（供页面副标题状态点联动）。 */
  onConnectionStatusChange?: (status: {
    checking: boolean;
    result: ProviderCheckResult | null;
  }) => void;
  /** 保存成功回调。 */
  onSaved?: (config: ProviderConfig) => void;
  /** 连接测试完成回调。 */
  onProbeResult?: (result: ProviderCheckResult) => void;
}

/**
 * 可独立挂载的受控草稿态模型服务商配置表单（#60 + RFC-67 §2/§4.2 + U7）。
 *
 * - 解除按键即写 store：所有编辑仅修改内存草稿，仅在显式点击「保存」时写入 `useApiStore`；
 * - 遵循 U7：落盘沿用 `useApiStore` 既有按 `user_id` 隔离语义；
 * - API Key 仅限专用密码框输入，绝不回显、不进日志或上下文；
 * - 修改任意配置立即递增请求序号并中止旧连接探测，避免旧探测结果覆盖当前状态。
 */
export function ProviderSettingsForm({
  providerKey,
  compact = false,
  readOnly = false,
  autoCheckOnSave = true,
  showEnableToggle = true,
  onDirtyChange,
  onConnectionStatusChange,
  onSaved,
  onProbeResult,
}: ProviderSettingsFormProps) {
  const { token } = theme.useToken();
  const setProviderConfig = useApiStore((state) => state.setProviderConfig);
  const savedConfig = useApiStore((state) => state.config[providerKey]);
  const chatSelection = useChatModelStore((state) => state.selection);
  const meta = PROVIDERS[providerKey];

  const [draft, setDraft] = useState<ProviderDraft>(() => toDraft(savedConfig));
  const [keyEditingOverride, setKeyEditingOverride] = useState<boolean | null>(
    null,
  );
  const [keyDraft, setKeyDraft] = useState("");
  const [keyError, setKeyError] = useState<string | null>(null);
  const [endpointError, setEndpointError] = useState<string | null>(null);
  const [proxyError, setProxyError] = useState<string | null>(null);
  const [keyNotice, setKeyNotice] = useState<string | null>(null);
  const [saveState, setSaveState] = useState<"idle" | "saved">("idle");
  const [checking, setChecking] = useState(false);
  const [checkResult, setCheckResult] = useState<ProviderCheckResult | null>(
    null,
  );

  const checkGeneration = useRef(0);
  const abortControllerRef = useRef<AbortController | null>(null);

  const configured = isProviderConfigured(providerKey, savedConfig);
  const keyEditing = keyEditingOverride ?? !configured;
  const savedDraft = useMemo(() => toDraft(savedConfig), [savedConfig]);
  const isDirty = useMemo(
    () => !isSameDraft(draft, savedDraft) || keyDraft.trim().length > 0,
    [draft, keyDraft, savedDraft],
  );

  const checkModel = useMemo(
    () => resolveCheckModel(providerKey, savedConfig, chatSelection),
    [chatSelection, providerKey, savedConfig],
  );

  const canCheckSaved =
    !readOnly &&
    !isDirty &&
    canCheckProviderConnection(providerKey, savedConfig, checking);

  const willAutoCheckOnSave = useMemo(() => {
    if (!autoCheckOnSave || !draft.enabled) return false;
    if (!meta.requiresApiKey) return true;
    const effectiveKey = keyDraft.trim() || savedConfig.apiKey.trim();
    return Boolean(effectiveKey);
  }, [
    autoCheckOnSave,
    draft.enabled,
    keyDraft,
    meta.requiresApiKey,
    savedConfig.apiKey,
  ]);

  const invalidateProbe = useCallback(() => {
    checkGeneration.current += 1;
    abortControllerRef.current?.abort();
    abortControllerRef.current = null;
    setChecking(false);
    setCheckResult(null);
  }, []);

  useEffect(() => {
    onDirtyChange?.(isDirty);
  }, [isDirty, onDirtyChange]);

  useEffect(() => {
    onConnectionStatusChange?.({ checking, result: checkResult });
  }, [checking, checkResult, onConnectionStatusChange]);

  useEffect(() => {
    const handleIdentityChanged = () => {
      invalidateProbe();
      const fresh = useApiStore.getState().config[providerKey];
      setDraft(toDraft(fresh));
      setKeyDraft("");
      setKeyEditingOverride(null);
      setKeyError(null);
      setEndpointError(null);
      setProxyError(null);
      setKeyNotice(null);
      setSaveState("idle");
    };
    window.addEventListener(IDENTITY_CHANGED_EVENT, handleIdentityChanged);
    return () => {
      invalidateProbe();
      window.removeEventListener(IDENTITY_CHANGED_EVENT, handleIdentityChanged);
    };
  }, [invalidateProbe, providerKey]);

  const updateDraftField = <K extends keyof ProviderDraft>(
    field: K,
    value: ProviderDraft[K],
  ) => {
    if (readOnly) return;
    setDraft((prev) => ({ ...prev, [field]: value }));
    setSaveState("idle");
    if (field === "endpoint") setEndpointError(null);
    if (field === "proxyUrl") setProxyError(null);
    invalidateProbe();
  };

  const runConnectionCheck = useCallback(
    async (targetConfig: ProviderConfig) => {
      const targetModel = resolveCheckModel(
        providerKey,
        targetConfig,
        useChatModelStore.getState().selection,
      );
      if (!canCheckProviderConnection(providerKey, targetConfig, false)) {
        return;
      }
      const credential =
        providerKey === "ollama"
          ? targetConfig.apiKey.trim() || "ollama"
          : targetConfig.apiKey.trim();

      invalidateProbe();
      const generation = checkGeneration.current;
      const controller = new AbortController();
      abortControllerRef.current = controller;
      setChecking(true);

      try {
        await checkModelConnection(targetModel, credential, controller.signal);
        if (generation !== checkGeneration.current) return;
        const result: ProviderCheckResult = {
          type: "success",
          message: `连接成功，Key 与模型 ${targetModel.name} 可用。`,
          modelName: targetModel.name,
        };
        setCheckResult(result);
        onProbeResult?.(result);
      } catch (error) {
        if (generation !== checkGeneration.current) return;
        if (error instanceof DOMException && error.name === "AbortError") {
          return;
        }
        const target = connectionCheckFieldTarget(error);
        const result: ProviderCheckResult = {
          type: "error",
          message: connectionCheckMessage(error, targetModel.name),
          target,
          modelName: targetModel.name,
        };
        setCheckResult(result);
        onProbeResult?.(result);
      } finally {
        if (generation === checkGeneration.current) {
          setChecking(false);
          abortControllerRef.current = null;
        }
      }
    },
    [invalidateProbe, onProbeResult, providerKey],
  );

  const handleStartKeyEdit = () => {
    if (readOnly) return;
    setKeyEditingOverride(true);
    setKeyDraft("");
    setKeyError(null);
    setKeyNotice(null);
  };

  const handleCancelKeyEdit = () => {
    if (readOnly) return;
    setKeyEditingOverride(false);
    setKeyDraft("");
    setKeyError(null);
  };

  const handleClearKey = () => {
    if (readOnly) return;
    setProviderConfig(providerKey, "apiKey", "");
    setProviderConfig(providerKey, "enabled", false);
    setDraft((prev) => ({ ...prev, enabled: false }));
    setSaveState("saved");
    invalidateProbe();
    setKeyEditingOverride(null);
    setKeyDraft("");
    setKeyError(null);
    setKeyNotice("密钥已清除");
  };

  const handleCancelDraft = () => {
    if (readOnly) return;
    setDraft(toDraft(savedConfig));
    setKeyDraft("");
    setKeyEditingOverride(configured ? false : null);
    setKeyError(null);
    setEndpointError(null);
    setProxyError(null);
    setSaveState("idle");
    invalidateProbe();
  };

  const handleSaveDraft = async () => {
    if (readOnly || checking) return;
    const trimmedKey = keyDraft.trim();
    const isReplacingKeyExplicitly =
      meta.requiresApiKey && keyEditing && configured && isSameDraft(draft, savedDraft);
    const missingInitialKey =
      meta.requiresApiKey && !configured && !trimmedKey && draft.enabled;

    if (isReplacingKeyExplicitly && !trimmedKey) {
      setKeyError("请先输入 API Key。");
      return;
    }
    if (missingInitialKey) {
      setKeyError("请先输入 API Key。");
      return;
    }

    const nextEndpointErr = meta.fields.includes("endpoint")
      ? validateHttpUrl(draft.endpoint, meta.endpointLabel ?? "Base URL")
      : null;
    const nextProxyErr = meta.fields.includes("proxyUrl")
      ? validateHttpUrl(draft.proxyUrl, "Proxy URL")
      : null;

    setEndpointError(nextEndpointErr);
    setProxyError(nextProxyErr);
    if (nextEndpointErr || nextProxyErr) return;

    const nextEndpoint = draft.endpoint.trim();
    const nextProxyUrl = draft.proxyUrl.trim();
    const nextDeploymentName = draft.deploymentName.trim();
    const nextApiVersion = draft.apiVersion.trim();

    if (draft.enabled !== savedConfig.enabled) {
      setProviderConfig(providerKey, "enabled", draft.enabled);
    }
    if (trimmedKey) {
      setProviderConfig(providerKey, "apiKey", trimmedKey);
    }
    if (nextEndpoint !== (savedConfig.endpoint ?? "")) {
      setProviderConfig(providerKey, "endpoint", nextEndpoint);
    }
    if (nextProxyUrl !== (savedConfig.proxyUrl ?? "")) {
      setProviderConfig(providerKey, "proxyUrl", nextProxyUrl);
    }
    if (nextDeploymentName !== (savedConfig.deploymentName ?? "")) {
      setProviderConfig(providerKey, "deploymentName", nextDeploymentName);
    }
    if (nextApiVersion !== (savedConfig.apiVersion ?? "")) {
      setProviderConfig(providerKey, "apiVersion", nextApiVersion);
    }
    if (draft.contextWindow !== savedConfig.contextWindow) {
      setProviderConfig(providerKey, "contextWindow", draft.contextWindow);
    }
    if (draft.maxOutputLimit !== savedConfig.maxOutputTokens) {
      setProviderConfig(providerKey, "maxOutputTokens", draft.maxOutputLimit);
    }

    const nextConfig = useApiStore.getState().config[providerKey];
    setDraft(toDraft(nextConfig));
    if (trimmedKey) {
      setKeyDraft("");
      setKeyEditingOverride(false);
      setKeyNotice("密钥已更新");
    }
    setKeyError(null);
    setSaveState("saved");
    onSaved?.(nextConfig);

    if (
      autoCheckOnSave &&
      canCheckProviderConnection(providerKey, nextConfig, false)
    ) {
      await runConnectionCheck(nextConfig);
    }
  };

  const endpointHelp =
    providerKey === "deepseek"
      ? "默认使用 DeepSeek 官方接口，也支持自定义 OpenAI 兼容地址。"
      : providerKey === "ollama"
        ? "Ollama 本地服务默认无需 API Key，请确认本地服务已启动。"
        : "填写服务商的 API 地址（OpenAI 兼容接口）。";

  const highlightApiKey =
    checkResult?.type === "error" && checkResult.target === "apiKey";
  const highlightEndpoint =
    checkResult?.type === "error" && checkResult.target === "endpoint";

  return (
    <div data-testid={`provider-settings-form-${providerKey}`}>
      {showEnableToggle && (
        <div
          className={`flex items-center justify-between gap-3 ${compact ? "pb-3" : "pb-4"} border-b`}
          style={{ borderColor: "var(--border-subtle)" }}
        >
          <div className="min-w-0">
            <div
              className="text-[13px] font-medium"
              style={{ color: "var(--text-primary)" }}
            >
              启用 {meta.name}
            </div>
            <div
              className="text-xs"
              style={{ color: "var(--text-secondary)" }}
            >
              {draft.enabled ? "保存后可在聊天模型选择器中使用" : "保存后将暂停使用该服务商"}
            </div>
          </div>
          <Switch
            aria-label={`启用 ${meta.name}`}
            checked={draft.enabled}
            disabled={readOnly}
            onChange={(checked) => updateDraftField("enabled", checked)}
          />
        </div>
      )}

      {meta.requiresApiKey && (
        <div
          data-testid="provider-apikey-section"
          data-error-highlight={highlightApiKey ? "true" : "false"}
          className={`${compact ? "mt-4" : "mt-5"} rounded-lg transition-colors ${
            highlightApiKey ? "border p-3" : ""
          }`}
          style={
            highlightApiKey
              ? {
                  borderColor: "var(--ds-error-border, #fecaca)",
                  background: "var(--ds-error-bg, #fef2f2)",
                }
              : undefined
          }
        >
          <div className="mb-2 flex items-center justify-between gap-3">
            <label
              htmlFor={`provider-api-key-${providerKey}`}
              className="text-[13px] font-medium"
              style={{ color: "var(--text-primary)" }}
            >
              API Key
            </label>
            {configured && !keyEditing && !readOnly && (
              <div className="flex items-center gap-1">
                <Button
                  type="link"
                  size="small"
                  className="h-7 px-0 text-xs"
                  onClick={handleStartKeyEdit}
                >
                  更换密钥
                </Button>
                <Popconfirm
                  title="清除 API Key？"
                  description="清除后该服务商会被停用，需要重新填写密钥。"
                  okText="清除"
                  cancelText="取消"
                  okButtonProps={{ danger: true }}
                  onConfirm={handleClearKey}
                >
                  <Button
                    type="text"
                    size="small"
                    danger
                    className="h-7 px-2 text-xs"
                  >
                    清除密钥
                  </Button>
                </Popconfirm>
              </div>
            )}
          </div>
          {keyEditing && !readOnly ? (
            <div className="flex flex-col gap-2">
              <Input.Password
                id={`provider-api-key-${providerKey}`}
                autoComplete="new-password"
                placeholder={configured ? "输入新的 API Key" : "输入 API Key"}
                prefix={<Lock size={14} aria-hidden="true" />}
                status={keyError || highlightApiKey ? "error" : undefined}
                value={keyDraft}
                onChange={(event) => {
                  setKeyDraft(event.target.value);
                  setSaveState("idle");
                  if (keyError) setKeyError(null);
                  invalidateProbe();
                }}
                onPressEnter={() => void handleSaveDraft()}
              />
              <div className="flex flex-wrap items-center gap-2">
                {configured && (
                  <Button size="small" onClick={handleCancelKeyEdit}>
                    取消更换
                  </Button>
                )}
                {keyError && (
                  <span
                    role="alert"
                    className="text-xs"
                    style={{ color: token.colorError }}
                  >
                    {keyError}
                  </span>
                )}
              </div>
            </div>
          ) : (
            <div
              className="flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-2.5"
              style={{ borderColor: "var(--border-subtle)" }}
            >
              <span
                className="inline-flex items-center gap-1.5 text-[13px]"
                style={{ color: "var(--text-primary)" }}
              >
                <Lock size={14} aria-hidden="true" />
                {configured ? "API Key 已设置" : "API Key 未设置"}
              </span>
              <span
                className="text-xs"
                style={{ color: "var(--text-secondary)" }}
              >
                内容安全隐藏
              </span>
            </div>
          )}
          <p
            data-testid="provider-key-security-hint"
            className="mb-0 mt-1.5 flex items-center gap-1 text-xs"
            style={{ color: "var(--text-secondary)" }}
          >
            <ShieldCheck size={13} aria-hidden="true" className="shrink-0" />
            <span>
              API Key 仅限本人在此表单输入，绝不回显，不会进入对话上下文或日志。
            </span>
          </p>
          {keyNotice && (
            <p
              role="status"
              className="mb-0 mt-1.5 text-xs"
              style={{
                color:
                  keyNotice === "密钥已清除"
                    ? "var(--text-secondary)"
                    : token.colorSuccess,
              }}
            >
              {keyNotice}
            </p>
          )}
        </div>
      )}

      {meta.fields.includes("endpoint") && (
        <div
          data-testid="provider-endpoint-section"
          data-error-highlight={highlightEndpoint ? "true" : "false"}
          className={`${compact ? "mt-4" : "mt-5"} rounded-lg transition-colors ${
            highlightEndpoint ? "border p-3" : ""
          }`}
          style={
            highlightEndpoint
              ? {
                  borderColor: "var(--ds-error-border, #fecaca)",
                  background: "var(--ds-error-bg, #fef2f2)",
                }
              : undefined
          }
        >
          <label
            htmlFor={`provider-endpoint-${providerKey}`}
            className="mb-2 block text-[13px] font-medium"
            style={{ color: "var(--text-primary)" }}
          >
            {meta.endpointLabel ?? "Base URL"}
          </label>
          <Input
            id={`provider-endpoint-${providerKey}`}
            disabled={readOnly}
            placeholder="请输入 Endpoint"
            status={endpointError || highlightEndpoint ? "error" : undefined}
            value={draft.endpoint}
            onChange={(event) =>
              updateDraftField("endpoint", event.target.value)
            }
          />
          {endpointError && (
            <p
              role="alert"
              className="mb-0 mt-1.5 text-xs"
              style={{ color: token.colorError }}
            >
              {endpointError}
            </p>
          )}
          <p
            className="mb-0 mt-1.5 text-xs"
            style={{ color: "var(--text-secondary)" }}
          >
            {endpointHelp}
          </p>
        </div>
      )}

      {meta.fields.includes("proxyUrl") && (
        <div className={compact ? "mt-4" : "mt-5"}>
          <label
            htmlFor={`provider-proxy-url-${providerKey}`}
            className="mb-2 block text-[13px] font-medium"
            style={{ color: "var(--text-primary)" }}
          >
            Proxy URL（可选）
          </label>
          <Input
            id={`provider-proxy-url-${providerKey}`}
            disabled={readOnly}
            placeholder="请输入代理 URL"
            status={proxyError ? "error" : undefined}
            value={draft.proxyUrl}
            onChange={(event) =>
              updateDraftField("proxyUrl", event.target.value)
            }
          />
          {proxyError && (
            <p
              role="alert"
              className="mb-0 mt-1.5 text-xs"
              style={{ color: token.colorError }}
            >
              {proxyError}
            </p>
          )}
          <p
            className="mb-0 mt-1.5 text-xs"
            style={{ color: "var(--text-secondary)" }}
          >
            仅在使用自定义代理或网关地址时填写。
          </p>
        </div>
      )}

      {meta.fields.includes("deploymentName") && (
        <div
          className={`${compact ? "mt-4" : "mt-5"} grid gap-4 sm:grid-cols-2`}
        >
          <div>
            <label
              htmlFor={`provider-deployment-name-${providerKey}`}
              className="mb-2 block text-[13px] font-medium"
              style={{ color: "var(--text-primary)" }}
            >
              Deployment Name
            </label>
            <Input
              id={`provider-deployment-name-${providerKey}`}
              disabled={readOnly}
              placeholder="请输入 Deployment Name"
              value={draft.deploymentName}
              onChange={(event) =>
                updateDraftField("deploymentName", event.target.value)
              }
            />
          </div>
          <div>
            <label
              htmlFor={`provider-api-version-${providerKey}`}
              className="mb-2 block text-[13px] font-medium"
              style={{ color: "var(--text-primary)" }}
            >
              API Version
            </label>
            <Input
              id={`provider-api-version-${providerKey}`}
              disabled={readOnly}
              placeholder="请输入 API Version"
              value={draft.apiVersion}
              onChange={(event) =>
                updateDraftField("apiVersion", event.target.value)
              }
            />
          </div>
        </div>
      )}

      <details
        className={`group ${compact ? "mt-4" : "mt-5"} border-t pt-3.5`}
        style={{ borderColor: "var(--border-subtle)" }}
      >
        <summary className="flex cursor-pointer list-none items-center justify-between gap-3 [&::-webkit-details-marker]:hidden">
          <span>
            <span
              className="block text-[13px] font-medium"
              style={{ color: "var(--text-primary)" }}
            >
              高级设置
            </span>
            <span
              className="block text-xs"
              style={{ color: "var(--text-secondary)" }}
            >
              上下文窗口、输出 Token 限制
            </span>
          </span>
          <ChevronDown
            size={16}
            aria-hidden="true"
            className="shrink-0 transition-transform duration-150 group-open:rotate-180"
            style={{ color: "var(--text-secondary)" }}
          />
        </summary>
        <div className="mt-4 grid gap-4 sm:grid-cols-2">
          <div>
            <label
              htmlFor={`provider-context-window-${providerKey}`}
              className="mb-2 block text-[13px] font-medium"
              style={{ color: "var(--text-primary)" }}
            >
              上下文窗口
            </label>
            <InputNumber
              id={`provider-context-window-${providerKey}`}
              className="w-full"
              style={{ width: "100%" }}
              controls={false}
              disabled={readOnly}
              min={1024}
              max={2000000}
              step={1024}
              precision={0}
              placeholder="使用默认值"
              value={draft.contextWindow}
              onChange={(value) =>
                updateDraftField(
                  "contextWindow",
                  typeof value === "number" && Number.isInteger(value)
                    ? value
                    : undefined,
                )
              }
            />
            <p
              className="mb-0 mt-1.5 text-xs"
              style={{ color: "var(--text-secondary)" }}
            >
              模型支持的最大上下文 Token 数。
            </p>
          </div>
          <div>
            <label
              htmlFor={`provider-max-output-${providerKey}`}
              className="mb-2 block text-[13px] font-medium"
              style={{ color: "var(--text-primary)" }}
            >
              单次最大输出
            </label>
            <InputNumber
              id={`provider-max-output-${providerKey}`}
              className="w-full"
              style={{ width: "100%" }}
              controls={false}
              disabled={readOnly}
              min={1}
              max={2000000}
              step={1024}
              precision={0}
              placeholder="使用默认值"
              value={draft.maxOutputLimit}
              onChange={(value) =>
                updateDraftField(
                  "maxOutputLimit",
                  typeof value === "number" && Number.isInteger(value)
                    ? value
                    : undefined,
                )
              }
            />
            <p
              className="mb-0 mt-1.5 text-xs"
              style={{ color: "var(--text-secondary)" }}
            >
              单次请求的输出 Token 上限。
            </p>
          </div>
        </div>
        <p
          className="mb-0 mt-3 text-xs leading-5"
          style={{ color: "var(--text-secondary)" }}
        >
          不确定时建议留空，将使用后端默认值；实际限制以模型与后端配置为准。
        </p>
      </details>

      {!readOnly && (
        <div
          className={`${compact ? "mt-4" : "mt-6"} flex flex-wrap items-center justify-between gap-x-6 gap-y-3 border-t pt-4`}
          style={{ borderColor: "var(--border-subtle)" }}
        >
          <div
            className="min-w-0 flex-1 text-xs leading-5"
            style={{ color: "var(--text-secondary)" }}
          >
            {isDirty ? (
              <span
                data-testid="config-dirty-state"
                style={{ color: token.colorWarningText, fontWeight: 500 }}
              >
                有未保存的更改（点击保存后才会生效）
              </span>
            ) : saveState === "saved" ? (
              <span
                data-testid="config-save-state"
                className="inline-flex items-center gap-1"
                style={{ color: token.colorSuccess }}
              >
                <CheckCircle2 size={14} aria-hidden="true" />
                已保存
              </span>
            ) : (
              <span>修改仅保存在草稿中，点击保存后写入配置</span>
            )}
            <p className="m-0 mt-1">
              连接测试使用模型 {checkModel.name || "（暂无可用模型）"}
              ，仅验证基础对话响应（不代表已验证工具调用能力），会消耗极少个人模型额度。
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {isDirty && (
              <Button
                disabled={checking}
                data-testid="provider-cancel-draft"
                onClick={handleCancelDraft}
              >
                取消
              </Button>
            )}
            {isDirty || (meta.requiresApiKey && keyEditing) ? (
              <Button
                type="primary"
                loading={checking}
                data-testid="provider-save-draft"
                onClick={() => void handleSaveDraft()}
              >
                {willAutoCheckOnSave ? "保存并检查连接" : "保存配置"}
              </Button>
            ) : (
              <Button
                type="primary"
                loading={checking}
                disabled={!canCheckSaved}
                data-testid="provider-check-connection"
                onClick={() => void runConnectionCheck(savedConfig)}
              >
                检查连接
              </Button>
            )}
          </div>
        </div>
      )}

      {checkResult && (
        <Alert
          className="mt-3"
          showIcon
          type={checkResult.type}
          title={checkResult.message}
          description={
            checkResult.type === "success"
              ? "基础响应测试已通过，不代表已验证工具调用能力。"
              : checkResult.target === "apiKey"
                ? "请核对上方 API Key 是否正确或已过期，修改后重新保存测试。"
                : checkResult.target === "endpoint"
                  ? "请核对上方接口地址（Endpoint / Base URL）或代理配置。"
                  : undefined
          }
        />
      )}
    </div>
  );
}
