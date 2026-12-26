"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { App, Button, Tag, theme } from "antd";
import { Check, Info, Plus } from "lucide-react";
import {
  ConsoleEmptyHint,
  ConsoleSectionHeader,
} from "../AIConsole/ConsolePage";
import { PERSONALIZATION_PATH } from "../AIConsole/nav";
import {
  SettingsLayout,
  SettingsPageHeader,
  SettingsPageTitle,
} from "../Settings/components/SettingsPrimitives";
import { saveStylePreferences } from "./storage";
import { useStylePreferences } from "./useStylePreferences";
import {
  BUILTIN_STYLE_PROFILES,
  type StylePreferences,
  type StyleProfile,
} from "./types";

/** 「语气与风格」列表页：统一 800px 宽度、整卡点击选中与勾选标识、明确区分已保存与仅本地保存尚未影响对话。 */
export function StyleGallery() {
  const { token } = theme.useToken();
  const { message } = App.useApp();
  const router = useRouter();
  const { preferences, error } = useStylePreferences();

  useEffect(() => {
    if (error) message.error(error);
  }, [error, message]);

  const activate = (profileId: string) => {
    if (preferences.activeProfileId === profileId) return;
    const next: StylePreferences = {
      ...preferences,
      activeProfileId: profileId,
    };
    const write = saveStylePreferences(next);
    if (!write.ok) {
      message.error(write.error ?? "激活风格失败，配置未能保存。");
    }
  };

  const openEditor = (profileId: string) => {
    router.push(
      `${PERSONALIZATION_PATH}/${encodeURIComponent(profileId)}/edit`,
    );
  };

  const openCreate = () => router.push(`${PERSONALIZATION_PATH}/new`);

  return (
    <SettingsLayout width="standard">
      <SettingsPageHeader
        title={<SettingsPageTitle lead="语气与" accent="风格" as="span" />}
        subtitle="选择或创建你喜欢的 AI 交流方式"
      />

      <div
        data-testid="style-local-only-note"
        className="mb-6 flex items-start gap-2.5 rounded-xl border px-4 py-3 text-[13px] leading-5"
        style={{
          borderColor: "var(--border-subtle)",
          background: "var(--ds-surface-sunken)",
          color: "var(--text-secondary)",
        }}
      >
        <Info
          size={15}
          aria-hidden="true"
          className="mt-0.5 shrink-0"
          style={{ color: "var(--text-tertiary)" }}
        />
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-medium" style={{ color: "var(--text-primary)" }}>
              仅本地保存 · 尚未影响对话
            </span>
            <Tag className="m-0">本机浏览器</Tag>
          </div>
          <p className="m-0 mt-0.5 text-[12.5px]">
            风格配置只保存在本地；「已保存」表示已在当前浏览器记住你的选择，但当前版本尚未应用于对话，不会改变
            AI 的回复。
          </p>
        </div>
      </div>

      <div className="flex flex-col gap-8">
        <section>
          <ConsoleSectionHeader
            title="内置语气风格"
            meta="点击整张卡片即可选中并保存"
          />
          <div className="grid gap-3 sm:grid-cols-2">
            {BUILTIN_STYLE_PROFILES.map((builtin) => {
              const active = preferences.activeProfileId === builtin.id;
              return (
                <button
                  key={builtin.id}
                  type="button"
                  data-testid={`style-card-${builtin.id}`}
                  data-selected={active ? "true" : "false"}
                  aria-pressed={active}
                  onClick={() => activate(builtin.id)}
                  className="group flex h-full w-full cursor-pointer items-start justify-between gap-3 rounded-xl border p-4 text-left transition-colors hover:bg-[var(--surface-hover)] focus-visible:outline-2 focus-visible:outline-offset-2"
                  style={{
                    borderColor: active
                      ? "var(--ant-color-primary, #0072f5)"
                      : "var(--border-subtle)",
                    background: active
                      ? "var(--ds-accent-bg, rgba(0, 114, 245, 0.06))"
                      : "var(--ds-surface-raised)",
                  }}
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <h3
                        className="m-0 text-sm font-semibold"
                        style={{ color: "var(--text-primary)" }}
                      >
                        {builtin.name}
                      </h3>
                      {active ? (
                        <span
                          className="rounded-full px-1.5 py-0.5 text-[11px]"
                          style={{
                            background: "var(--ds-surface-sunken)",
                            color: "var(--text-tertiary)",
                          }}
                        >
                          仅本地
                        </span>
                      ) : null}
                    </div>
                    <p
                      className="m-0 mt-1 text-[13px] leading-5"
                      style={{ color: "var(--text-secondary)" }}
                    >
                      {builtin.description}
                    </p>
                  </div>
                  <span
                    data-testid={`style-use-${builtin.id}`}
                    className="inline-flex shrink-0 items-center gap-1 rounded-full border px-2.5 py-1 text-xs font-medium transition-colors"
                    style={
                      active
                        ? {
                            borderColor: "var(--ant-color-primary, #0072f5)",
                            background: "var(--ant-color-primary, #0072f5)",
                            color: "#ffffff",
                          }
                        : {
                            borderColor: "var(--border-subtle)",
                            background: "var(--ds-surface-raised)",
                            color: token.colorTextSecondary,
                          }
                    }
                  >
                    {active ? (
                      <>
                        <Check size={12} strokeWidth={2.5} aria-hidden="true" />
                        <span>已保存</span>
                      </>
                    ) : (
                      <span>使用</span>
                    )}
                  </span>
                </button>
              );
            })}
          </div>
        </section>

        <section>
          <ConsoleSectionHeader
            title="我的风格"
            meta={
              <span data-testid="style-count">
                {preferences.customProfiles.length} 个自定义配置
              </span>
            }
            extra={
              <Button
                type="primary"
                data-testid="style-new-button"
                icon={<Plus size={16} aria-hidden="true" />}
                onClick={openCreate}
              >
                新建风格
              </Button>
            }
          />
          {preferences.customProfiles.length === 0 ? (
            <ConsoleEmptyHint testId="style-empty">
              暂无自定义风格
            </ConsoleEmptyHint>
          ) : (
            <div className="grid gap-3 sm:grid-cols-2">
              {preferences.customProfiles.map((profile) => (
                <CustomStyleCard
                  key={profile.id}
                  profile={profile}
                  active={preferences.activeProfileId === profile.id}
                  onActivate={() => activate(profile.id)}
                  onEdit={() => openEditor(profile.id)}
                />
              ))}
            </div>
          )}
        </section>
      </div>
    </SettingsLayout>
  );
}

interface CustomStyleCardProps {
  profile: StyleProfile;
  active: boolean;
  onActivate: () => void;
  onEdit: () => void;
}

function CustomStyleCard({
  profile,
  active,
  onActivate,
  onEdit,
}: CustomStyleCardProps) {
  const { token } = theme.useToken();

  return (
    <div
      data-testid={`style-card-${profile.id}`}
      data-selected={active ? "true" : "false"}
      className="flex h-full items-stretch justify-between gap-2 rounded-xl border p-4 transition-colors"
      style={{
        borderColor: active
          ? "var(--ant-color-primary, #0072f5)"
          : "var(--border-subtle)",
        background: active
          ? "var(--ds-accent-bg, rgba(0, 114, 245, 0.06))"
          : "var(--ds-surface-raised)",
      }}
    >
      <button
        type="button"
        aria-pressed={active}
        onClick={onActivate}
        className="flex min-w-0 flex-1 cursor-pointer items-start justify-between gap-3 border-0 bg-transparent p-0 text-left focus-visible:outline-2 focus-visible:outline-offset-2"
      >
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h3
              className="m-0 text-sm font-semibold"
              style={{ color: "var(--text-primary)" }}
            >
              {profile.name}
            </h3>
            {active ? (
              <span
                className="rounded-full px-1.5 py-0.5 text-[11px]"
                style={{
                  background: "var(--ds-surface-sunken)",
                  color: "var(--text-tertiary)",
                }}
              >
                仅本地
              </span>
            ) : null}
          </div>
          {profile.description ? (
            <p
              className="m-0 mt-1 text-[13px] leading-5"
              style={{ color: "var(--text-secondary)" }}
            >
              {profile.description}
            </p>
          ) : null}
        </div>
        <span
          data-testid={`style-use-${profile.id}`}
          className="inline-flex shrink-0 items-center gap-1 rounded-full border px-2.5 py-1 text-xs font-medium"
          style={
            active
              ? {
                  borderColor: "var(--ant-color-primary, #0072f5)",
                  background: "var(--ant-color-primary, #0072f5)",
                  color: "#ffffff",
                }
              : {
                  borderColor: "var(--border-subtle)",
                  background: "var(--ds-surface-raised)",
                  color: token.colorTextSecondary,
                }
          }
        >
          {active ? (
            <>
              <Check size={12} strokeWidth={2.5} aria-hidden="true" />
              <span>已保存</span>
            </>
          ) : (
            <span>使用</span>
          )}
        </span>
      </button>
      <div className="flex shrink-0 items-start">
        <Button
          size="small"
          data-testid={`style-edit-${profile.id}`}
          onClick={onEdit}
        >
          编辑
        </Button>
      </div>
    </div>
  );
}
