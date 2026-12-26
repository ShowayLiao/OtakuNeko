"use client";

import { useCallback, useEffect, useState, type MouseEvent } from "react";
import { Button, Modal, Popconfirm, theme } from "antd";
import { useParams, useRouter } from "next/navigation";
import {
  ConsoleCard,
  ConsolePageHeader,
  ConsoleScrollPage,
} from "@/features/AIConsole/ConsolePage";
import { OnboardingContextBanner } from "@/features/Onboarding/OnboardingContextBanner";
import { SettingsTopicHelpButton } from "@/features/Settings/components/SettingsTopicHelp";
import { HELP_TOPIC_IDS } from "@/features/Settings/helpContent";
import {
  DEFAULT_PROVIDER_CONFIG,
  useApiStore,
  type ProviderKey,
} from "@/store/useApiStore";
import {
  ProviderSettingsForm,
  type ProviderCheckResult,
} from "./ProviderSettingsForm";
import {
  isProviderAdded,
  isProviderConfigured,
  isProviderKey,
  PROVIDERS,
} from "./providers";

/** 独立服务商配置页：受控草稿编辑、显式保存/取消、未保存离开提示与连接检查。 */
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
  const meta = PROVIDERS[providerKey];
  const Icon = meta.icon;

  const [isDirty, setIsDirty] = useState(false);
  const [leaveConfirmOpen, setLeaveConfirmOpen] = useState(false);
  const [connectionState, setConnectionState] = useState<{
    checking: boolean;
    result: ProviderCheckResult | null;
  }>({ checking: false, result: null });

  const configured = isProviderConfigured(providerKey, config);
  const added = isProviderAdded(providerKey, config);

  const connectionStatus = connectionState.checking
    ? "连接检查中"
    : connectionState.result?.type === "success"
      ? "连接正常"
      : connectionState.result?.type === "error"
        ? "连接失败"
        : "连接未检测";

  const connectionDotColor = connectionState.checking
    ? token.colorInfo
    : connectionState.result?.type === "success"
      ? token.colorSuccess
      : connectionState.result?.type === "error"
        ? token.colorError
        : "var(--border-subtle)";

  useEffect(() => {
    if (!isDirty) return;
    const handleBeforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", handleBeforeUnload);
    return () => {
      window.removeEventListener("beforeunload", handleBeforeUnload);
    };
  }, [isDirty]);

  const handleBackClick = useCallback(
    (event: MouseEvent<HTMLAnchorElement>) => {
      if (!isDirty) return;
      event.preventDefault();
      setLeaveConfirmOpen(true);
    },
    [isDirty],
  );

  const handleConfirmLeave = () => {
    setLeaveConfirmOpen(false);
    setIsDirty(false);
    router.push("/console/models");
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
    setIsDirty(false);
    router.push("/console/models");
  };

  return (
    <ConsoleScrollPage>
      <ConsolePageHeader
        back={{
          href: "/console/models",
          label: "返回模型管理",
          onClick: handleBackClick,
        }}
        title={
          <span className="inline-flex items-center gap-3">
            <Icon size={32} aria-hidden="true" />
            <span>{meta.name}</span>
            <SettingsTopicHelpButton
              topicId={HELP_TOPIC_IDS.MODELS_PROVIDER}
              ariaLabel={`查看 ${meta.name} 配置帮助说明`}
            />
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
          className="mb-4 mt-1 text-[13px] leading-5"
          style={{ color: "var(--text-secondary)" }}
        >
          设置访问凭据与服务地址；修改先暂存在草稿中，点击保存后生效并可验证连接。
        </p>

        <ProviderSettingsForm
          providerKey={providerKey}
          onDirtyChange={setIsDirty}
          onConnectionStatusChange={setConnectionState}
        />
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

      <Modal
        open={leaveConfirmOpen}
        title="放弃未保存的更改？"
        okText="放弃更改并返回"
        cancelText="继续编辑"
        okButtonProps={{ danger: true }}
        onOk={handleConfirmLeave}
        onCancel={() => setLeaveConfirmOpen(false)}
      >
        <p className="m-0 text-sm" style={{ color: "var(--text-secondary)" }}>
          当前服务商表单存在未保存的草稿修改，返回模型管理后这些未保存内容将被丢弃。
        </p>
      </Modal>
    </ConsoleScrollPage>
  );
}
