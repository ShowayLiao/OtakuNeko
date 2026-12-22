"use client";

import { useFeatureStore } from "@/stores/useFeatureStore";
import { Button, Modal, Spin, Tag, theme } from "antd";

import {
  AdvancedSettingsDisclosure,
  SettingsKeyValue,
  SettingsRow,
  SettingsSection,
  SettingsSwitch,
} from "@/features/Settings/components/SettingsPrimitives";
import { LEARNING_TOGGLES } from "./personalSettingsSupport";
import { PersonalBackgroundPanel } from "./PersonalBackgroundPanel";
import type { PersonalSettingsController } from "./usePersonalSettingsController";

export function PersonalLearningPanel({
  controller,
}: {
  controller: PersonalSettingsController;
}) {
  const restricted = useFeatureStore(s=>s.snapshot?.capabilities?.personal_background_learning.available === false);
  const { token } = theme.useToken();
  const {
    settings,
    settingsLoading,
    settingsError,
    savingKey,
    informed,
    feedback,
    feedbackColor,
    learningConsentOpen,
    setLearningConsentOpen,
    advancedItems,
    otherBudgetItems,
    loadSettings,
    handleToggle,
  } = controller;

  const renderLearningToggle = (
    toggle: (typeof LEARNING_TOGGLES)[number],
  ) => (
    <SettingsRow
      key={toggle.key}
      title={toggle.label}
      description={toggle.description}
      control={
        <SettingsSwitch
          checked={settings?.[toggle.key] ?? false}
          disabled={!settings || savingKey !== null || (restricted && ["incremental_enabled","dreaming_enabled","external_sources_enabled"].includes(toggle.key))}
          loading={savingKey === toggle.key}
          aria-label={toggle.label}
          onChange={() => void handleToggle(toggle.key)}
        />
      }
    />
  );

  return (
    <div
      role="tabpanel"
      id="personalization-panel-learning"
      aria-labelledby="personalization-tab-learning"
      className="space-y-5"
    >
      <SettingsSection
        title="学习设置"
        description="修改后立即保存。历史对话和外部来源仍受各自授权范围约束。"
        extra={
          settings ? (
            <>
              <span
                className="text-xs"
                style={{ color: "var(--text-secondary)" }}
              >
                告知状态
              </span>
              {informed ? (
                <Tag color="success" className="m-0">
                  已告知
                </Tag>
              ) : (
                <Tag color="warning" className="m-0">
                  未告知
                </Tag>
              )}
            </>
          ) : null
        }
      >
        {settingsLoading && !settings ? (
          <div className="flex justify-center py-8">
            <Spin size="small" />
          </div>
        ) : settingsError && !settings ? (
          <div className="py-4">
            <div className="flex flex-wrap items-center gap-3">
              <span
                className="text-[13px] font-medium"
                style={{ color: token.colorError }}
              >
                学习设置加载失败
              </span>
              <Button size="small" onClick={() => void loadSettings()}>
                重试
              </Button>
            </div>
            <p
              className="m-0 mt-1 text-[13px]"
              style={{ color: "var(--text-secondary)" }}
            >
              {settingsError}
            </p>
          </div>
        ) : settings ? (
          <>
            {settingsError ? (
              <div className="mb-2 flex flex-wrap items-center gap-3">
                <span
                  className="text-[13px]"
                  style={{ color: token.colorWarning }}
                >
                  重新加载最新设置失败，当前展示的可能是旧数据。
                </span>
                <Button size="small" onClick={() => void loadSettings()}>
                  重试
                </Button>
              </div>
            ) : null}
            {feedback ? (
              <p
                role="status"
                className="m-0 mb-2 text-[13px]"
                style={{ color: feedbackColor }}
              >
                {feedback.text}
              </p>
            ) : null}

            {settings?.dreaming_enabled && !informed ? (
              <p
                role="status"
                className="mb-3 rounded-md border px-3 py-2 text-[13px]"
                style={{
                  borderColor: "var(--border-subtle)",
                  color: token.colorWarning,
                }}
              >
                记忆整理设置已开启，但尚未完成必要告知，因此暂不会运行。确认前会说明读取的信息、运行时机、用途和关闭方式。
              </p>
            ) : null}

            <div aria-label="个性化学习" className="mb-4">
              <h3
                className="mb-1 mt-0 text-sm font-semibold"
                style={{ color: "var(--text-primary)" }}
              >
                个性化学习
              </h3>
              {LEARNING_TOGGLES.slice(0, 3).map(renderLearningToggle)}
            </div>
            <div aria-label="学习来源">
              <h3
                className="mb-1 mt-0 text-sm font-semibold"
                style={{ color: "var(--text-primary)" }}
              >
                学习来源
              </h3>
              {LEARNING_TOGGLES.slice(3).map(renderLearningToggle)}
            </div>

            <AdvancedSettingsDisclosure className="mt-2">
              <SettingsKeyValue items={advancedItems} />
              {otherBudgetItems.length > 0 ? (
                <div className="mt-4">
                  <h3
                    className="mb-2 mt-0 text-xs font-semibold"
                    style={{ color: "var(--text-secondary)" }}
                  >
                    预算其他字段
                  </h3>
                  <SettingsKeyValue items={otherBudgetItems} />
                </div>
              ) : null}
            </AdvancedSettingsDisclosure>
          </>
        ) : null}
        <Modal
          title="开启记忆整理"
          open={learningConsentOpen}
          onCancel={() =>
            savingKey === null && setLearningConsentOpen(false)
          }
          onOk={() => void handleToggle("dreaming_enabled", true)}
          okText="同意并开启"
          cancelText="暂不开启"
          confirmLoading={savingKey === "dreaming_enabled"}
        >
          <div className="space-y-3 text-[13px] leading-6">
            <p className="m-0">
              记忆整理会在后台任务运行时，处理已获授权来源中新登记的记忆证据，并归纳已有记忆，用于改善后续对话中的个性化参考。
            </p>
            <p className="m-0">
              历史对话回看和外部数据来源仍分别受各自开关及来源授权控制；开启记忆整理不会扩大这些访问范围。
            </p>
            <p className="m-0">
              后台任务只有在服务端模型、执行能力和预算均允许时才会派发。你可以随时关闭「记忆整理」来停止后续整理任务。
            </p>
          </div>
        </Modal>
      </SettingsSection>
      {!restricted && <PersonalBackgroundPanel controller={controller} />}
    </div>
  );
}
