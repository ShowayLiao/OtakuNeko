"use client";

import { useRef, useState } from "react";
import {
  Alert,
  Button,
  Input,
  InputNumber,
  Popconfirm,
  Switch,
  theme,
} from "antd";
import { CheckCircle2, ChevronDown, Lock } from "lucide-react";
import { useParams, useRouter } from "next/navigation";
import {
  ConsoleCard,
  ConsolePageHeader,
  ConsoleScrollPage,
} from "@/features/AIConsole/ConsolePage";
import { OnboardingContextBanner } from "@/features/Onboarding/OnboardingContextBanner";
import { checkModelConnection } from "@/services/agent/modelCheck";
import {
  DEFAULT_PROVIDER_CONFIG,
  useApiStore,
  type ProviderConfigValue,
  type ProviderKey,
} from "@/store/useApiStore";
import { useChatModelStore } from "@/store/useChatModelStore";
import {
  canCheckProviderConnection,
  connectionCheckMessage,
  resolveCheckModel,
} from "./providerConnection";
import {
  isProviderAdded,
  isProviderConfigured,
  isProviderKey,
  PROVIDERS,
} from "./providers";

interface CheckResult {
  type: "success" | "error";
  message: string;
}

/** 独立服务商配置页：只处理单个服务商的启用、密钥、地址与连接检查。 */
export function ProviderSettingsPage() {
  const params = useParams<{ provider: string }>();
  const providerParam =
    typeof params?.provider === "string" ? params.provider : "";
  if (!isProviderKey(providerParam)) return <UnknownProviderPage />;
  return (
    <ProviderSettingsContent key={providerParam} providerKey={providerParam} />
  );
}

function UnknownProviderPage() {
  return (
    <ConsoleScrollPage>
      <ConsolePageHeader
        back={{ href: "/console/models", label: "返回模型管理" }}
        title="未找到该服务商"
        subtitle="请返回模型管理，从服务商目录中重新选择。"
      />
    </ConsoleScrollPage>
  );
}

function ProviderSettingsContent({
  providerKey,
}: {
  providerKey: ProviderKey;
}) {
  const { token } = theme.useToken();
  const router = useRouter();
  const setProviderConfig = useApiStore((state) => state.setProviderConfig);
  const config = useApiStore((state) => state.config[providerKey]);
  const chatSelection = useChatModelStore((state) => state.selection);
  const meta = PROVIDERS[providerKey];
  const Icon = meta.icon;

  const [checking, setChecking] = useState(false);
  const [checkResult, setCheckResult] = useState<CheckResult | null>(null);
  const [keyEditingOverride, setKeyEditingOverride] = useState<boolean | null>(
    null,
  );
  const [keyDraft, setKeyDraft] = useState("");
  const [keyError, setKeyError] = useState<string | null>(null);
  const [keyNotice, setKeyNotice] = useState<string | null>(null);
  const [saveState, setSaveState] = useState<"idle" | "saved">("idle");
  const checkGeneration = useRef(0);

  const configured = isProviderConfigured(providerKey, config);
  const added = isProviderAdded(providerKey, config);
  const keyEditing = keyEditingOverride ?? !configured;
  const checkModel = resolveCheckModel(providerKey, config, chatSelection);
  const canCheck = canCheckProviderConnection(providerKey, config, checking);

  const connectionStatus = checking
    ? "连接检查中"
    : checkResult?.type === "success"
      ? "连接正常"
      : checkResult?.type === "error"
        ? "连接失败"
        : "连接未检测";
  const connectionDotColor = checking
    ? token.colorInfo
    : checkResult?.type === "success"
      ? token.colorSuccess
      : checkResult?.type === "error"
        ? token.colorError
        : "var(--border-subtle)";

  const resetCheckResult = () => {
    checkGeneration.current += 1;
    setCheckResult(null);
  };

  /** 配置字段沿用旧版自动保存：输入即写入本地配置。 */
  const handleConfigUpdate = (
    field: keyof typeof config,
    value: ProviderConfigValue,
  ) => {
    setProviderConfig(providerKey, field, value);
    setSaveState("saved");
    if (field === "apiKey" || field === "endpoint") resetCheckResult();
  };

  const handleStartKeyEdit = () => {
    setKeyEditingOverride(true);
    setKeyDraft("");
    setKeyError(null);
    setKeyNotice(null);
  };

  const handleCancelKeyEdit = () => {
    setKeyEditingOverride(false);
    setKeyDraft("");
    setKeyError(null);
  };

  const handleSaveKey = () => {
    const nextKey = keyDraft.trim();
    if (!nextKey) {
      setKeyError("请先输入 API Key。");
      return;
    }
    setProviderConfig(providerKey, "apiKey", nextKey);
    setSaveState("saved");
    resetCheckResult();
    setKeyDraft("");
    setKeyError(null);
    setKeyNotice("密钥已更新");
    setKeyEditingOverride(false);
  };

  const handleClearKey = () => {
    setProviderConfig(providerKey, "apiKey", "");
    setProviderConfig(providerKey, "enabled", false);
    setSaveState("saved");
    resetCheckResult();
    setKeyEditingOverride(null);
    setKeyDraft("");
    setKeyError(null);
    setKeyNotice("密钥已清除");
  };

  const handleRemoveConfig = () => {
    const defaults = DEFAULT_PROVIDER_CONFIG[providerKey];
    setProviderConfig(providerKey, "enabled", false);
    setProviderConfig(providerKey, "apiKey", defaults.apiKey);
    setProviderConfig(
      providerKey,
      "endpoint",
      meta.fields.includes("endpoint") ? (defaults.endpoint ?? "") : "",
    );
    setProviderConfig(providerKey, "proxyUrl", "");
    setProviderConfig(providerKey, "deploymentName", "");
    setProviderConfig(providerKey, "apiVersion", "");
    setProviderConfig(providerKey, "contextWindow", undefined);
    setProviderConfig(providerKey, "maxOutputTokens", undefined);
    resetCheckResult();
    router.push("/console/models");
  };

  const handleCheckConnection = async () => {
    if (!canCheck) return;
    const credential =
      providerKey === "ollama"
        ? config.apiKey.trim() || "ollama"
        : config.apiKey.trim();
    resetCheckResult();
    const generation = checkGeneration.current;
    setChecking(true);
    try {
      await checkModelConnection(checkModel, credential);
      if (generation !== checkGeneration.current) return;
      setCheckResult({
        type: "success",
        message: `连接成功，Key 与模型 ${checkModel.name} 可用。`,
      });
    } catch (error) {
      if (generation !== checkGeneration.current) return;
      setCheckResult({
        type: "error",
        message: connectionCheckMessage(error, checkModel.name),
      });
    } finally {
      setChecking(false);
    }
  };

  const endpointHelp =
    providerKey === "deepseek"
      ? "默认使用 DeepSeek 官方接口，也支持自定义 OpenAI 兼容地址。"
      : providerKey === "ollama"
        ? "Ollama 本地服务默认无需 API Key，请确认本地服务已启动。"
        : "填写服务商的 API 地址（OpenAI 兼容接口）。";

  return (
    <ConsoleScrollPage>
      <ConsolePageHeader
        back={{ href: "/console/models", label: "返回模型管理" }}
        title={
          <span className="inline-flex items-center gap-3">
            <Icon size={32} aria-hidden="true" />
            <span>{meta.name}</span>
          </span>
        }
        subtitle={
          <span className="inline-flex flex-wrap items-center gap-x-2 gap-y-1">
            <span>{meta.description}</span>
            <span
              className="inline-block h-3 w-px"
              style={{ background: "var(--border-subtle)" }}
              aria-hidden="true"
            />
            <span className="inline-flex items-center gap-1.5">
              <span
                className="inline-block h-1.5 w-1.5 rounded-full"
                style={{
                  background:
                    !meta.requiresApiKey || configured
                      ? token.colorSuccess
                      : "var(--border-subtle)",
                }}
                aria-hidden="true"
              />
              {!meta.requiresApiKey
                ? "无需密钥"
                : configured
                  ? "密钥已配置"
                  : "密钥未配置"}
            </span>
            <span
              className="inline-block h-3 w-px"
              style={{ background: "var(--border-subtle)" }}
              aria-hidden="true"
            />
            <span className="inline-flex items-center gap-1.5">
              <span
                className="inline-block h-1.5 w-1.5 rounded-full"
                style={{ background: connectionDotColor }}
                aria-hidden="true"
              />
              {connectionStatus}
            </span>
          </span>
        }
        actions={
          <div className="flex items-center gap-2.5 text-[13px]">
            <span
              style={{
                color: config.enabled
                  ? "var(--text-primary)"
                  : "var(--text-secondary)",
              }}
            >
              {config.enabled ? "已启用" : "已停用"}
            </span>
            <Switch
              aria-label={`启用 ${meta.name}`}
              checked={config.enabled}
              onChange={(checked) => handleConfigUpdate("enabled", checked)}
            />
          </div>
        }
      />

      <OnboardingContextBanner slot="provider-detail" />
      <ConsoleCard>
        <h2
          className="m-0 text-base font-semibold"
          style={{ color: "var(--text-primary)" }}
        >
          API 连接
        </h2>
        <p
          className="mb-0 mt-1 text-[13px] leading-5"
          style={{ color: "var(--text-secondary)" }}
        >
          设置访问凭据与服务地址
        </p>

        {meta.requiresApiKey && (
          <div className="mt-6">
            <div className="mb-2 flex items-center justify-between gap-3">
              <span
                className="text-[13px] font-medium"
                style={{ color: "var(--text-primary)" }}
              >
                API Key
              </span>
              {configured && !keyEditing && (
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
            {keyEditing ? (
              <div className="flex flex-col gap-2">
                <Input.Password
                  id="provider-api-key"
                  autoComplete="new-password"
                  placeholder={configured ? "输入新的 API Key" : "输入 API Key"}
                  prefix={<Lock size={14} aria-hidden="true" />}
                  status={keyError ? "error" : undefined}
                  value={keyDraft}
                  onChange={(event) => {
                    setKeyDraft(event.target.value);
                    if (keyError) setKeyError(null);
                  }}
                  onPressEnter={handleSaveKey}
                />
                <div className="flex flex-wrap items-center gap-2">
                  <Button type="primary" onClick={handleSaveKey}>
                    确认密钥配置
                  </Button>
                  {configured && (
                    <Button onClick={handleCancelKeyEdit}>取消</Button>
                  )}
                  {keyError && (
                    <span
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
                  API Key 已设置
                </span>
                <span
                  className="text-xs"
                  style={{ color: "var(--text-secondary)" }}
                >
                  内容安全隐藏
                </span>
              </div>
            )}
            {keyNotice && (
              <p
                role="status"
                className="mb-0 mt-2 text-xs"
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
          <div className="mt-6">
            <label
              htmlFor="provider-endpoint"
              className="mb-2 block text-[13px] font-medium"
              style={{ color: "var(--text-primary)" }}
            >
              {meta.endpointLabel ?? "Base URL"}
            </label>
            <Input
              id="provider-endpoint"
              placeholder="请输入 Endpoint"
              value={config.endpoint ?? ""}
              onChange={(event) =>
                handleConfigUpdate("endpoint", event.target.value)
              }
            />
            <p
              className="mb-0 mt-1.5 text-xs"
              style={{ color: "var(--text-secondary)" }}
            >
              {endpointHelp}
            </p>
          </div>
        )}

        {meta.fields.includes("proxyUrl") && (
          <div className="mt-6">
            <label
              htmlFor="provider-proxy-url"
              className="mb-2 block text-[13px] font-medium"
              style={{ color: "var(--text-primary)" }}
            >
              Proxy URL（可选）
            </label>
            <Input
              id="provider-proxy-url"
              placeholder="请输入代理 URL"
              value={config.proxyUrl ?? ""}
              onChange={(event) =>
                handleConfigUpdate("proxyUrl", event.target.value)
              }
            />
            <p
              className="mb-0 mt-1.5 text-xs"
              style={{ color: "var(--text-secondary)" }}
            >
              仅在使用自定义代理或网关地址时填写。
            </p>
          </div>
        )}

        {meta.fields.includes("deploymentName") && (
          <div className="mt-6 grid gap-4 sm:grid-cols-2">
            <div>
              <label
                htmlFor="provider-deployment-name"
                className="mb-2 block text-[13px] font-medium"
                style={{ color: "var(--text-primary)" }}
              >
                Deployment Name
              </label>
              <Input
                id="provider-deployment-name"
                placeholder="请输入 Deployment Name"
                value={config.deploymentName ?? ""}
                onChange={(event) =>
                  handleConfigUpdate("deploymentName", event.target.value)
                }
              />
            </div>
            <div>
              <label
                htmlFor="provider-api-version"
                className="mb-2 block text-[13px] font-medium"
                style={{ color: "var(--text-primary)" }}
              >
                API Version
              </label>
              <Input
                id="provider-api-version"
                placeholder="请输入 API Version"
                value={config.apiVersion ?? ""}
                onChange={(event) =>
                  handleConfigUpdate("apiVersion", event.target.value)
                }
              />
            </div>
          </div>
        )}

        <details
          className="group mt-6 border-t pt-4"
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
                htmlFor="provider-context-window"
                className="mb-2 block text-[13px] font-medium"
                style={{ color: "var(--text-primary)" }}
              >
                上下文窗口
              </label>
              <InputNumber
                id="provider-context-window"
                className="w-full"
                style={{ width: "100%" }}
                controls={false}
                min={1024}
                max={2000000}
                step={1024}
                precision={0}
                placeholder="使用默认值"
                value={config.contextWindow}
                onChange={(value) =>
                  handleConfigUpdate(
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
                htmlFor="provider-max-output"
                className="mb-2 block text-[13px] font-medium"
                style={{ color: "var(--text-primary)" }}
              >
                单次最大输出
              </label>
              <InputNumber
                id="provider-max-output"
                className="w-full"
                style={{ width: "100%" }}
                controls={false}
                min={1}
                max={2000000}
                step={1024}
                precision={0}
                placeholder="使用默认值"
                value={config.maxOutputTokens}
                onChange={(value) =>
                  handleConfigUpdate(
                    "maxOutputTokens",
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

        <div
          className="mt-6 flex flex-wrap items-center justify-between gap-x-6 gap-y-3 border-t pt-4"
          style={{ borderColor: "var(--border-subtle)" }}
        >
          <div
            className="min-w-0 flex-1 text-xs leading-5"
            style={{ color: "var(--text-secondary)" }}
          >
            {saveState === "saved" ? (
              <span
                data-testid="config-save-state"
                className="inline-flex items-center gap-1"
                style={{ color: token.colorSuccess }}
              >
                <CheckCircle2 size={14} aria-hidden="true" />
                已保存
              </span>
            ) : (
              <span>修改会自动保存在本地</span>
            )}
            <p className="m-0 mt-1">
              检查使用当前 Key 与模型
              {checkModel.name || "（暂无可用模型）"}
              ，不会保存或展示 Key。
            </p>
          </div>
          <Button
            type="primary"
            loading={checking}
            disabled={!canCheck}
            onClick={() => void handleCheckConnection()}
          >
            检查连接
          </Button>
        </div>

        {checkResult && (
          <Alert
            className="mt-3"
            showIcon
            type={checkResult.type}
            title={checkResult.message}
          />
        )}
      </ConsoleCard>

      {added && (
        <div
          className="mt-6 border-t pt-4"
          style={{ borderColor: "var(--border-subtle)" }}
        >
          <Popconfirm
            title="移除服务商配置？"
            description="将清除该服务商的密钥、地址与启用状态，之后可在服务商目录中重新添加。"
            okText="移除"
            cancelText="取消"
            okButtonProps={{ danger: true }}
            onConfirm={handleRemoveConfig}
          >
            <Button
              type="text"
              size="small"
              danger
              className="-ml-2 h-8 px-2 text-xs"
            >
              移除服务商配置
            </Button>
          </Popconfirm>
        </div>
      )}
    </ConsoleScrollPage>
  );
}
