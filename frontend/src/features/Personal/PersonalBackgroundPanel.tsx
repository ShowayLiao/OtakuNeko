"use client";

import { Button, InputNumber, Select, Tag, theme } from "antd";

import {
  AdvancedSettingsDisclosure,
  SettingsKeyValue,
  SettingsRow,
  SettingsSection,
} from "@/features/Settings/components/SettingsPrimitives";
import type { ReasoningSelection } from "@/store/useChatModelStore";
import { formatTimestamp } from "./personalSettingsSupport";
import type { PersonalSettingsController } from "./usePersonalSettingsController";

export function PersonalBackgroundPanel({
  controller,
}: {
  controller: PersonalSettingsController;
}) {
  const { token } = theme.useToken();
  const {
    settingsLoading,
    settings,
    effectiveBudget,
    effectiveBudgetItems,
    backgroundRuntime,
    backgroundRuntimeText,
    configuredBackgroundModels,
    selectedBackgroundModelKey,
    setBackgroundModelKey,
    backgroundReasoning,
    setBackgroundReasoning,
    backgroundReasoningOptions,
    backgroundReasoningError,
    backgroundModelAction,
    backgroundModelFeedback,
    handleAuthorizeBackgroundModel,
    handleRevokeBackgroundModel,
    budgetLimits,
    budgetDraft,
    setBudgetDraft,
    budgetSaving,
    handleSaveBudget,
    budgetReadOnlyItems,
    budgetItems,
    otherBudgetItems,
  } = controller;

  return (
    <SettingsSection
      title="后台能力与预算"
      description="后台运行状态与用户设置分开显示；后台任务只在服务端具备执行能力时派发。"
    >
      {settingsLoading && !settings ? (
        <p
          className="m-0 py-6 text-center text-[13px]"
          style={{ color: token.colorTextTertiary }}
        >
          正在加载预算信息…
        </p>
      ) : effectiveBudgetItems.length > 0 ? (
        <>
          <section aria-label="后台模型配置" className="mb-4">
            <h3
              className="mb-1 mt-0 text-sm font-semibold"
              style={{ color: "var(--text-primary)" }}
            >
              后台模型
            </h3>
            <p
              className="mb-3 mt-0 text-[13px]"
              style={{ color: "var(--text-secondary)" }}
            >
              选择已配置的模型并明确授权后台学习使用。凭据只保存在当前后端进程内；重启后需要重新授权。
            </p>
            {configuredBackgroundModels.length === 0 ? (
              <p
                className="m-0 text-[13px]"
                style={{ color: token.colorTextTertiary }}
              >
                尚无已启用且兼容工具调用的模型，请先在模型管理中配置。
              </p>
            ) : (
              <div className="grid gap-2 md:grid-cols-[minmax(0,2fr)_minmax(10rem,1fr)_auto_auto]">
                <Select
                  aria-label="后台分析模型"
                  value={selectedBackgroundModelKey || undefined}
                  options={configuredBackgroundModels.map((model) => ({
                    value: `${model.provider}:${model.id}`,
                    label: `${model.name} · ${model.provider}`,
                  }))}
                  onChange={setBackgroundModelKey}
                />
                <Select
                  aria-label="后台思考强度"
                  value={backgroundReasoning}
                  options={backgroundReasoningOptions.map((value) => ({
                    value,
                    label: (
                      {
                        off: "关闭",
                        auto: "自动",
                        low: "低",
                        high: "高",
                        max: "最高",
                      } as const
                    )[value],
                  }))}
                  onChange={(value: ReasoningSelection) =>
                    setBackgroundReasoning(value)
                  }
                />
                <Button
                  type="primary"
                  disabled={
                    !backgroundRuntime?.available ||
                    Boolean(backgroundReasoningError)
                  }
                  loading={backgroundModelAction === "authorize"}
                  onClick={() => void handleAuthorizeBackgroundModel()}
                >
                  {backgroundRuntime?.model_authorized
                    ? "更新授权"
                    : "授权后台使用"}
                </Button>
                {backgroundRuntime?.model_authorized ? (
                  <Button
                    danger
                    loading={backgroundModelAction === "revoke"}
                    onClick={() => void handleRevokeBackgroundModel()}
                  >
                    撤销授权
                  </Button>
                ) : null}
              </div>
            )}
            {backgroundReasoningError ? (
              <p
                role="status"
                className="mb-0 mt-2 text-xs"
                style={{ color: token.colorWarning }}
              >
                {backgroundReasoningError}
              </p>
            ) : null}
            {backgroundModelFeedback ? (
              <p
                role="status"
                className="mb-0 mt-2 text-xs"
                style={{
                  color:
                    backgroundModelFeedback.kind === "error"
                      ? token.colorError
                      : backgroundModelFeedback.kind === "warning"
                        ? token.colorWarning
                        : token.colorSuccess,
                }}
              >
                {backgroundModelFeedback.text}
              </p>
            ) : null}
          </section>
          <SettingsRow
            title="后台执行能力"
            description={backgroundRuntimeText}
            control={
              <Tag
                color={backgroundRuntime?.available ? "success" : "warning"}
                className="m-0"
              >
                {backgroundRuntime?.available ? "可用" : "不可用"}
              </Tag>
            }
          />
          <SettingsRow
            title="最近一次收集"
            description={
              backgroundRuntime == null
                ? "状态暂不可用"
                : backgroundRuntime.last_consumed_at
                  ? formatTimestamp(backgroundRuntime.last_consumed_at)
                  : "尚未收集"
            }
            control={null}
          />
          <SettingsRow
            title="待分析证据"
            description={
              backgroundRuntime == null
                ? "状态暂不可用"
                : backgroundRuntime.pending_evidence_count == null
                  ? "状态暂不可用"
                  : backgroundRuntime.pending_evidence_count > 0
                    ? `${backgroundRuntime.pending_evidence_count} 条`
                    : "暂无待分析证据"
            }
            control={null}
          />
          <AdvancedSettingsDisclosure className="mt-3" title="高级运行信息">
            {effectiveBudget ? (
              <div className="space-y-3">
                {budgetLimits && budgetDraft ? (
                  <>
                    <SettingsRow
                      title="单次运行证据上限"
                      description={`1–${budgetLimits.max_evidence_items_per_run} 条；部署上限 ${budgetLimits.max_evidence_items_per_run} 条/次，可上调或下调。证据越多越可能超出模型上下文。`}
                      control={
                        <InputNumber
                          aria-label="单次运行证据上限"
                          min={1}
                          max={budgetLimits.max_evidence_items_per_run}
                          precision={0}
                          value={budgetDraft.max_evidence_items_per_run}
                          onChange={(value) =>
                            setBudgetDraft((current) =>
                              current === null
                                ? current
                                : {
                                    ...current,
                                    max_evidence_items_per_run:
                                      typeof value === "number"
                                        ? value
                                        : current.max_evidence_items_per_run,
                                  },
                            )
                          }
                        />
                      }
                    />
                    <SettingsRow
                      title="每日后台运行上限"
                      description={`1–${budgetLimits.max_runs_per_day} 次；部署上限 ${budgetLimits.max_runs_per_day} 次/日，可上调或下调。`}
                      control={
                        <InputNumber
                          aria-label="每日后台运行上限"
                          min={1}
                          max={budgetLimits.max_runs_per_day}
                          precision={0}
                          value={budgetDraft.max_runs_per_day}
                          onChange={(value) =>
                            setBudgetDraft((current) =>
                              current === null
                                ? current
                                : {
                                    ...current,
                                    max_runs_per_day:
                                      typeof value === "number"
                                        ? value
                                        : current.max_runs_per_day,
                                  },
                            )
                          }
                        />
                      }
                    />
                    <div className="flex items-center gap-2">
                      <Button
                        size="small"
                        type="primary"
                        loading={budgetSaving}
                        onClick={() => void handleSaveBudget()}
                      >
                        保存运行额度
                      </Button>
                      <span
                        className="text-[12px]"
                        style={{ color: token.colorWarning }}
                      >
                        注意：上调运行上限会增加后台模型调用与 token
                        消耗，请谨慎调整；下调后，超出新额度的排队任务不会执行。
                      </span>
                    </div>
                    <SettingsKeyValue items={budgetReadOnlyItems} />
                  </>
                ) : (
                  <>
                    <SettingsKeyValue items={effectiveBudgetItems} />
                    <SettingsRow
                      title="预算日期（UTC）"
                      description={effectiveBudget.utc_date}
                      control={null}
                    />
                  </>
                )}
              </div>
            ) : (
              <p className="m-0 text-[13px]">预算信息暂不可用。</p>
            )}
            {budgetItems.length > 0 && !(budgetLimits && budgetDraft) ? (
              <div className="mt-3">
                <SettingsKeyValue items={budgetItems} />
              </div>
            ) : null}
            {otherBudgetItems.length > 0 ? (
              <div className="mt-3">
                <SettingsKeyValue items={otherBudgetItems} />
              </div>
            ) : null}
          </AdvancedSettingsDisclosure>
        </>
      ) : (
        <p
          className="m-0 py-6 text-center text-[13px]"
          style={{ color: token.colorTextTertiary }}
        >
          {controller.settingsError
            ? "运行预算信息加载失败，请重试。"
            : "运行预算信息暂不可用。"}
        </p>
      )}
    </SettingsSection>
  );
}
