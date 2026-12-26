"use client";

import { useMemo, useState } from "react";
import { Button, Input, Modal, Tag } from "antd";
import { ChevronRight, Plus, Search } from "lucide-react";
import { useRouter } from "next/navigation";
import {
  ConsoleEmptyHint,
  ConsolePageHeader,
  ConsoleScrollPage,
  ConsoleSectionHeader,
} from "@/features/AIConsole/ConsolePage";
import { OnboardingContextBanner } from "@/features/Onboarding/OnboardingContextBanner";
import { SettingsPageTitle } from "@/features/Settings/components/SettingsPrimitives";
import { SettingsTopicHelpButton } from "@/features/Settings/components/SettingsTopicHelp";
import { HELP_TOPIC_IDS } from "@/features/Settings/helpContent";
import { useApiStore } from "@/store/useApiStore";
import { useChatModelStore } from "@/store/useChatModelStore";
import {
  isProviderAdded,
  isProviderConfigured,
  PROVIDER_LIST,
  type ProviderMeta,
} from "./providers";
import { TrialModelCard } from "./TrialModelCard";

const searchIconColor = "var(--text-secondary)";

function ProviderSummaryCard({
  meta,
  enabled,
  configured,
  isCurrentChatProvider,
  onManage,
}: {
  meta: ProviderMeta;
  enabled: boolean;
  configured: boolean;
  isCurrentChatProvider: boolean;
  onManage: () => void;
}) {
  const Icon = meta.icon;

  return (
    <div
      data-testid={`provider-row-${meta.key}`}
      className="flex flex-col justify-between gap-3 rounded-xl border bg-[var(--ds-surface-raised)] p-4 transition-colors hover:bg-[var(--surface-hover)]"
      style={{
        borderColor: isCurrentChatProvider
          ? "var(--ds-accent-border)"
          : "var(--border-subtle)",
        boxShadow: "var(--ds-shadow-card)",
      }}
    >
      <div className="flex items-start gap-3">
        <Icon size={36} />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <span
              className="truncate text-sm font-semibold"
              style={{ color: "var(--text-primary)" }}
            >
              {meta.name}
            </span>
            {isCurrentChatProvider && (
              <Tag color="blue" className="m-0">
                当前使用
              </Tag>
            )}
          </div>
          <div
            className="mt-0.5 truncate text-xs"
            style={{ color: "var(--text-secondary)" }}
          >
            {meta.description}
          </div>
        </div>
      </div>

      <div
        className="flex flex-wrap items-center justify-between gap-2 border-t pt-2.5"
        style={{ borderColor: "var(--border-subtle)" }}
      >
        <div className="flex flex-wrap items-center gap-1.5">
          <Tag color={enabled ? "green" : "default"} className="m-0">
            {enabled ? "已启用" : "未启用"}
          </Tag>
          <span className="text-xs" style={{ color: "var(--text-secondary)" }}>
            {!meta.requiresApiKey
              ? "无需密钥"
              : configured
                ? "密钥已设置"
                : "未填密钥"}
          </span>
        </div>
        <Button size="small" onClick={onManage}>
          管理配置
        </Button>
      </div>
    </div>
  );
}

function ProviderCatalogCard({
  meta,
  added,
  onOpen,
}: {
  meta: ProviderMeta;
  added: boolean;
  onOpen: () => void;
}) {
  const Icon = meta.icon;

  return (
    <button
      type="button"
      data-testid={`provider-catalog-${meta.key}`}
      className="flex min-h-16 w-full cursor-pointer items-center gap-2.5 rounded-[10px] border bg-[var(--surface-main)] px-3 py-3 text-left transition-colors hover:bg-[var(--surface-hover)] active:bg-[var(--surface-selected)] focus-visible:outline-2 focus-visible:outline-offset-2 sm:gap-3 sm:px-3.5"
      style={{
        borderColor: "var(--border-subtle)",
        color: "var(--text-primary)",
      }}
      onClick={onOpen}
    >
      <Icon size={28} />
      <span className="min-w-0 flex-1">
        <span className="block truncate text-[13px] font-medium">
          {meta.name}
        </span>
        <span
          className="block truncate text-[11px]"
          style={{ color: "var(--text-secondary)" }}
        >
          {added ? "已添加 · 点击管理" : meta.description}
        </span>
      </span>
      <ChevronRight
        size={16}
        aria-hidden="true"
        style={{ color: "var(--text-secondary)" }}
      />
    </button>
  );
}

/**
 * 模型管理首页（#60 + RFC-67 §4.2 & §8）：
 * - 沿用「星空苏打」A 版体验卡（由服务端能力真实显隐）与双列服务商列表（手机单列）；
 * - 标题右侧「＋ 添加服务商」打开可搜索服务商网格弹窗，选中即关闭弹窗进入二级配置页（无叠窗）。
 */
export function ModelManagementPage() {
  const router = useRouter();
  const config = useApiStore((state) => state.config);
  const chatSelection = useChatModelStore((state) => state.selection);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [query, setQuery] = useState("");

  const addedProviders = useMemo(
    () =>
      PROVIDER_LIST.filter((meta) =>
        isProviderAdded(meta.key, config[meta.key]),
      ),
    [config],
  );

  const pickerProviders = useMemo(() => {
    const term = query.trim().toLowerCase();
    const unadded = PROVIDER_LIST.filter(
      (meta) => !isProviderAdded(meta.key, config[meta.key]),
    );
    const source = unadded.length > 0 ? unadded : PROVIDER_LIST;
    return source.filter(
      (meta) =>
        !term ||
        meta.name.toLowerCase().includes(term) ||
        meta.key.toLowerCase().includes(term) ||
        meta.description.toLowerCase().includes(term),
    );
  }, [config, query]);

  const openProvider = (key: ProviderMeta["key"]) => {
    setPickerOpen(false);
    setQuery("");
    router.push(`/console/models/${key}`);
  };

  const openPicker = () => {
    setQuery("");
    setPickerOpen(true);
  };

  return (
    <ConsoleScrollPage>
      <ConsolePageHeader
        title={
          <span className="inline-flex items-center gap-2">
            <SettingsPageTitle lead="模型" accent="管理" as="span" />
            <SettingsTopicHelpButton
              topicId={HELP_TOPIC_IDS.MODELS}
              ariaLabel="查看模型管理帮助说明"
            />
          </span>
        }
        subtitle="配置和管理你使用的 AI 模型服务商与官方体验通道。"
        actions={
          <Button
            type="primary"
            icon={<Plus size={15} aria-hidden="true" />}
            data-testid="add-provider-button"
            onClick={openPicker}
          >
            添加服务商
          </Button>
        }
      />

      <OnboardingContextBanner slot="models" />
      <TrialModelCard />

      <section className="mb-8" data-testid="added-providers-section">
        <ConsoleSectionHeader
          title="个人模型服务商"
          meta={`${addedProviders.length} 个`}
        />
        {addedProviders.length === 0 ? (
          <div
            data-testid="empty-providers-state"
            className="flex flex-col items-start gap-3 rounded-xl border border-dashed px-4 py-5"
            style={{
              borderColor: "var(--ds-border-default)",
              background: "var(--ds-surface-sunken)",
            }}
          >
            <ConsoleEmptyHint className="py-0">
              尚未添加个人模型服务商。点击右上角「添加服务商」选择常用模型平台，或使用上方体验通道。
            </ConsoleEmptyHint>
            <Button
              size="small"
              icon={<Plus size={14} aria-hidden="true" />}
              data-testid="empty-add-provider-button"
              onClick={openPicker}
            >
              选择服务商开始配置
            </Button>
          </div>
        ) : (
          <div
            data-testid="added-providers-grid"
            className="grid grid-cols-1 gap-3 md:grid-cols-2"
          >
            {addedProviders.map((meta) => (
              <ProviderSummaryCard
                key={meta.key}
                enabled={config[meta.key].enabled}
                configured={isProviderConfigured(meta.key, config[meta.key])}
                isCurrentChatProvider={chatSelection?.provider === meta.key}
                meta={meta}
                onManage={() => openProvider(meta.key)}
              />
            ))}
          </div>
        )}
      </section>

      <Modal
        open={pickerOpen}
        title="添加模型服务商"
        footer={null}
        width={680}
        onCancel={() => {
          setPickerOpen(false);
          setQuery("");
        }}
      >
        <div data-testid="add-provider-modal" className="flex flex-col gap-4 pt-1">
          <Input
            allowClear
            autoFocus
            aria-label="搜索服务商"
            placeholder="搜索服务商名称或标识…"
            prefix={
              <Search
                size={14}
                aria-hidden="true"
                style={{ color: searchIconColor }}
              />
            }
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
          {pickerProviders.length === 0 ? (
            <ConsoleEmptyHint>没有匹配的服务商。</ConsoleEmptyHint>
          ) : (
            <div className="grid max-h-[420px] grid-cols-1 gap-2.5 overflow-y-auto pr-0.5 sm:grid-cols-2 md:grid-cols-3">
              {pickerProviders.map((meta) => (
                <ProviderCatalogCard
                  key={meta.key}
                  meta={meta}
                  added={isProviderAdded(meta.key, config[meta.key])}
                  onOpen={() => openProvider(meta.key)}
                />
              ))}
            </div>
          )}
        </div>
      </Modal>
    </ConsoleScrollPage>
  );
}
